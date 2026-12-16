"""Sala Flex: friends gather before queueing, the draw settles the roles, then live scouting."""
import json

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, url_for
from flask_login import current_user, login_required

from app import db
from app.i18n import t
from app.models import FlexRoom, utcnow
from app.routes.main import profile_data, win_streaks
from app.services import flexroom
from app.services.riot_api import DDRAGON, ddragon
from app.views_helpers import lane_icon

sala_bp = Blueprint('sala', __name__, url_prefix='/sala')


def _room_or_404(code):
    room = FlexRoom.query.filter_by(code=code.upper()).first()
    if not room:
        abort(404)
    return room


def _member_card(member, room, streaks):
    user = member.user
    run = None if user.is_retoq else user.active_run()
    data = profile_data(user)
    secondary = run.secondary_champions() if run and run.secondary_lane else []
    main = run.main_champions() if run else []
    return {
        'id': user.id, 'name': user.riot_name, 'tag': user.riot_tag, 'icon': data['icon'],
        'url': url_for('main.summoner_profile', name=user.riot_name, tag=user.riot_tag),
        'is_host': user.id == room.host_id, 'is_live': bool(data.get('is_live')),
        'streak': streaks.get(user.id, 0),
        'lane': run.lane if run else None, 'lane_img': lane_icon(run.lane) if run else None,
        'secondary': run.secondary_lane if run else None,
        'secondary_img': lane_icon(run.secondary_lane) if run and run.secondary_lane else None,
        'main_alive': sum(1 for c in main if c.is_alive), 'main_total': len(main),
        'secondary_alive': sum(1 for c in secondary if c.is_alive), 'secondary_total': len(secondary),
        'flex': {'tier': data['flex_tier'], 'rank': data['flex_rank'], 'lp': data['flex_lp']},
        'role': member.role, 'assigned': member.lane,
        'assigned_img': lane_icon(member.lane) if member.lane else None,
        'champions': [{'id': c.champion_id, 'img': ddragon.champion_img(c.champion_id), 'alive': c.is_alive}
                      for c in (secondary if member.role == 'secondary' else main if member.role == 'main' else [])],
        'art': _lobby_art(secondary if member.role == 'secondary' else main),
    }


def _lobby_art(pool):
    """Tall loading-screen art of the first champion still alive, for the lobby column backdrop."""
    champ = next((c.champion_id for c in pool if c.is_alive), None)
    return f'{DDRAGON}/cdn/img/champion/loading/{champ}_0.jpg' if champ else None


def room_state(room):
    members = room.members.all()
    streaks = win_streaks([m.user_id for m in members])
    me = next((m for m in members if m.user_id == current_user.id), None)
    live = flexroom.room_is_live(room)
    lanes = {}
    for m in members:
        run = None if m.user.is_retoq else m.user.active_run()
        if run:
            lanes.setdefault(run.lane.upper(), []).append(m.user_id)
    return {
        'code': room.code, 'status': room.status if live else 'closed',
        'host': room.host_id, 'me': current_user.id, 'is_member': me is not None,
        'is_host': room.host_id == current_user.id, 'size': flexroom.ROOM_SIZE,
        'min_players': flexroom.MIN_DRAW_PLAYERS,
        'members': [_member_card(m, room, streaks) for m in members],
        'conflicts': [{'lane': lane, 'img': lane_icon(lane), 'users': ids} for lane, ids in lanes.items() if len(ids) > 1],
        'draw': json.loads(room.draw_json) if room.draw_json else None,
        'expires': int(room.expires_at.timestamp() * 1000) if room.expires_at else None,
        'now': int(utcnow().timestamp() * 1000),
        'live': flexroom.public_snapshot(flexroom.scout(room)) if live and room.status == 'locked' else None,
    }


