import os

from dotenv import load_dotenv

load_dotenv()


def _database_uri():
    uri = os.environ.get('DATABASE_URL')
    # Some providers hand out "postgres://", which SQLAlchemy no longer accepts.
    if uri and uri.startswith('postgres://'):
        uri = uri.replace('postgres://', 'postgresql://', 1)
    return uri or 'sqlite:///app.db'


_CDRAGON_POS = ('https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-clash/global/default/'
                'assets/images/position-selector/positions/icon-position-{}.png')


class Config:
    APP_ENV = os.environ.get('APP_ENV', 'development')
    IS_PRODUCTION = APP_ENV == 'production'

    SECRET_KEY = os.environ.get('SECRET_KEY')

    # Local testing only: this Riot name always has the division roulette (ignored in production).
    DEV_INFINITE_ROULETTE = os.environ.get('DEV_INFINITE_ROULETTE', '').strip()

    SQLALCHEMY_DATABASE_URI = _database_uri()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {'pool_pre_ping': True, 'pool_recycle': 280}

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = IS_PRODUCTION
    REMEMBER_COOKIE_SECURE = IS_PRODUCTION
    REMEMBER_COOKIE_HTTPONLY = True
    WTF_CSRF_TIME_LIMIT = None

    # Riot API
    RIOT_API_KEY = os.environ.get('RIOT_API_KEY')
    REGION_ACCOUNT = os.environ.get('REGION_ACCOUNT') or 'americas'
    REGION_V4 = os.environ.get('REGION_V4') or 'la2'

    # Background worker
    WORKER_INTERVAL_SECONDS = int(os.environ.get('WORKER_INTERVAL_SECONDS', 60))
    PROFILE_REFRESH_SECONDS = int(os.environ.get('PROFILE_REFRESH_SECONDS', 1800))
    MANUAL_REFRESH_COOLDOWN_SECONDS = 120

    # Reto-Q rules
    RETOQ_GAMES_PER_WEEK = 5
    RETOQ_MIN_GAME_SECONDS = 240  # shorter games are remakes and do not count
    RETOQ_MIN_PLAYERS = 2

    LANE_ICONS = {
        'TOP': _CDRAGON_POS.format('top'),
        'JUNGLE': _CDRAGON_POS.format('jungle'),
        'MIDDLE': _CDRAGON_POS.format('middle'),
        'BOTTOM': _CDRAGON_POS.format('bottom'),
        'SUPPORT': _CDRAGON_POS.format('utility'),
        'UTILITY': _CDRAGON_POS.format('utility'),
        'FILL': _CDRAGON_POS.format('fill'),
    }
