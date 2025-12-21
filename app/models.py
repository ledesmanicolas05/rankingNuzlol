from app import db, login
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime

@login.user_loader
def load_user(id):
    return User.query.get(int(id))

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    # Aumentamos un poco el margen de los nombres por seguridad
    riot_name = db.Column(db.String(100), index=True) 
    riot_tag = db.Column(db.String(10))
    
    # El PUUID de Riot es largo, 256 es una medida segura para Postgres
    riot_puuid = db.Column(db.String(256), unique=True) 
    
    # Los hashes scrypt de Werkzeug superan los 128 caracteres frecuentemente
    password_hash = db.Column(db.String(256)) 
    
    last_soloq_update = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Relaciones
    nuzlockes = db.relationship('NuzlockeRun', backref='player', lazy='dynamic')
    solo_matches = db.relationship('SoloMatch', backref='player', lazy='dynamic', order_by="desc(SoloMatch.date)")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def __repr__(self):
        return f'<User {self.riot_name}#{self.riot_tag}>'

class NuzlockeRun(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    lane = db.Column(db.String(20))
    is_active = db.Column(db.Boolean, default=True)
    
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
    __tablename__ = 'nuzlocke_match'
    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.Integer, db.ForeignKey('nuzlocke_run.id'))
    
    # QUITAMOS unique=True AQUÍ
    match_id = db.Column(db.String(50)) 
    
    champion_name = db.Column(db.String(30))
    win = db.Column(db.Boolean)
    kda = db.Column(db.String(20))
    date = db.Column(db.BigInteger)
    match_data_json = db.Column(db.Text)

    # AGREGAMOS ESTO: La combinación de run_id + match_id debe ser única
    __table_args__ = (
        db.UniqueConstraint('run_id', 'match_id', name='_run_match_uc'),
    )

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
