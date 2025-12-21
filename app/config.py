import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    # Clave de seguridad (en tu PC usa la default, en el servidor busca la variable)
    SECRET_KEY = os.environ.get('SECRET_KEY') or 'dev-key-super-secreta-cambiar-en-prod'

    # --- LÓGICA DE BASE DE DATOS INTELIGENTE ---
    # Intentamos leer la URL de la base de datos del entorno (Railway/Render)
    db_uri = os.environ.get('DATABASE_URL')

    # Corrección para Render/Railway: A veces devuelven 'postgres://' y SQLAlchemy necesita 'postgresql://'
    if db_uri and db_uri.startswith("postgres://"):
        db_uri = db_uri.replace("postgres://", "postgresql://", 1)

    # Si db_uri existe, usamos Postgres. Si no, usamos SQLite local.
    SQLALCHEMY_DATABASE_URI = db_uri or 'sqlite:///app.db'
    
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Configuración de Riot API
    RIOT_API_KEY = os.environ.get('RIOT_API_KEY')
    REGION_ACCOUNT = os.environ.get('REGION_ACCOUNT') or 'americas'
    REGION_V4 = os.environ.get('REGION_V4') or 'la2'

    # Configuración de Iconos (Mantén lo que ya tenías aquí)
    LANE_ICONS = {
        'TOP': 'https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-clash/global/default/assets/images/position-selector/positions/icon-position-top.png',
        'JUNGLE': 'https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-clash/global/default/assets/images/position-selector/positions/icon-position-jungle.png',
        'MIDDLE': 'https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-clash/global/default/assets/images/position-selector/positions/icon-position-middle.png',
        'BOTTOM': 'https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-clash/global/default/assets/images/position-selector/positions/icon-position-bottom.png',
        'SUPPORT': 'https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-clash/global/default/assets/images/position-selector/positions/icon-position-utility.png',
        'FILL': 'https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-clash/global/default/assets/images/position-selector/positions/icon-position-fill.png'
    }
