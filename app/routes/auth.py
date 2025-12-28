from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_user, logout_user, current_user
from app import db
from app.models import User
from app.forms import LoginForm, RegistrationForm
from app.services.riot_api import RiotService 

auth_bp = Blueprint('auth', __name__)

@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        # Redirigir al perfil si ya está logueado
        return redirect(url_for('main.summoner_profile', name=current_user.riot_name, tag=current_user.riot_tag))
    
    form = LoginForm()
    if form.validate_on_submit():
        # Buscamos por la combinación exacta de Nombre y Tag
        user = User.query.filter_by(riot_name=form.riot_name.data, riot_tag=form.riot_tag.data).first()
        
        if user is None or not user.check_password(form.password.data):
            flash('Usuario o contraseña inválidos. Revisa el Nombre y el Tag.', 'error')
            return redirect(url_for('auth.login'))
            
        login_user(user, remember=form.remember_me.data)
        # Redirigir al perfil del usuario
        return redirect(url_for('main.summoner_profile', name=user.riot_name, tag=user.riot_tag))
        
    return render_template('auth/login.html', title='Ingresar', form=form)

@auth_bp.route('/logout')
def logout():
    logout_user()
    return redirect(url_for('main.home'))

@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('main.home'))
        
    form = RegistrationForm()
    if form.validate_on_submit():
        name = form.riot_name.data
        tag = form.riot_tag.data
        
        # Validación local de existencia
        if User.query.filter_by(riot_name=name, riot_tag=tag).first():
            flash('Este invocador ya está registrado.', 'warning')
            return redirect(url_for('auth.register'))
            
        try:
            service = RiotService()
            # Obtenemos PUUID e ICONO de la API de Riot
            puuid, icon = service._get_puuid_icon(name, tag)
            
            if not puuid:
                flash('No se encontró el usuario en Riot (LAS).', 'error')
                return redirect(url_for('auth.register'))
                
            if User.query.filter_by(riot_puuid=puuid).first():
                flash('Esta cuenta de Riot ya está registrada.', 'warning')
                return redirect(url_for('auth.register'))

            # --- CAPTURA DEL CHECKBOX RETO-Q ---
            # El checkbox HTML envía 'on' si está marcado, o None si no.
            is_retoq_active = True if request.form.get('is_retoq') else False

            # Creación del Usuario con todos los datos
            user = User(
                riot_name=name, 
                riot_tag=tag, 
                riot_puuid=puuid,
                icon=icon,                # <-- IMPORTANTE: Guardamos el icono que nos dio Riot
                is_retoq=is_retoq_active  # <-- NUEVO: Guardamos si activó el modo Hardcore
            )
            
            user.set_password(form.password.data)
            
            db.session.add(user)
            db.session.commit()
            
            # Mensaje personalizado según el modo elegido
            if is_retoq_active:
                flash('¡Registro completado! Has entrado al Reto-Q. No hay vuelta atrás.', 'error') # Usamos 'error' para que salga rojo/alertante
            else:
                flash('¡Registro exitoso! Ahora puedes ingresar.', 'success')
                
            return redirect(url_for('auth.login'))

        except Exception as e:
            flash(f'Error: {str(e)}', 'error')
            return redirect(url_for('auth.register'))
        
    return render_template('auth/register.html', title='Registrarse', form=form)