"""Tiny translation layer: Spanish source strings are the keys, other languages are JSON catalogs.

    t('Ranking del grupo')                 -> 'Group ranking' when the UI is in English
    t('Probá de nuevo en {n} min.', n=5)   -> placeholders use str.format names

A missing translation falls back to the Spanish text, so a forgotten string never breaks a page.
The English catalog is also sent to the browser (window.I18N) for strings built in JavaScript."""
import json
import os

from flask import g, has_request_context

_DIR = os.path.join(os.path.dirname(__file__), 'translations')
_CATALOGS = {}


def catalog(lang):
    if lang not in _CATALOGS:
        try:
            with open(os.path.join(_DIR, f'{lang}.json'), encoding='utf-8') as fh:
                _CATALOGS[lang] = json.load(fh)
        except FileNotFoundError:
            _CATALOGS[lang] = {}
    return _CATALOGS[lang]


def current_lang():
    if not has_request_context():
        return 'es'
    if 'lang' not in g:
        from app.ui import ui_settings
        g.lang = ui_settings()['lang']
    return g.lang


def t(text, **values):
    text = ' '.join(text.split())
    lang = current_lang()
    out = text if lang == 'es' else catalog(lang).get(text, text)
    return out.format(**values) if values else out