@sala_bp.route('/')
@login_required
def index():
    mine = flexroom.room_of(current_user)
    if mine:
        return redirect(url_for('sala.room', code=mine.code))
    rooms = []
    for r in flexroom.live_rooms():
        members = r.members.all()
        rooms.append({'code': r.code, 'status': r.status, 'host': r.host,
                      'members': [{'name': m.user.riot_name, 'icon': profile_data(m.user)['icon']} for m in members],
                      'full': len(members) >= flexroom.ROOM_SIZE})
    run = None if current_user.is_retoq else current_user.active_run()
    return render_template('sala_home.html', rooms=rooms, run=run, size=flexroom.ROOM_SIZE,
                           session_hours=int(flexroom.SESSION_LENGTH.total_seconds() // 3600))


@sala_bp.route('/crear', methods=['POST'])
@login_required
def create():
    mine = flexroom.room_of(current_user)
    if mine:
        return redirect(url_for('sala.room', code=mine.code))
    room = flexroom.create_room(current_user)
    db.session.commit()
    return redirect(url_for('sala.room', code=room.code))


@sala_bp.route('/<code>')
@login_required
def room(code):
    room = _room_or_404(code)
    return render_template('sala_room.html', room=room, state=room_state(room),
                           session_hours=int(flexroom.SESSION_LENGTH.total_seconds() // 3600))


@sala_bp.route('/<code>/estado')
@login_required
def state(code):
    return jsonify(room_state(_room_or_404(code)))


@sala_bp.route('/<code>/unirse', methods=['POST'])
@login_required
def join(code):
    room = _room_or_404(code)
    if room.status == 'closed' or not flexroom.room_is_live(room):
        flash(t('Esta sala ya no acepta jugadores.'), 'warning')
    elif room.members.filter_by(user_id=current_user.id).first():
        pass
    elif flexroom.room_of(current_user):
        flash(t('Ya estás en otra sala.'), 'warning')
    elif room.members.count() >= flexroom.ROOM_SIZE:
        flash(t('La sala está llena.'), 'warning')
    else:
        member = flexroom.join_room(room, current_user)
        db.session.commit()
        if room.status == 'locked':
            note = {'main': t('Te tocó tu línea principal.'), 'secondary': t('Te tocó tu línea secundaria.'),
                    'free': t('Las líneas que podías jugar ya estaban tomadas: jugás libre.')}[member.role]
            flash(note, 'success' if member.role != 'free' else 'warning')
    return redirect(url_for('sala.room', code=room.code))


@sala_bp.route('/<code>/salir', methods=['POST'])
@login_required
def leave(code):
    room = _room_or_404(code)
    if room.members.filter_by(user_id=current_user.id).first():
        flexroom.leave_room(room, current_user)
        db.session.commit()
    return redirect(url_for('sala.index'))


@sala_bp.route('/<code>/terminar', methods=['POST'])
@login_required
def end(code):
    room = _room_or_404(code)
    if room.host_id != current_user.id:
        flash(t('Solo quien armó la sala puede terminarla.'), 'warning')
        return redirect(url_for('sala.room', code=room.code))
    if room.status != 'closed':
        flexroom.close_room(room)
        db.session.commit()
        flash(t('Sesión terminada. Las partidas que jugaron hasta ahora quedan contadas.'), 'success')
    return redirect(url_for('sala.index'))


@sala_bp.route('/<code>/sortear', methods=['POST'])
@login_required
def draw(code):
    room = _room_or_404(code)
    if room.host_id != current_user.id:
        return jsonify({'success': False, 'message': t('Solo quien armó la sala puede sortear.')}), 403
    if room.status != 'open' or not flexroom.room_is_live(room):
        return jsonify({'success': False, 'message': t('Esta sala ya se sorteó.')}), 400
    if room.members.count() < flexroom.MIN_DRAW_PLAYERS:
        return jsonify({'success': False, 'message': t('Hacen falta al menos {n} jugadores para sortear.',
                                                         n=flexroom.MIN_DRAW_PLAYERS)}), 400
    flexroom.draw_roles(room)
    db.session.commit()
    return jsonify({'success': True})
