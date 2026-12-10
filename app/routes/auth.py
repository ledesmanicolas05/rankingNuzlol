import logging

from flask import Blueprint, flash, redirect, render_template, url_for
from flask_login import current_user, login_user, logout_user
from sqlalchemy import func

from app import db
from app.forms import LoginForm, RegistrationForm
from app.models import User
from app.services.riot_api import RiotAPIError, riot
from app.services.sync import safe_full_update

log = logging.getLogger(__name__)
auth_bp = Blueprint('auth', __name__)


def find_user(name, tag):
    return User.query.filter(func.lower(User.riot_name) == name.strip().lower(),
                             func.lower(User.riot_tag) == tag.strip().lstrip('#').lower()).first()


def _profile_url(user):
    return url_for('main.summoner_profile', name=user.riot_name, tag=user.riot_tag)


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(_profile_url(current_user))
    form = LoginForm()
    if form.validate_on_submit():
        user = find_user(form.riot_name.data, form.riot_tag.data)
        if user is None or not user.check_password(form.password.data):
            flash('Usuario o contraseña inválidos. Revisa el nombre y el tag.', 'error')
            return redirect(url_for('auth.login'))
        login_user(user, remember=form.remember_me.data)
        return redirect(_profile_url(user))
    return render_template('auth/login.html', title='Ingresar', form=form)


@auth_bp.route('/logout', methods=['POST'])
def logout():
    logout_user()
    return redirect(url_for('main.home'))


@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('main.home'))
    form = RegistrationForm()
    if form.validate_on_submit():
        name, tag = form.riot_name.data.strip(), form.riot_tag.data.strip().lstrip('#')
        if find_user(name, tag):
            flash('Este invocador ya está registrado.', 'warning')
            return redirect(url_for('auth.register'))
        try:
            account = riot.account_by_riot_id(name, tag)
        except RiotAPIError:
            log.exception('Riot lookup failed during registration')
            flash('No pudimos contactar a Riot. Intenta de nuevo en unos minutos.', 'error')
            return redirect(url_for('auth.register'))
        if not account:
            flash('No existe esa cuenta de Riot. Revisa el nombre y el tag.', 'error')
            return redirect(url_for('auth.register'))
        if User.query.filter_by(riot_puuid=account['puuid']).first():
            flash('Esa cuenta de Riot ya está registrada.', 'warning')
            return redirect(url_for('auth.register'))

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
    return render_template('auth/register.html', title='Registrarse', form=form)
