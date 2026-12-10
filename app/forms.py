from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, StringField, SubmitField
from wtforms.validators import DataRequired, EqualTo, Length


class LoginForm(FlaskForm):
    riot_name = StringField('Riot Name', validators=[DataRequired(), Length(max=100)])
    riot_tag = StringField('Tag', validators=[DataRequired(), Length(max=10)])
    password = PasswordField('Contraseña', validators=[DataRequired()])
    remember_me = BooleanField('Recordarme')
    submit = SubmitField('Ingresar')


class RegistrationForm(FlaskForm):
    riot_name = StringField('Riot Name', validators=[DataRequired(), Length(max=100)])
    riot_tag = StringField('Tag', validators=[DataRequired(), Length(max=10)])
    password = PasswordField('Contraseña', validators=[
        DataRequired(), Length(min=6, message='Mínimo 6 caracteres.')])
    confirm_password = PasswordField('Repetir Contraseña', validators=[
        DataRequired(), EqualTo('password', message='Las contraseñas no coinciden.')])
    submit = SubmitField('Registrarse')


class ChangePasswordForm(FlaskForm):
    new_password = PasswordField('Nueva contraseña', validators=[
        DataRequired(), Length(min=6, message='Mínimo 6 caracteres.')])
    confirm_password = PasswordField('Confirmar contraseña', validators=[
        DataRequired(), EqualTo('new_password', message='Las contraseñas no coinciden.')])
