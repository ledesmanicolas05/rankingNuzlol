from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, StringField, SubmitField
from wtforms.validators import DataRequired, EqualTo, Length


_NAME_REQUIRED = 'Escribe tu nombre de invocador.'
_TAG_REQUIRED = 'Escribe tu tag (lo que va después del #).'
_PASSWORD_REQUIRED = 'Escribe tu contraseña.'


class LoginForm(FlaskForm):
    riot_name = StringField('Riot Name', validators=[DataRequired(_NAME_REQUIRED), Length(max=100)])
    riot_tag = StringField('Tag', validators=[DataRequired(_TAG_REQUIRED), Length(max=10)])
    password = PasswordField('Contraseña', validators=[DataRequired(_PASSWORD_REQUIRED)])
    remember_me = BooleanField('Recordarme')
    submit = SubmitField('Ingresar')


class RegistrationForm(FlaskForm):
    riot_name = StringField('Riot Name', validators=[DataRequired(_NAME_REQUIRED), Length(max=100)])
    riot_tag = StringField('Tag', validators=[DataRequired(_TAG_REQUIRED), Length(max=10)])
    password = PasswordField('Contraseña', validators=[
        DataRequired(_PASSWORD_REQUIRED), Length(min=6, message='Mínimo 6 caracteres.')])
    confirm_password = PasswordField('Repetir Contraseña', validators=[
        DataRequired('Repite la contraseña.'), EqualTo('password', message='Las contraseñas no coinciden.')])
    submit = SubmitField('Registrarse')


class ChangePasswordForm(FlaskForm):
    current_password = PasswordField('Contraseña actual', validators=[DataRequired('Escribe tu contraseña actual.')])
    new_password = PasswordField('Nueva contraseña', validators=[
        DataRequired(), Length(min=6, message='Mínimo 6 caracteres.')])
    confirm_password = PasswordField('Confirmar contraseña', validators=[
        DataRequired(), EqualTo('new_password', message='Las contraseñas no coinciden.')])
