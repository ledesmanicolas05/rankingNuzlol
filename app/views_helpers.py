from flask_login import current_user

from app.config import Config
from app.services.riot_api import ddragon


def infinite_roulette(user):
    """Dev-only: the account named in DEV_INFINITE_ROULETTE can spin forever (never in production)."""
    from flask import current_app
    name = current_app.config.get('DEV_INFINITE_ROULETTE')
    return bool(name) and not current_app.config.get('IS_PRODUCTION') and bool(user) \
        and getattr(user, 'riot_name', '').lower() == name.lower()


LANE_LABELS = {'TOP': 'Top', 'JUNGLE': 'Jungla', 'MIDDLE': 'Mid', 'BOTTOM': 'ADC', 'SUPPORT': 'Support'}


def lane_label(lane):
    return LANE_LABELS.get((lane or '').upper(), lane or '')


def lane_icon(lane):
    return Config.LANE_ICONS.get((lane or 'FILL').upper(), Config.LANE_ICONS['FILL'])


CREST_URL = ('https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-static-assets/'
             'global/default/images/ranked-mini-crests/{}.svg')


def rank_crest(tier):
    return CREST_URL.format((tier or 'unranked').lower())


def register_template_helpers(app):
    from app.i18n import catalog, t
    from app.ui import ui_settings

    app.jinja_env.globals['t'] = t  # global, so imported macros can translate too

    @app.context_processor
    def inject_ui():
        ui = ui_settings()
        return {'ui': ui, 'i18n_catalog': catalog(ui['lang']) if ui['lang'] != 'es' else {}}

    @app.context_processor
    def inject_globals():
        icon = None
        if current_user.is_authenticated and current_user.profile_cache:
            icon = current_user.profile_cache.data.get('icon')
        return {
            'ddragon_version': ddragon.get_version(),
            'default_icon': ddragon.profile_icon(29),
            'my_icon': icon,
            'lane_icon': lane_icon,
            'lane_label': lane_label,
            'rank_crest': rank_crest,
            'item_img': ddragon.item_img,
            'champion_img': ddragon.champion_img,
        }

    @app.errorhandler(404)
    def not_found(_):
        from flask import render_template
        return render_template('error.html', code=404, message='No encontramos lo que buscabas.'), 404

    @app.errorhandler(500)
    def server_error(_):
        from flask import render_template
        from app import db
        db.session.rollback()
        return render_template('error.html', code=500, message='Algo salió mal. Intenta de nuevo en un rato.'), 500
