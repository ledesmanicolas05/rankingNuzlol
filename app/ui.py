"""Display settings (theme and language) for everyone, guests included.

Signed-in users keep them in their prefs (so they follow them across devices); guests keep
them in a cookie. The template reads ui_settings() to render <html data-theme lang ...>."""
import json

from flask import request
from flask_login import current_user

UI_CHOICES = {
    'theme': ('dark', 'light'),
    'lang': ('es', 'en'),
}
UI_DEFAULTS = {'theme': 'dark', 'lang': 'es'}
UI_COOKIE = 'nz_ui'


def clean_ui(data):
    """Keep only valid display settings from a dict (partial updates allowed)."""
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if k in UI_CHOICES and v in UI_CHOICES[k]}


def _cookie_ui():
    try:
        return clean_ui(json.loads(request.cookies.get(UI_COOKIE, '{}')))
    except (TypeError, ValueError):
        return {}


def ui_settings():
    saved = _cookie_ui()
    if current_user.is_authenticated:
        saved = {**saved, **clean_ui(current_user.prefs)}
    return {**UI_DEFAULTS, **saved}
