import random

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app import db
from app.i18n import t
from app.constants import LANE_POOLS, NUZLOCKE_LANES, NUZLOCKE_TEAM_SIZE
from app.models import NuzlockeChampion, NuzlockeRun, User, to_ms, utcnow
from app.routes.main import NUZLOCKE_HISTORY_FIRST_PAGE, match_card, profile_data
from app.services import flexroom
from app.services.sync import recompute_champion_status
from app.services.riot_api import ddragon
from app.views_helpers import infinite_roulette

nuzlocke_bp = Blueprint('nuzlocke', __name__, url_prefix='/nuzlocke')

ROULETTE_LENGTH = 50
ROULETTE_WINNER_INDEX = 40
HISTORY_PAGE_SIZE = 10


def _fail(message, status=400):
    return jsonify({'success': False, 'message': t(message)}), status


def _my_run():
    if current_user.is_retoq:
        return None
    return current_user.active_run()


def _payload():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _add_champion(run, champ_id, pool='main'):
    slot = run.champions.filter_by(pool=pool).count() + 1
    db.session.add(NuzlockeChampion(run_id=run.id, champion_id=champ_id, champion_name=champ_id,
                                    position_slot=slot, is_alive=True, pool=pool))


@nuzlocke_bp.route('/start', methods=['POST'])
@login_required
def start():
    if current_user.is_retoq:
        return _fail('Los jugadores del Reto-Q no pueden jugar Nuzlocke.')
    data = _payload()
    lane = str(data.get('lane', '')).upper()
    champs = data.get('champions') or []
    if lane not in NUZLOCKE_LANES:
        return _fail('Línea inválida.')
    if len(champs) != NUZLOCKE_TEAM_SIZE or len(set(champs)) != NUZLOCKE_TEAM_SIZE:
        return _fail(t('Elige {n} campeones distintos.', n=NUZLOCKE_TEAM_SIZE))
    if not all(isinstance(c, str) and ddragon.is_champion(c) for c in champs):
        return _fail('Campeón desconocido.')

    for old in current_user.nuzlockes.filter_by(is_active=True):
        old.is_active = False
    flex = profile_data(current_user)
    run = NuzlockeRun(user_id=current_user.id, lane=lane, start_date=utcnow(),
                      current_tier=flex['flex_tier'], current_rank=flex['flex_rank'], current_lp=flex['flex_lp'])
    db.session.add(run)
    db.session.flush()
    for c in champs:
        _add_champion(run, c)
    db.session.commit()
    return jsonify({'success': True})


@nuzlocke_bp.route('/reset', methods=['POST'])
@login_required
def reset():
    run = _my_run()
    if run:
        run.is_active = False
        run.roulette_pending = None
        db.session.commit()
    if request.is_json:
        return jsonify({'success': True})
    flash(t('Nuzlocke finalizado.'), 'success')
    return redirect(url_for('main.settings'))


@nuzlocke_bp.route('/toggle-pause', methods=['POST'])
@login_required
def toggle_pause():
    run = _my_run()
    if run:
        run.set_paused(not run.is_paused)
        db.session.commit()
        flash(t('Radar en pausa: tus partidas Flex y Ranked 5s no contarán.') if run.is_paused else 'Radar reanudado.', 'success')
    return redirect(url_for('main.settings', _anchor='nuzlocke'))


# --- Division reward: roulette ---------------------------------------------
@nuzlocke_bp.route('/roulette/spin', methods=['POST'])
@login_required
def roulette_spin():
    run = _my_run()
    if not run or not (run.reward_division or infinite_roulette(current_user)):
        return _fail('No tienes tiradas disponibles.')
    owned = {c.champion_id for c in run.champions}
    # A result already drawn stays drawn: spinning again replays it instead of re-rolling.
    if run.roulette_pending and run.roulette_pending not in owned:
        winner = run.roulette_pending
        pool = [c for c in LANE_POOLS.get(run.lane, []) if c not in owned] or [winner]
        return _spin_reply(winner, pool)
    pool = [c for c in LANE_POOLS.get(run.lane, []) if c not in owned] or \
           [c for c in ddragon.champ_ids if c not in owned]
    if not pool:
        return _fail('No quedan campeones para sortear.')
    winner = random.choice(pool)
    run.roulette_pending = winner
    db.session.commit()
    return _spin_reply(winner, pool)


def _spin_reply(winner, pool):
    filler = [random.choice(pool) for _ in range(ROULETTE_LENGTH)]
    filler[ROULETTE_WINNER_INDEX] = winner
    items = [{'id': c, 'img': ddragon.champion_img(c)} for c in filler]
    return jsonify({'success': True, 'items': items, 'winner_index': ROULETTE_WINNER_INDEX,
                    'winner_data': items[ROULETTE_WINNER_INDEX]})


def _pending_roulette(run):
    if not run or not (run.reward_division or infinite_roulette(current_user)):
        return None
    return run.roulette_pending


@nuzlocke_bp.route('/roulette/accept', methods=['POST'])
@login_required
def roulette_accept():
    run = _my_run()
    champ = _pending_roulette(run)
    if not champ:
        return _fail('Primero gira la ruleta.')
    if run.champions.filter_by(champion_id=champ).first():
        return _fail('Ya tienes ese campeón.')
    if infinite_roulette(current_user):  # dev testing: keep spinning without growing the team
        run.roulette_pending = None
        db.session.commit()
        return jsonify({'success': True})
    _add_champion(run, champ)
    run.reward_division = False
    run.roulette_pending = None
    db.session.commit()
    return jsonify({'success': True})


