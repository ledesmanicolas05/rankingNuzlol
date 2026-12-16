import json
import logging
import re
import time
from datetime import timedelta

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, update
from sqlalchemy.orm import joinedload
from sqlalchemy.exc import IntegrityError

from app import db
from app.constants import LANE_POOLS, NUZLOCKE_LANES, OPGG_LANES, ranking_score
from app.forms import ChangePasswordForm
from app.models import NuzlockeRun, ShopItem, SoloMatch, User, user_items, utcnow
from app.i18n import t
from app.prefs import GLOWS, MOTTO_MAX, RANK_TABS, clean_prefs, dump_prefs
from app.ui import UI_COOKIE, clean_ui, ui_settings
from app.routes.auth import find_user
from app.services import flexroom, retoq
from app.services.riot_api import QUEUE_FLEX, QUEUE_SOLO, RiotAPIError, ddragon, riot
from app.services.progress import next_reward
from app.services.sync import activity_feed, default_profile, graveyard, run_summary, run_summaries, safe_full_update
from app.views_helpers import infinite_roulette, lane_icon

log = logging.getLogger(__name__)
main_bp = Blueprint('main', __name__)

# Riot Developer Portal ownership check for the production API key application.
RIOT_VERIFICATION_CODE = 'ccb7530e-b30d-4bb1-b93e-26456469d9a7'


@main_bp.route('/riot.txt')
def riot_verification():
    return current_app.response_class(RIOT_VERIFICATION_CODE, mimetype='text/plain')

MATCH_ID_RE = re.compile(r'^[A-Z0-9]{2,6}_\d{5,15}$')
NUZLOCKE_HISTORY_FIRST_PAGE = 10


