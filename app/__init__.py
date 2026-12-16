import logging
import secrets

from flask import Flask
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import Config

db = SQLAlchemy()
login = LoginManager()
login.login_view = 'auth.login'
login.login_message = 'Inicia sesión para continuar.'
migrate = Migrate()
csrf = CSRFProtect()


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')

    if not app.config.get('SECRET_KEY'):
        if app.config['IS_PRODUCTION']:
            raise RuntimeError('SECRET_KEY must be set in production.')
        app.config['SECRET_KEY'] = secrets.token_hex(32)
        app.logger.warning('SECRET_KEY not set: using a random key (sessions reset on restart).')

    if app.config['IS_PRODUCTION']:
        # Running behind Caddy: trust one proxy hop for scheme/host/IP.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    login.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)
    csrf.init_app(app)

    from app import models  # noqa: F401  (registers models)
    from app.routes.auth import auth_bp
    from app.routes.main import main_bp
    from app.routes.nuzlocke import nuzlocke_bp
    from app.routes.retoq import retoq_bp
    from app.routes.sala import sala_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(nuzlocke_bp)
    app.register_blueprint(retoq_bp)
    app.register_blueprint(sala_bp)

    from app.cli import register_cli
    register_cli(app)

    from app.views_helpers import register_template_helpers
    register_template_helpers(app)

    return app
