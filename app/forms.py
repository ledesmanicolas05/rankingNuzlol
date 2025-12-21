from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, BooleanField, SubmitField
from wtforms.validators import DataRequired, EqualTo

class LoginForm(FlaskForm):
    riot_name = StringField('Riot Name (Ej: Kanye west)', validators=[DataRequired()])
    riot_tag = StringField('Tag (Ej: souls)', validators=[DataRequired()])
    password = PasswordField('Contraseña', validators=[DataRequired()])
    remember_me = BooleanField('Recordarme')
    submit = SubmitField('Ingresar')

class RegistrationForm(FlaskForm):
    riot_name = StringField('Riot Name', validators=[DataRequired()])
    riot_tag = StringField('Tag (#)', validators=[DataRequired()])
    password = PasswordField('Contraseña', validators=[DataRequired()])
    confirm_password = PasswordField('Repetir Contraseña', validators=[DataRequired(), EqualTo('password')])
    submit = SubmitField('Registrarse')
    
    # Eliminamos validate_username porque ya no existe esa columna.
    # La validación la haremos en la ruta para comprobar nombre+tag juntos.