def _time_ago(ms):
    if not ms:
        return ''
    secs = max(0, int(time.time() - ms / 1000))
    for size, unit in ((86400, 'd'), (3600, 'h'), (60, 'min')):
        if secs >= size:
            return t('hace {n} {unit}', n=secs // size, unit=unit)
    return 'recién'


def match_card(m, mode):
    extra = json.loads(m.match_data_json or '{}')
    try:
        k, d, a = (int(x) for x in (m.kda or '').split('/'))
        ratio = 'Perfecto' if d == 0 else f'{(k + a) / d:.2f}'
    except ValueError:
        ratio = ''
    return {
        'matchId': m.match_id, 'champion_name': m.champion_name, 'win': m.win, 'kda': m.kda, 'kda_ratio': ratio,
        'cs': extra.get('cs', 0), 'duration': extra.get('duration', ''), 'champion_img': extra.get('img', ''),
        'inventory': extra.get('inventory', []), 'result_text': 'VICTORIA' if m.win else 'DERROTA', 'mode': mode,
        'when': _time_ago(m.date), 'lane': getattr(m, 'lane', None),
    }


def history_summary(cards):
    """Wins, losses, winrate and average KDA of a list of match cards."""
    if not cards:
        return None
    wins = sum(1 for c in cards if c['win'])
    k = d = a = 0
    for c in cards:
        try:
            ki, de, asi = (int(x) for x in c['kda'].split('/'))
        except (AttributeError, ValueError):
            continue
        k, d, a = k + ki, d + de, a + asi
    n = len(cards)
    return {
        'games': n, 'wins': wins, 'losses': n - wins, 'winrate': round(wins / n * 100),
        'kills': round(k / n, 1), 'deaths': round(d / n, 1), 'assists': round(a / n, 1),
        'kda_ratio': 'Perfecto' if d == 0 else f'{(k + a) / d:.2f}',
        'streak': [c['win'] for c in cards],
    }


def profile_data(user):
    data = default_profile(user)
    if user.profile_cache:
        data.update(user.profile_cache.data)
        data['is_live'] = user.profile_cache.is_live
    return data


# ---------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------
@main_bp.route('/')
def home():
    if current_user.is_authenticated and current_user.is_retoq:
        return redirect(url_for('retoq.index'))
    tab = current_user.prefs['rank_tab'] if current_user.is_authenticated else 'NUZLOL'
    return render_template('index.html', start_tab=tab if tab in RANK_TABS else 'NUZLOL')


def _nuzlocke_row(run, s):
    row = {'active': False, 'wins': 0, 'status': 'SIN RUN', 'mvp_img': None, 'mvp_name': '---',
           'lane_img': None, 'team': [], 'alive': 0, 'kda': None, 'kda_line': None}
    if not run:
        return row
    opgg_lane = OPGG_LANES.get(run.lane.upper(), 'jungle')
    row.update(
        active=run.is_active, wins=s['total_wins'], lane_img=lane_icon(run.lane),
        alive=s['alive'] if run.is_active else 0, kda=s['kda'], kda_line=s['kda_line'],
        status='TERMINADO' if not run.is_active else ('MUERTO' if s['game_over'] else 'VIVO'),
        mvp_img=s['mvp']['img'] if s['mvp'] else None, mvp_name=s['mvp']['name'] if s['mvp'] else '---',
        team=[{
            'name': c.champion_id, 'img': ddragon.champion_img(c.champion_id), 'is_alive': c.is_alive,
            'opgg_url': f"https://www.op.gg/champions/{c.champion_id.lower()}/build/{opgg_lane}",
        } for c in s['champions']])
    return row


STREAK_WINDOW = 15  # recent ranked games read per player; longer streaks show as 15+


def win_streaks(user_ids):
    """Current ranked win streak (solo + flex) of each user, newest games first."""
    if not user_ids:
        return {}
    pos = func.row_number().over(partition_by=SoloMatch.user_id,
                                 order_by=SoloMatch.date.desc()).label('pos')
    recent = (db.session.query(SoloMatch.user_id, SoloMatch.win, pos)
              .filter(SoloMatch.user_id.in_(user_ids), SoloMatch.queue_id.in_([QUEUE_SOLO, QUEUE_FLEX]))
              .subquery())
    rows = (db.session.query(recent.c.user_id, recent.c.win)
            .filter(recent.c.pos <= STREAK_WINDOW).order_by(recent.c.user_id, recent.c.pos))
    streaks, broken = {}, set()
    for uid, win in rows:
        if uid in broken:
            continue
        if win:
            streaks[uid] = streaks.get(uid, 0) + 1
        else:
            broken.add(uid)
    return streaks


@main_bp.route('/api/data')
def ranking_data():
    users = User.query.options(joinedload(User.profile_cache)).filter_by(is_retoq=False).all()
    # Latest run of every user and its aggregates, in a fixed number of queries.
    latest = (db.session.query(func.max(NuzlockeRun.id))
              .filter(NuzlockeRun.user_id.in_([u.id for u in users])).group_by(NuzlockeRun.user_id))
    runs = {r.user_id: r for r in NuzlockeRun.query.filter(NuzlockeRun.id.in_(latest))} if users else {}
    summaries = run_summaries(list(runs.values()))
    streaks = win_streaks([u.id for u in users])
    rows = []
    for u in users:
        run = runs.get(u.id)
        p = profile_data(u)
        rows.append({
            'name': u.riot_name, 'tag': u.riot_tag,
            'url': url_for('main.summoner_profile', name=u.riot_name, tag=u.riot_tag),
            'icon': p['icon'], 'tier': p['tier'], 'rank': p['rank'], 'lp': p['lp'], 'wins': p['wins'],
            'losses': p['losses'], 'winrate': p['winrate'], 'main_lane': lane_icon(p['main_lane']),
            'top_champs': p['top_champs'], 'is_live': p.get('is_live', False),
            'streak': streaks.get(u.id, 0),
            'score': ranking_score(p['tier'], p['rank'], p['lp']),
            'flex_tier': p['flex_tier'], 'flex_rank': p['flex_rank'], 'flex_lp': p['flex_lp'],
            'flex_score': ranking_score(p['flex_tier'], p['flex_rank'], p['flex_lp']),
            'nuzlocke': _nuzlocke_row(run, summaries.get(run.id) if run else None),
        })
    rows.sort(key=lambda r: r['score'], reverse=True)
    return jsonify(rows)


@main_bp.route('/api/feed')
def feed_data():
    items = []
    for e in activity_feed():
        u = e['user']
        item = {'kind': e['kind'], 'at': e['at'], 'ago': _time_ago(e['at']), 'name': u.riot_name, 'tag': u.riot_tag,
                'url': url_for('main.summoner_profile', name=u.riot_name, tag=u.riot_tag)}
        if e['kind'] == 'start':
            item['lane'] = e['lane'].title()
        else:
            item.update(champion=e['champion'], img=e['img'], kda=e['kda'], points=e['points'],
                        match_url=url_for('main.match_detail', match_id=e['match_id']))
        items.append(item)
    return jsonify(items)


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------
def secondary_info(run):
    """The secondary role card of the profile."""
    from app.models import NuzlockeMatch
    from app.routes.nuzlocke import secondary_choices
    if not run.secondary_lane:
        choices = [l for l in NUZLOCKE_LANES if l != run.lane.upper()]
        return {'lane': None, 'choices': choices, 'pools': {l: secondary_choices(run, l) for l in choices}}
    champs = run.secondary_champions()
    wins = flexroom.secondary_wins(run)
    played = NuzlockeMatch.query.filter_by(run_id=run.id, pool='secondary').count() > 0
    return {'lane': run.secondary_lane, 'lane_img': lane_icon(run.secondary_lane), 'champions': champs,
            'opgg_lane': OPGG_LANES.get(run.secondary_lane, 'jungle'),
            'alive': sum(1 for c in champs if c.is_alive), 'wins': wins,
            'goal': flexroom.SECONDARY_BONUS_WINS, 'max': flexroom.SECONDARY_MAX,
            'bonus_ready': (not run.secondary_bonus_claimed and len(champs) < flexroom.SECONDARY_MAX
                            and wins >= flexroom.SECONDARY_BONUS_WINS),
            'bonus_done': run.secondary_bonus_claimed or len(champs) >= flexroom.SECONDARY_MAX,
            'closed': bool(champs) and not any(c.is_alive for c in champs),
            'can_change': bool(champs) and not played,
            'current': [c.champion_id for c in champs],
            'pools': {run.secondary_lane: secondary_choices(run, run.secondary_lane)}}


@main_bp.route('/summoner/<name>/<tag>')
def summoner_profile(name, tag):
    user = find_user(name, tag)
    if not user:
        abort(404)
    if not user.profile_cache or not user.profile_cache.last_full_update:
        safe_full_update(user)  # first visit of a brand new user

    player = profile_data(user)
    player.update(nombre_corto=user.riot_name, tag=user.riot_tag,
                  profile_bg=user.profile_bg or 'default.png', profile_border=user.profile_border or 'none')
    is_owner = current_user.is_authenticated and current_user.id == user.id

    def recent(queue, mode, limit=10):
        rows = user.solo_matches.filter_by(queue_id=queue).order_by(SoloMatch.date.desc()).limit(limit)
        return [match_card(m, mode) for m in rows]

    solo_matches = recent(QUEUE_SOLO, 'Ranked Solo')
    flex_matches = [] if user.is_retoq else recent(QUEUE_FLEX, 'Ranked Flex')
    top = player['top_champs'][0] if player['top_champs'] else None
    solo_data = {
        'matches': solo_matches,
        'main_champ_img': top['img'] if top else player['icon'],
        'main_champ_name': top['name'] if top else '---',
        'main_role_img': lane_icon(player['main_lane']),
        'main_role_name': player['main_lane'],
    }

    ctx = dict(player=player, user=user, is_owner=is_owner, solo_data=solo_data, is_retoq=user.is_retoq,
               flex_matches=flex_matches, solo_summary=history_summary(solo_matches),
               flex_summary=history_summary(flex_matches),
               nuzlocke=None, nuzlocke_matches=[], nuzlocke_mvp=None, is_game_over=False, all_alive=False,
               nuzlocke_lane_img=lane_icon('FILL'), has_more_history=False,
               lane_pools={lane: sorted(pool) for lane, pool in LANE_POOLS.items()},
               retoq_entry=retoq.active_entry(user) if user.is_retoq else None,
               fav_champ_img=ddragon.champion_img(user.prefs['fav_champ']) if user.prefs['fav_champ'] else None)

    run = None if user.is_retoq else user.active_run()
    if run:
        s = run_summary(run)
        matches = run.matches.filter_by(is_ignored=False).limit(NUZLOCKE_HISTORY_FIRST_PAGE + 1).all()
        ctx.update(
            nuzlocke={'lane': run.lane, 'champions': s['champions'], 'reward_division': run.reward_division or infinite_roulette(user),
                      'reward_tier': run.reward_tier, 'is_paused': run.is_paused,
                      'opgg_lane': OPGG_LANES.get(run.lane.upper(), 'jungle'),
                      'next_reward': next_reward(run, player['flex_tier'], player['flex_rank'], player['flex_lp']),
                      'graveyard': graveyard(run, s['champions']),
                      'secondary': secondary_info(run)},
            nuzlocke_matches=[match_card(m, 'Flex (Nuzlol)') for m in matches[:NUZLOCKE_HISTORY_FIRST_PAGE]],
            has_more_history=len(matches) > NUZLOCKE_HISTORY_FIRST_PAGE,
            nuzlocke_mvp=s['mvp'], is_game_over=s['game_over'], all_alive=s['all_alive'],
            nuzlocke_lane_img=lane_icon(run.lane))
    return render_template('summoner_profile.html', **ctx)


@main_bp.route('/summoner/<int:user_id>/refresh', methods=['POST'])
@login_required
def refresh_summoner(user_id):
    user = db.session.get(User, user_id) or abort(404)
    cache = user.profile_cache
    cooldown = timedelta(seconds=current_app.config['MANUAL_REFRESH_COOLDOWN_SECONDS'])
    if cache and cache.last_full_update and utcnow() - cache.last_full_update < cooldown:
        flash('Este perfil se actualizó hace muy poco. Espera un par de minutos.', 'warning')
    elif safe_full_update(user):
        flash('Perfil actualizado.', 'success')
    else:
        flash('Riot no respondió. Intenta de nuevo en un rato.', 'error')
    return redirect(url_for('main.summoner_profile', name=user.riot_name, tag=user.riot_tag))


@main_bp.route('/match/<match_id>')
def match_detail(match_id):
    if not MATCH_ID_RE.match(match_id):
        abort(404)
    try:
        data = riot.match(match_id)
    except RiotAPIError:
        log.exception('Match detail failed')
        data = None
    if not data:
        abort(404)
    info = data['info']
    max_damage = max((p['totalDamageDealtToChampions'] for p in info['participants']), default=1) or 1
    teams = {100: [], 200: []}
    for p in info['participants']:
        try:
            perk = p['perks']['styles'][0]['selections'][0]['perk']
        except (KeyError, IndexError):
            perk = None
        teams.setdefault(p['teamId'], []).append({
            'name': p.get('riotIdGameName') or p.get('summonerName', '?'), 'tag': p.get('riotIdTagline', ''),
            'champ': p['championName'], 'champ_img': ddragon.champion_img(p['championName']),
            'spell1_url': ddragon.spell_img(p['summoner1Id'], 'SummonerFlash'),
            'spell2_url': ddragon.spell_img(p['summoner2Id'], 'SummonerDot'),
            'rune_url': ddragon.rune_img(perk),
            'kda': f"{p['kills']}/{p['deaths']}/{p['assists']}",
            'kda_ratio': round((p['kills'] + p['assists']) / max(1, p['deaths']), 2),
            'gold': f"{p['goldEarned']:,}".replace(',', '.'), 'cs': p['totalMinionsKilled'] + p['neutralMinionsKilled'],
            'damage': f"{p['totalDamageDealtToChampions']:,}".replace(',', '.'),
            'damage_pct': int(p['totalDamageDealtToChampions'] / max_damage * 100),
            'vision': p['visionScore'], 'level': p['champLevel'],
            'inventory': [p.get(f'item{i}', 0) for i in range(7)],
            'registered': User.query.filter_by(riot_puuid=p['puuid']).first() is not None,
        })
    blue_win = next((t['win'] for t in info['teams'] if t['teamId'] == 100), False)
    match = {'gameMode': info['gameMode'], 'duration': f"{info['gameDuration'] // 60}m {info['gameDuration'] % 60}s",
             'blue': teams[100], 'red': teams[200], 'win': blue_win}
    return render_template('match_detail.html', match=match)


@main_bp.route('/search')
def search_users():
    query = request.args.get('q', '').strip()
    if len(query) < 2:
        return jsonify([])
    pattern = query.replace('\\', '\\\\').replace('%', r'\%').replace('_', r'\_') + '%'
    users = (User.query.filter(func.lower(User.riot_name).like(pattern.lower(), escape='\\'))
             .order_by(User.riot_name).limit(6).all())
    return jsonify([{
        'name': u.riot_name, 'tag': u.riot_tag, 'icon': profile_data(u)['icon'],
        'url': url_for('main.summoner_profile', name=u.riot_name, tag=u.riot_tag),
    } for u in users])


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
@main_bp.route('/settings')
@login_required
def settings():
    return render_template('settings.html', active_run=current_user.active_run(), player=current_user,
                           password_form=ChangePasswordForm(), prefs=current_user.prefs, glows=GLOWS,
                           motto_max=MOTTO_MAX, champ_ids=_champ_ids(), ddragon_version=ddragon.get_version(),
                           fav_img=ddragon.champion_img(fav) if (fav := current_user.prefs['fav_champ']) else None)


def _champ_ids():
    ddragon.ensure_loaded()
    return sorted(ddragon.champ_ids or {c for pool in LANE_POOLS.values() for c in pool})


@main_bp.route('/api/user/update-prefs', methods=['POST'])
@login_required
def update_prefs():
    prefs, error = clean_prefs(request.get_json(silent=True), ddragon.is_champion)
    if error:
        return jsonify({'success': False, 'message': t(error)}), 400
    # Merge: the settings form does not carry the display settings (theme, language, background).
    merged = {**current_user.prefs, **prefs}
    current_user.prefs_json = dump_prefs(merged)
    db.session.commit()
    return jsonify({'success': True, 'prefs': merged})


@main_bp.route('/api/ui', methods=['POST'])
def update_ui():
    """Theme / language / background, for guests (cookie) and users (prefs + cookie)."""
    changes = clean_ui(request.get_json(silent=True))
    if not changes:
        return jsonify({'success': False}), 400
    if current_user.is_authenticated:
        current_user.prefs_json = dump_prefs({**current_user.prefs, **changes})
        db.session.commit()
    ui = {**ui_settings(), **changes}
    resp = jsonify({'success': True, 'ui': ui})
    resp.set_cookie(UI_COOKIE, json.dumps(ui), max_age=60 * 60 * 24 * 365, samesite='Lax',
                    secure=request.is_secure, httponly=True)
    return resp


@main_bp.route('/settings/change-password', methods=['POST'])
@login_required
def change_password():
    form = ChangePasswordForm()
    if form.validate_on_submit():
        if not current_user.check_password(form.current_password.data):
            flash('La contraseña actual no es correcta.', 'error')
            return redirect(url_for('main.settings', _anchor='security'))
        current_user.set_password(form.new_password.data)
        db.session.commit()
        flash('Contraseña actualizada.', 'success')
    else:
        for errors in form.errors.values():
            for e in errors:
                flash(e, 'error')
    return redirect(url_for('main.settings', _anchor='security'))


@main_bp.route('/api/user/update-cosmetics', methods=['POST'])
@login_required
def update_cosmetics():
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    bg, border = data.get('bg', 'default.png'), data.get('border', 'none')
    if not isinstance(bg, str) or not isinstance(border, str):
        return jsonify({'success': False, 'message': t('Datos inválidos.')}), 400
    owned = {(i.type, i.image_url) for i in current_user.owned_items}
    if bg != 'default.png' and ('background', bg) not in owned:
        return jsonify({'success': False, 'message': t('No tienes ese fondo.')}), 403
    if border != 'none' and ('border', border) not in owned:
        return jsonify({'success': False, 'message': t('No tienes ese marco.')}), 403
    current_user.profile_bg, current_user.profile_border = bg, border
    db.session.commit()
    return jsonify({'success': True})


# ---------------------------------------------------------------------------
# Shop
# ---------------------------------------------------------------------------
@main_bp.route('/shop')
@login_required
def shop():
    items = ShopItem.query.order_by(ShopItem.type, ShopItem.price).all()
    owned_ids = {item.id for item in current_user.owned_items}
    return render_template('shop.html', items=items, owned_ids=owned_ids)


@main_bp.route('/shop/buy/<int:item_id>', methods=['POST'])
@login_required
def buy_item(item_id):
    item = db.session.get(ShopItem, item_id) or abort(404)
    if item in current_user.owned_items:
        return jsonify({'success': False, 'message': t('Ya posees este artículo.')})
    # Spend in one conditional UPDATE: two quick clicks (or the worker adding points at the
    # same time) can never spend the same balance twice.
    spent = db.session.execute(
        update(User).where(User.id == current_user.id, User.points >= item.price)
        .values(points=User.points - item.price))
    if spent.rowcount == 0:
        db.session.rollback()
        missing = item.price - (current_user.points or 0)
        return jsonify({'success': False, 'message': t('Te faltan {n} puntos.', n=max(missing, 1))})
    db.session.execute(user_items.insert().values(user_id=current_user.id, item_id=item.id))
    try:
        db.session.commit()
    except IntegrityError:  # the same item bought twice at once: the second one is undone
        db.session.rollback()
        return jsonify({'success': False, 'message': t('Ya posees este artículo.')})
    new_points = db.session.scalar(db.select(User.points).where(User.id == current_user.id))
    return jsonify({'success': True, 'message': t('¡Adquiriste {item}!', item=item.name), 'new_points': new_points})
