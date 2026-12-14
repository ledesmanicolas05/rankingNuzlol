import logging
import random
from datetime import timedelta
from urllib.parse import urlsplit

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_user, logout_user
from sqlalchemy import func

from app import db
from app.i18n import t
from app.forms import LoginForm, RegistrationForm
from app.models import User, utcnow
from app.services.riot_api import RiotAPIError, riot
from app.services.sync import safe_full_update

log = logging.getLogger(__name__)
auth_bp = Blueprint('auth', __name__)

MAX_FAILED_LOGINS = 5
LOGIN_LOCK = timedelta(minutes=10)


def find_user(name, tag):
    return User.query.filter(func.lower(User.riot_name) == name.strip().lower(),
                             func.lower(User.riot_tag) == tag.strip().lstrip('#').lower()).first()


def _profile_url(user):
    return url_for('main.summoner_profile', name=user.riot_name, tag=user.riot_tag)


def _safe_next():
    """The ?next= target, only if it is a path on this site (never an open redirect)."""
    target = request.args.get('next', '')
    parts = urlsplit(target)
    if target.startswith('/') and not target.startswith('//') and not parts.scheme and not parts.netloc:
        return target
    return None


# Champion art for the login / register screens (Data Dragon splash, 1215x717).
SPLASHES = (
    {'id': 'Viego', 'pos': '58% 30%'},
    {'id': 'Jinx', 'pos': '30% 25%'},
    {'id': 'Ahri', 'pos': '62% 30%'},
    {'id': 'Yasuo', 'pos': '50% 30%'},
    {'id': 'Ekko', 'pos': '50% 30%'},
)


def _splash():
    """One champion per visit, so moving between login and register keeps the same art."""
    ids = [s['id'] for s in SPLASHES]
    if session.get('gate_splash') not in ids:
        session['gate_splash'] = random.choice(ids)
    return next(s for s in SPLASHES if s['id'] == session['gate_splash'])


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(_profile_url(current_user))
    form = LoginForm()
    if form.validate_on_submit():
        user = find_user(form.riot_name.data, form.riot_tag.data)
        if user is not None and user.locked_until and user.locked_until > utcnow():
            minutes = max(1, int((user.locked_until - utcnow()).total_seconds() // 60) + 1)
            flash(t('Demasiados intentos fallidos. Probá de nuevo en {n} min.', n=minutes), 'error')
            return render_template('auth/login.html', title='Ingresar', form=form, splash=_splash())
        if user is not None and user.check_password(form.password.data):
            user.failed_logins, user.locked_until = 0, None
            db.session.commit()
            login_user(user, remember=form.remember_me.data)
            return redirect(_safe_next() or _profile_url(user))
        if user is not None:
            # Lock the account for a while after repeated wrong passwords (shared by every worker via the DB).
            user.failed_logins = (user.failed_logins or 0) + 1
            if user.failed_logins >= MAX_FAILED_LOGINS:
                user.failed_logins = 0
                user.locked_until = utcnow() + LOGIN_LOCK
            db.session.commit()
        # Render instead of redirecting, so the Riot ID the user typed stays in the form.
        flash('Usuario o contraseña inválidos. Revisa el nombre y el tag.', 'error')
    return render_template('auth/login.html', title='Ingresar', form=form, splash=_splash())


@auth_bp.route('/logout', methods=['POST'])
def logout():
    logout_user()
    return redirect(url_for('main.home'))


def _render_register(form):
    # Errors re-render the page (not a redirect) so the Riot ID the user typed is kept.
    return render_template('auth/register.html', title='Registrarse', form=form, splash=_splash())


@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('main.home'))
    form = RegistrationForm()
    if form.validate_on_submit():
        name, tag = form.riot_name.data.strip(), form.riot_tag.data.strip().lstrip('#')
        if find_user(name, tag):
            flash('Este invocador ya está registrado.', 'warning')
            return _render_register(form)
        try:
            account = riot.account_by_riot_id(name, tag)
        except RiotAPIError:
            log.exception('Riot lookup failed during registration')
            flash('No pudimos contactar a Riot. Intenta de nuevo en unos minutos.', 'error')
            return _render_register(form)
        if not account:
            flash('No existe esa cuenta de Riot. Revisa el nombre y el tag.', 'error')
            return _render_register(form)
        if User.query.filter_by(riot_puuid=account['puuid']).first():
            flash('Esa cuenta de Riot ya está registrada.', 'warning')
            return _render_register(form)

        # Store the canonical spelling Riot returns.
        user = User(riot_name=account.get('gameName') or name, riot_tag=account.get('tagLine') or tag,
                    riot_puuid=account['puuid'])
        user.set_password(form.password.data)
        db.session.add(user)
        db.session.commit()

        safe_full_update(user)  # best effort: the worker retries later if it fails
        login_user(user)
        flash('¡Registro completado! Bienvenido.', 'success')
        return redirect(_profile_url(user))
    return _render_register(form)
