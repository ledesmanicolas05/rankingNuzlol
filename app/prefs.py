"""Per-user settings stored as JSON in User.prefs_json, with defaults and validation."""
import json

from app.i18n import t

RANK_TABS = ('NUZLOL', 'SOLO', 'FLEX')
# Profile glow tones, all from the existing palette (gold, the hextech/win blue, the Reto-Q red).
GLOWS = {
    'gold': {'label': 'Dorado', 'color': '#c8aa6e'},
    'hextech': {'label': 'Hextech', 'color': '#2dafd6'},
    'crimson': {'label': 'Carmesí', 'color': '#ff4c4c'},
}
MOTTO_MAX = 60

DEFAULTS = {'motto': '', 'fav_champ': '', 'motion': True, 'rank_tab': 'NUZLOL', 'glow': 'gold',
            # display settings, validated by app/ui.py
            'theme': None, 'lang': None}


def load_prefs(raw):
    try:
        data = json.loads(raw or '{}')
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {**DEFAULTS, **{k: v for k, v in data.items() if k in DEFAULTS and v is not None}}


def clean_prefs(data, is_champion):
    """Validate a submitted settings dict; returns (prefs, error message or None)."""
    if not isinstance(data, dict):
        return None, 'Datos inválidos.'
    motto = data.get('motto', '')
    fav = data.get('fav_champ', '')
    tab = data.get('rank_tab', 'NUZLOL')
    glow = data.get('glow', 'gold')
    motion = data.get('motion', True)
    if not all(isinstance(v, str) for v in (motto, fav, tab, glow)) or not isinstance(motion, bool):
        return None, 'Datos inválidos.'
    motto = ' '.join(motto.split())
    if len(motto) > MOTTO_MAX:
        return None, t('El lema puede tener hasta {n} caracteres.', n=MOTTO_MAX)
    if fav and not is_champion(fav):
        return None, 'Ese campeón no existe.'
    if tab not in RANK_TABS:
        return None, 'Pestaña inválida.'
    if glow not in GLOWS:
        return None, 'Color inválido.'
    return {'motto': motto, 'fav_champ': fav, 'motion': motion, 'rank_tab': tab, 'glow': glow}, None


def dump_prefs(prefs):
    return json.dumps(prefs, ensure_ascii=False)