@nuzlocke_bp.route('/roulette/gamble', methods=['POST'])
@login_required
def roulette_gamble():
    """Double or nothing: YES lets you spin again, NO loses the reward."""
    run = _my_run()
    if not _pending_roulette(run):
        return _fail('Primero gira la ruleta.')
    result = random.choice(['YES', 'NO'])
    run.roulette_pending = None  # YES: a fresh spin; NO: the reward is gone
    if result == 'NO':
        run.reward_division = False
    db.session.commit()
    return jsonify({'success': True, 'result': result})


# --- Tier reward: recruit or revive ----------------------------------------
@nuzlocke_bp.route('/recruit', methods=['POST'])
@login_required
def recruit():
    run = _my_run()
    champ = str(_payload().get('champion_id', ''))
    if not run or not run.reward_tier:
        return _fail('No tienes un premio de rango disponible.')
    if any(not c.is_alive for c in run.main_champions()):
        return _fail('Tienes campeones muertos: usa el premio para revivir.')
    if not ddragon.is_champion(champ):
        return _fail('Campeón desconocido.')
    if run.champions.filter_by(champion_id=champ).first():
        return _fail('Ya tienes ese campeón.')
    _add_champion(run, champ)
    run.reward_tier = False
    db.session.commit()
    return jsonify({'success': True})


@nuzlocke_bp.route('/revive', methods=['POST'])
@login_required
def revive():
    run = _my_run()
    if not run or not run.reward_tier:
        return _fail('No tienes un premio de rango disponible.')
    champ = run.champions.filter_by(champion_id=str(_payload().get('champion_id', '')), pool='main').first()
    if not champ or champ.is_alive:
        return _fail('Ese campeón no está muerto.', 404)
    champ.deaths_tolerated += 1
    champ.revived_at = to_ms(utcnow())
    run.reward_tier = False
    recompute_champion_status(run)
    db.session.commit()
    return jsonify({'success': True})


# --- Secondary role ----------------------------------------------------------
def _draw_secondary(run, count):
    owned = {c.champion_id for c in run.champions}
    pool = [c for c in LANE_POOLS.get(run.secondary_lane, []) if c not in owned]
    picks = random.sample(pool, min(count, len(pool)))
    for champ in picks:
        _add_champion(run, champ, pool='secondary')
    return picks


@nuzlocke_bp.route('/secondary', methods=['POST'])
@login_required
def secondary_pick():
    """The player picks their secondary lane once; two champions of that lane are drawn for it."""
    run = _my_run()
    if not run:
        return _fail('Necesitas un Nuzlocke activo.')
    if run.secondary_lane:
        return _fail('Ya elegiste tu rol secundario.')
    lane = str(_payload().get('lane', '')).upper()
    if lane not in NUZLOCKE_LANES or lane == run.lane.upper():
        return _fail('Elige una línea distinta a la principal.')
    run.secondary_lane = lane
    picks = _draw_secondary(run, flexroom.SECONDARY_START)
    db.session.commit()
    return jsonify({'success': True, 'lane': lane,
                    'champions': [{'id': c, 'img': ddragon.champion_img(c)} for c in picks]})


@nuzlocke_bp.route('/secondary/bonus', methods=['POST'])
@login_required
def secondary_bonus():
    """Third secondary champion, unlocked once by winning games in the secondary role."""
    run = _my_run()
    if not run or not run.secondary_lane:
        return _fail('Primero elige tu rol secundario.')
    if run.secondary_bonus_claimed or len(run.secondary_champions()) >= flexroom.SECONDARY_MAX:
        return _fail('Ya tienes tu tercer campeón secundario.')
    if flexroom.secondary_wins(run) < flexroom.SECONDARY_BONUS_WINS:
        return _fail(t('Necesitas {n} victorias en tu rol secundario.', n=flexroom.SECONDARY_BONUS_WINS))
    picks = _draw_secondary(run, 1)
    if not picks:
        return _fail('No quedan campeones para sortear.')
    run.secondary_bonus_claimed = True
    db.session.commit()
    return jsonify({'success': True, 'champions': [{'id': c, 'img': ddragon.champion_img(c)} for c in picks]})


# --- History ---------------------------------------------------------------
@nuzlocke_bp.route('/history/<int:user_id>/<int:page>')
def history(user_id, page):
    user = db.session.get(User, user_id) or abort(404)
    run = user.active_run()
    if not run or page < 1:
        return jsonify({'html': '', 'has_more': False})
    offset = NUZLOCKE_HISTORY_FIRST_PAGE + (page - 1) * HISTORY_PAGE_SIZE
    matches = run.matches.filter_by(is_ignored=False).offset(offset).limit(HISTORY_PAGE_SIZE + 1).all()
    html = ''.join(render_template('partials/match_card.html', match=match_card(m, 'Flex (Nuzlol)'))
                   for m in matches[:HISTORY_PAGE_SIZE])
    return jsonify({'html': html, 'has_more': len(matches) > HISTORY_PAGE_SIZE})
