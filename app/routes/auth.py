import logging
import random
from datetime import timedelta
from urllib.parse import urlsplit

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_user, logout_user
from sqlalchemy import func
from werkzeug.security import generate_password_hash

from app import db
from app.i18n import t
from app.forms import LoginForm, RegistrationForm
from app.models import User, utcnow
from app.services import throttle
from app.services.riot_api import RiotAPIError, ddragon, riot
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


# --- Registration -------------------------------------------------------------
# Signing up takes two steps so nobody can claim a Riot account that is not theirs:
# 1. /register looks the Riot ID up and asks the player to switch to a random starter icon;
# 2. /register/verify checks with Riot that the account now wears that icon, then creates the user.
# Icons 0-28 are the starter icons every League account owns, so anyone can equip them.
STARTER_ICONS = range(0, 29)
PENDING_TTL = timedelta(minutes=15)
VERIFY_COOLDOWN_SECONDS = 5
# Riot lookups per IP (and per worker): enough for honest typos, not for flooding the API key.
REGISTER_LIMIT, REGISTER_WINDOW = 10, 600
VERIFY_LIMIT, VERIFY_WINDOW = 30, 600


def _client_ip():
    return request.remote_addr or 'unknown'


def _pending():
    """The sign-up waiting for its icon check, or None if there is none or it expired."""
    pending = session.get('pending_reg')
    if not pending or pending.get('exp', 0) < utcnow().timestamp():
        session.pop('pending_reg', None)
        return None
    return pending


def _current_icon(puuid):
    summoner = riot.summoner_by_puuid(puuid)
    return summoner.get('profileIconId') if summoner else None


@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('main.home'))
    if request.method == 'GET' and request.args.get('restart'):
        session.pop('pending_reg', None)
    elif request.method == 'GET' and _pending():
        return redirect(url_for('auth.register_verify'))
    form = RegistrationForm()
    if form.validate_on_submit():
        name, tag = form.riot_name.data.strip(), form.riot_tag.data.strip().lstrip('#')
        if find_user(name, tag):
            flash('Este invocador ya está registrado.', 'warning')
            return _render_register(form)
        if not throttle.allow(('register', _client_ip()), REGISTER_LIMIT, REGISTER_WINDOW):
            flash('Demasiados intentos de registro. Prueba de nuevo en unos minutos.', 'error')
            return _render_register(form)
        try:
            account = riot.account_by_riot_id(name, tag)
            icon_now = _current_icon(account['puuid']) if account else None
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

        session['pending_reg'] = {
            'puuid': account['puuid'],
            # Store the canonical spelling Riot returns.
            'name': account.get('gameName') or name,
            'tag': account.get('tagLine') or tag,
            'pw': generate_password_hash(form.password.data),
            'icon': random.SystemRandom().choice([i for i in STARTER_ICONS if i != icon_now]),
            'exp': (utcnow() + PENDING_TTL).timestamp(),
            'checked': 0,
        }
        return redirect(url_for('auth.register_verify'))
    return _render_register(form)


@auth_bp.route('/register/verify', methods=['GET', 'POST'])
def register_verify():
    if current_user.is_authenticated:
        return redirect(url_for('main.home'))
    pending = _pending()
    if pending is None:
        flash('El registro venció o no empezó. Vuelve a cargar tus datos.', 'warning')
        return redirect(url_for('auth.register'))

    if request.method == 'POST':
        now = utcnow().timestamp()
        if now - pending.get('checked', 0) < VERIFY_COOLDOWN_SECONDS or \
                not throttle.allow(('verify', _client_ip()), VERIFY_LIMIT, VERIFY_WINDOW):
            flash('Espera unos segundos antes de volver a verificar.', 'warning')
            return redirect(url_for('auth.register_verify'))
        pending['checked'] = now
        session['pending_reg'] = pending
        try:
            icon_now = _current_icon(pending['puuid'])
        except RiotAPIError:
            log.exception('Riot lookup failed during icon check')
            flash('No pudimos contactar a Riot. Intenta de nuevo en unos minutos.', 'error')
            return redirect(url_for('auth.register_verify'))
        if icon_now != pending['icon']:
            flash('Todavía no vemos el ícono nuevo en tu cuenta. Cámbialo en el cliente y prueba de nuevo '
                  '(a veces Riot tarda unos segundos en actualizarlo).', 'error')
            return redirect(url_for('auth.register_verify'))
        if User.query.filter_by(riot_puuid=pending['puuid']).first():
            session.pop('pending_reg', None)
            flash('Esa cuenta de Riot ya está registrada.', 'warning')
            return redirect(url_for('auth.login'))

        user = User(riot_name=pending['name'], riot_tag=pending['tag'], riot_puuid=pending['puuid'],
                    password_hash=pending['pw'])
        db.session.add(user)
        db.session.commit()
        session.pop('pending_reg', None)

        safe_full_update(user)  # best effort: the worker retries later if it fails
        login_user(user)
        flash('¡Cuenta verificada! Ya puedes volver a poner tu ícono de siempre.', 'success')
        return redirect(_profile_url(user))

    return render_template('auth/register_verify.html', title='Verificar cuenta', splash=_splash(),
                           pending=pending, icon_url=ddragon.profile_icon(pending['icon']),
                           minutes_left=max(1, int((pending['exp'] - utcnow().timestamp()) // 60)))
