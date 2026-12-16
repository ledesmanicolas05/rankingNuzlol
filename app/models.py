import calendar
import json
from datetime import datetime, timezone

import sqlalchemy as sa
from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app import db, login


def utcnow():
    """Naive UTC datetime (the database stores naive UTC everywhere)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_ms(dt):
    """Naive-UTC datetime -> epoch milliseconds (Riot's gameCreation format)."""
    return calendar.timegm(dt.timetuple()) * 1000 + dt.microsecond // 1000


@login.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


user_items = db.Table(
    'user_items',
    db.Column('user_id', db.Integer, db.ForeignKey('user.id'), primary_key=True),
    db.Column('item_id', db.Integer, db.ForeignKey('shop_item.id'), primary_key=True),
)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    riot_name = db.Column(db.String(100), index=True, nullable=False)
    riot_tag = db.Column(db.String(10), nullable=False)
    riot_puuid = db.Column(db.String(256), unique=True)
    password_hash = db.Column(db.String(256), nullable=False)
    points = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    # True while the user plays an *active* Reto-Q season (switches the UI to Reto-Q mode).
    is_retoq = db.Column(db.Boolean, default=False, nullable=False)

    profile_bg = db.Column(db.String(100), default='default.png')
    profile_border = db.Column(db.String(100), default='none')
    # Personal settings (motto, favourite champion, motion, ranking tab, glow): see app/prefs.py.
    prefs_json = db.Column(db.Text, default='{}', server_default='{}', nullable=False)
    # Login throttling: consecutive wrong passwords and the lock they trigger.
    failed_logins = db.Column(db.Integer, default=0, server_default='0', nullable=False)
    locked_until = db.Column(db.DateTime)

    solo_stats = db.relationship('SoloStats', backref='user', uselist=False, cascade='all, delete-orphan')
    profile_cache = db.relationship('ProfileCache', backref='user', uselist=False, cascade='all, delete-orphan')
    nuzlockes = db.relationship('NuzlockeRun', backref='player', lazy='dynamic', cascade='all, delete-orphan')
    solo_matches = db.relationship('SoloMatch', backref='player', lazy='dynamic', cascade='all, delete-orphan')
    retoq_entries = db.relationship('RetoQEntry', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    owned_items = db.relationship('ShopItem', secondary=user_items, backref='owners')

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def prefs(self):
        from app.prefs import load_prefs
        return load_prefs(self.prefs_json)

    @property
    def riot_id(self):
        return f'{self.riot_name}#{self.riot_tag}'

    def active_run(self):
        return self.nuzlockes.filter_by(is_active=True).order_by(NuzlockeRun.id.desc()).first()

    def __repr__(self):
        return f'<User {self.riot_id}>'


class ProfileCache(db.Model):
    """Last known Riot data for a user, refreshed by the background worker."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), unique=True, nullable=False)
    data_json = db.Column(db.Text, default='{}', nullable=False)
    is_live = db.Column(db.Boolean, default=False, nullable=False)
    was_live = db.Column(db.Boolean, default=False, nullable=False)
    last_full_update = db.Column(db.DateTime)
    last_live_check = db.Column(db.DateTime)

    @property
    def data(self):
        try:
            return json.loads(self.data_json or '{}')
        except ValueError:
            return {}

    @data.setter
    def data(self, value):
        self.data_json = json.dumps(value)


class SoloStats(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), unique=True, nullable=False)
    tier = db.Column(db.String(20), default='UNRANKED')
    rank = db.Column(db.String(5), default='')
    lp = db.Column(db.Integer, default=0)
    wins = db.Column(db.Integer, default=0)
    losses = db.Column(db.Integer, default=0)
    ladder_score = db.Column(db.Integer, default=0)
    last_update = db.Column(db.DateTime)


class RetoQSeason(db.Model):
    """One Reto-Q edition. Starts only when every enrolled player is ready."""
    id = db.Column(db.Integer, primary_key=True)
    status = db.Column(db.String(10), default='lobby', nullable=False, index=True)  # lobby | active | finished
    created_at = db.Column(db.DateTime, default=utcnow)
    started_at = db.Column(db.DateTime)
    finished_at = db.Column(db.DateTime)
    games_per_week = db.Column(db.Integer, default=5, nullable=False)
    weeks_judged = db.Column(db.Integer, default=0, nullable=False)
    winner_user_id = db.Column(db.Integer, db.ForeignKey('user.id'))

    entries = db.relationship('RetoQEntry', backref='season', lazy='dynamic', cascade='all, delete-orphan')
    winner = db.relationship('User', foreign_keys=[winner_user_id])


class RetoQEntry(db.Model):
    __table_args__ = (db.UniqueConstraint('season_id', 'user_id', name='retoq_entry_season_user_unique'),)
    id = db.Column(db.Integer, primary_key=True)
    season_id = db.Column(db.Integer, db.ForeignKey('reto_q_season.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    joined_at = db.Column(db.DateTime, default=utcnow)
    is_ready = db.Column(db.Boolean, default=False, nullable=False)

    is_banned = db.Column(db.Boolean, default=False, nullable=False)
    banned_at = db.Column(db.DateTime)
    ban_reason = db.Column(db.String(120))

    # Snapshot of SoloQ standing when the season started (None = not taken yet).
    initial_ladder_score = db.Column(db.Integer)
    initial_wins = db.Column(db.Integer)
    initial_losses = db.Column(db.Integer)


class NuzlockeRun(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    lane = db.Column(db.String(20), nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    is_paused = db.Column(db.Boolean, default=False, nullable=False)
    start_date = db.Column(db.DateTime, default=utcnow)
    last_update = db.Column(db.DateTime)

    current_tier = db.Column(db.String(20), default='UNRANKED')
    current_rank = db.Column(db.String(5), default='')
    current_lp = db.Column(db.Integer, default=0)

    reward_division = db.Column(db.Boolean, default=False, nullable=False)
    reward_tier = db.Column(db.Boolean, default=False, nullable=False)
    # Champion the roulette landed on, kept on the server so it cannot be re-spun until accepted.
    roulette_pending = db.Column(db.String(30))
    # Pause history as JSON [[start_ms, end_ms or null], ...]. A game is ignored only if it
    # ended inside a window, so pausing after a loss no longer saves the champion.
    pause_windows = db.Column(db.Text, default='[]', server_default='[]', nullable=False)
    # Secondary role: picked by the player, played only when a Flex room draw sends them there.
    secondary_lane = db.Column(db.String(20))
    secondary_bonus_claimed = db.Column(db.Boolean, default=False, server_default=sa.false(), nullable=False)

    def _windows(self):
        try:
            return json.loads(self.pause_windows or '[]')
        except ValueError:
            return []

    def set_paused(self, paused, now_ms=None):
        now_ms = now_ms if now_ms is not None else to_ms(utcnow())
        windows = self._windows()
        if paused and not self.is_paused:
            windows.append([now_ms, None])
        elif not paused and self.is_paused:
            if windows and windows[-1][1] is None:
                windows[-1][1] = now_ms
        self.is_paused = paused
        self.pause_windows = json.dumps(windows)

    def was_paused_at(self, ms):
        return any(start <= ms and (end is None or ms < end) for start, end in self._windows())

    def main_champions(self):
        return self.champions.filter_by(pool='main').all()

    def secondary_champions(self):
        return self.champions.filter_by(pool='secondary').all()

    champions = db.relationship('NuzlockeChampion', backref='run', lazy='dynamic', cascade='all, delete-orphan',
                                order_by='NuzlockeChampion.position_slot')
    matches = db.relationship('NuzlockeMatch', backref='run', lazy='dynamic', cascade='all, delete-orphan',
                              order_by='desc(NuzlockeMatch.date)')


class NuzlockeChampion(db.Model):
    __table_args__ = (db.UniqueConstraint('run_id', 'champion_id', name='nuzlocke_champion_run_champ_unique'),)
    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.Integer, db.ForeignKey('nuzlocke_run.id'), nullable=False)
    champion_id = db.Column(db.String(30), nullable=False)
    champion_name = db.Column(db.String(30))
    position_slot = db.Column(db.Integer)
    is_alive = db.Column(db.Boolean, default=True, nullable=False)
    deaths_tolerated = db.Column(db.Integer, default=0, nullable=False)  # times revived
    revived_at = db.Column(db.BigInteger)  # epoch ms; only losses after this count
    pool = db.Column(db.String(10), default='main', server_default='main', nullable=False)  # main | secondary


class NuzlockeMatch(db.Model):
    __table_args__ = (db.UniqueConstraint('run_id', 'match_id', name='nuzlocke_match_run_match_unique'),)
    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.Integer, db.ForeignKey('nuzlocke_run.id'), nullable=False)
    is_ignored = db.Column(db.Boolean, default=False, nullable=False)
    match_id = db.Column(db.String(50), nullable=False)
    champion_name = db.Column(db.String(30))
    win = db.Column(db.Boolean)
    kda = db.Column(db.String(20))
    date = db.Column(db.BigInteger)
    points_awarded = db.Column(db.Integer, default=0, nullable=False)
    match_data_json = db.Column(db.Text)
    # main | secondary | free (free: played outside the role a Flex room assigned; never counts)
    pool = db.Column(db.String(10), default='main', server_default='main', nullable=False)


class SoloMatch(db.Model):
    __table_args__ = (
        db.UniqueConstraint('user_id', 'match_id', name='solo_match_user_match_unique'),
        db.Index('ix_solo_match_user_date', 'user_id', 'date'),
        db.Index('ix_solo_match_user_queue_date', 'user_id', 'queue_id', 'date'),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    match_id = db.Column(db.String(50), nullable=False)
    champion_name = db.Column(db.String(30))
    win = db.Column(db.Boolean)
    kda = db.Column(db.String(20))
    lane = db.Column(db.String(20))
    date = db.Column(db.BigInteger)          # gameCreation, epoch ms
    duration = db.Column(db.Integer)         # seconds
    queue_id = db.Column(db.Integer, nullable=False, default=420, server_default='420')  # 420 solo, 440 flex
    match_data_json = db.Column(db.Text)


class ShopItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    type = db.Column(db.String(20), nullable=False)  # 'border' | 'background'
    image_url = db.Column(db.String(100), unique=True, nullable=False)
    price = db.Column(db.Integer, default=500, nullable=False)


class FlexRoom(db.Model):
    """A group about to queue Flex together. Its draw decides who plays their secondary role."""
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(8), unique=True, nullable=False)
    host_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    status = db.Column(db.String(10), default='open', nullable=False)  # open | locked | closed
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    locked_at = db.Column(db.DateTime)
    expires_at = db.Column(db.DateTime)
    draw_json = db.Column(db.Text)        # what the draw decided, replayed by every client
    live_game_id = db.Column(db.BigInteger)
    live_json = db.Column(db.Text)        # scouting of the game in progress
    live_checked_at = db.Column(db.DateTime)

    host = db.relationship('User', foreign_keys=[host_id])
    # Who is in the room now. Members who left after the draw keep their row (with left_at) so the
    # games they played while inside still count with their role.
    members = db.relationship('FlexRoomMember', lazy='dynamic', viewonly=True,
                              primaryjoin='and_(FlexRoom.id == FlexRoomMember.room_id, '
                                          'FlexRoomMember.left_at.is_(None))',
                              order_by='FlexRoomMember.joined_at')
    all_members = db.relationship('FlexRoomMember', backref='room', lazy='dynamic', cascade='all, delete-orphan',
                                  order_by='FlexRoomMember.joined_at')


class FlexRoomMember(db.Model):
    __table_args__ = (db.UniqueConstraint('room_id', 'user_id', name='flex_room_member_unique'),)
    id = db.Column(db.Integer, primary_key=True)
    room_id = db.Column(db.Integer, db.ForeignKey('flex_room.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    joined_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    role = db.Column(db.String(10))   # main | secondary | free, set by the draw
    lane = db.Column(db.String(20))   # lane to play after the draw (None for free)
    left_at = db.Column(db.DateTime)  # set when they leave a room that was already drawn

    user = db.relationship('User')
