from app import db, login
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime

@login.user_loader
def load_user(id):
    return User.query.get(int(id))

user_items = db.Table('user_items',
    db.Column('user_id', db.Integer, db.ForeignKey('user.id')),
    db.Column('item_id', db.Integer, db.ForeignKey('shop_item.id'))
)

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    riot_name = db.Column(db.String(100), index=True)
    riot_tag = db.Column(db.String(10))
    riot_puuid = db.Column(db.String(256), unique=True)
    icon = db.Column(db.String(256))
    password_hash = db.Column(db.String(256))
    points = db.Column(db.Integer, default=0)

    is_retoq = db.Column(db.Boolean, default=False)
    
    # --- RELACIONES ---
    solo_stats = db.relationship('SoloStats', backref='user', uselist=False, cascade="all, delete-orphan")
    retoq_data = db.relationship('RetoQ', backref='user', uselist=False, cascade="all, delete-orphan")
    nuzlockes = db.relationship('NuzlockeRun', backref='player', lazy='dynamic')
    solo_matches = db.relationship('SoloMatch', backref='player', lazy='dynamic', order_by="desc(SoloMatch.date)")
    owned_items = db.relationship('ShopItem', secondary=user_items, backref='owners')

    profile_bg = db.Column(db.String(100), default='default.png')
    profile_border = db.Column(db.String(100), default='none')

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def __repr__(self):
        return f'<User {self.riot_name}#{self.riot_tag}>'
    
# --- NUEVA TABLA SOLOQ ---
class SoloStats(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), unique=True)
    
    # Estado Actual en Solo/Duo
    tier = db.Column(db.String(20), default='UNRANKED')
    rank = db.Column(db.String(5), default='')
    lp = db.Column(db.Integer, default=0)
    wins = db.Column(db.Integer, default=0)
    losses = db.Column(db.Integer, default=0)
    
    # Puntaje calculado para rankings
    ladder_score = db.Column(db.Integer, default=0)
    
    last_update = db.Column(db.DateTime, default=datetime.utcnow)
    
class RetoQ(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), unique=True)
    
    # Estado del Torneo
    is_banned = db.Column(db.Boolean, default=False)
    weekly_games = db.Column(db.Integer, default=0)
    last_week_check = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Estadísticas Acumuladas en el Reto (Actuales)
    wins = db.Column(db.Integer, default=0)
    losses = db.Column(db.Integer, default=0)
    
    # La "Foto Inicial" (Snapshot)
    initial_ladder_score = db.Column(db.Integer, default=0)
    initial_wins = db.Column(db.Integer, default=0)
    initial_losses = db.Column(db.Integer, default=0)

class NuzlockeRun(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    lane = db.Column(db.String(20))
    is_active = db.Column(db.Boolean, default=True)
    is_paused = db.Column(db.Boolean, default=False)
    
    start_date = db.Column(db.DateTime, default=datetime.utcnow)
    last_update = db.Column(db.DateTime, default=datetime.utcnow) 

    # Sistema de Rangos
    current_tier = db.Column(db.String(20), default="UNRANKED") 
    current_rank = db.Column(db.String(5), default="")           
    current_lp = db.Column(db.Integer, default=0)
    
    # Recompensas
    reward_division = db.Column(db.Boolean, default=False)
    reward_tier = db.Column(db.Boolean, default=False)

    champions = db.relationship('NuzlockeChampion', backref='run', lazy='dynamic')
    matches = db.relationship('NuzlockeMatch', backref='run', lazy='dynamic', order_by="desc(NuzlockeMatch.date)")

class NuzlockeChampion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.Integer, db.ForeignKey('nuzlocke_run.id'))
    champion_id = db.Column(db.String(30)) 
    champion_name = db.Column(db.String(30)) 
    position_slot = db.Column(db.Integer)
    is_alive = db.Column(db.Boolean, default=True)
    deaths_tolerated = db.Column(db.Integer, default=0)

class NuzlockeMatch(db.Model):
    __table_args__ = (db.UniqueConstraint('run_id', 'match_id', name='nuzlocke_match_run_match_unique'),)
    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.Integer, db.ForeignKey('nuzlocke_run.id'))
    is_ignored = db.Column(db.Boolean, default=False)
    
    match_id = db.Column(db.String(50))
    champion_name = db.Column(db.String(30))
    win = db.Column(db.Boolean)
    kda = db.Column(db.String(20))
    date = db.Column(db.BigInteger)
    match_data_json = db.Column(db.Text)

class SoloMatch(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    match_id = db.Column(db.String(50), unique=True)
    champion_name = db.Column(db.String(30))
    win = db.Column(db.Boolean)
    kda = db.Column(db.String(20))
    lane = db.Column(db.String(20)) 
    date = db.Column(db.BigInteger)
    match_data_json = db.Column(db.Text)

class ShopItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50))
    type = db.Column(db.String(20)) # 'border' o 'background'
    image_url = db.Column(db.String(100)) # ej: 'kaisa.jpg' o 'gold.png'
    price = db.Column(db.Integer, default=500)
