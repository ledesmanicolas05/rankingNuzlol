"""Flex rooms: who queues together, the role draw, how each game counts, and live scouting."""
import json
import logging
import random
import secrets
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_, update as sa_update

from app import db
from app.models import FlexRoom, FlexRoomMember, NuzlockeMatch, User, utcnow
from app.services.riot_api import QUEUE_FLEX, RiotAPIError, ddragon, riot

log = logging.getLogger(__name__)

ROOM_SIZE = 5
MIN_DRAW_PLAYERS = 2                  # a draw needs a group, not one player alone
OPEN_ROOM_TTL = timedelta(hours=2)    # an open room nobody locked disappears after this
SESSION_LENGTH = timedelta(hours=4)   # how long a draw keeps deciding the roles
LIVE_CHECK_EVERY = timedelta(seconds=30)

# Live insights per player (main role, games today, vision). They cost a few Riot calls each, so a
# snapshot fills them a few players per live check instead of all ten in one request.
INSIGHT_GAMES = 5            # recent ranked games read for the main role and vision
INSIGHTS_PER_PASS = 3
INSIGHT_MAX_TRIES = 2
LOCAL_TZ = timezone(timedelta(hours=-3))   # Argentina has no daylight saving time
MIN_INSIGHT_GAME_SECONDS = 300             # remakes say nothing about role or vision
# Vision score per minute: (below this is weak, from this up is good), by role.
VISION_BENCH = {'SUPPORT': (1.4, 2.2), 'JUNGLE': (0.8, 1.2)}
VISION_BENCH_DEFAULT = (0.55, 0.9)

SECONDARY_START = 2        # champions drawn when the secondary role is picked
SECONDARY_MAX = 3
SECONDARY_BONUS_WINS = 3   # secondary wins that unlock the third champion
SECONDARY_POINTS_MULT = 1.25

CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'


def position_of(participant):
    """Riot's teamPosition in our lane names; '' when Riot did not decide one."""
    pos = (participant.get('teamPosition') or '').upper()
    return 'SUPPORT' if pos == 'UTILITY' else pos


def ms_to_dt(ms):
    return datetime.fromtimestamp((ms or 0) / 1000, tz=timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Rooms
# ---------------------------------------------------------------------------
def room_is_live(room, now=None):
    now = now or utcnow()
    if room.status == 'open':
        return now - room.created_at < OPEN_ROOM_TTL
    if room.status == 'locked':
        return bool(room.expires_at) and now < room.expires_at
    return False


def live_rooms():
    now = utcnow()
    rooms = (FlexRoom.query.filter(or_(
        and_(FlexRoom.status == 'open', FlexRoom.created_at > now - OPEN_ROOM_TTL),
        and_(FlexRoom.status == 'locked', FlexRoom.expires_at > now)))
        .order_by(FlexRoom.created_at.desc()).all())
    return rooms


def room_of(user):
    """The live room the user is in, if any."""
    for room in (FlexRoom.query.join(FlexRoomMember, FlexRoomMember.room_id == FlexRoom.id)
                 .filter(FlexRoomMember.user_id == user.id, FlexRoomMember.left_at.is_(None),
                         FlexRoom.status != 'closed')
                 .order_by(FlexRoom.created_at.desc())):
        if room_is_live(room):
            return room
    return None


def create_room(host):
    code = None
    for _ in range(20):
        candidate = ''.join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        if not FlexRoom.query.filter_by(code=candidate).first():
            code = candidate
            break
    room = FlexRoom(code=code or secrets.token_hex(4).upper(), host_id=host.id, status='open', created_at=utcnow())
    db.session.add(room)
    db.session.flush()
    db.session.add(FlexRoomMember(room_id=room.id, user_id=host.id, joined_at=utcnow()))
    return room


def leave_room(room, user, now=None):
    """Before the draw the member is simply removed. After it they are marked as gone, so the games
    they played inside keep their role. The host hands the room over; an empty room closes."""
    now = now or utcnow()
    member = FlexRoomMember.query.filter_by(room_id=room.id, user_id=user.id, left_at=None).first()
    if member is None:
        return
    if room.status == 'open':
        db.session.delete(member)
    else:
        member.left_at = now
    db.session.flush()
    rest = room.members.all()
    if not rest:
        close_room(room, now)
    elif room.host_id == user.id:
        room.host_id = rest[0].user_id


def close_room(room, now=None):
    """End the room for everyone. Games played before this moment still count with their roles."""
    now = now or utcnow()
    if room.status == 'locked' and room.expires_at and room.expires_at > now:
        room.expires_at = now
    room.status = 'closed'


def join_room(room, user, now=None):
    """Add a player. In a room that was already drawn they get whatever is still free: their main
    lane, else their secondary lane, else a free game (no roulette for latecomers)."""
    now = now or utcnow()
    member = FlexRoomMember.query.filter_by(room_id=room.id, user_id=user.id).first()
    if member is None:
        member = FlexRoomMember(room_id=room.id, user_id=user.id, joined_at=now)
        db.session.add(member)
    else:  # coming back after leaving
        member.joined_at, member.left_at = now, None
    member.role, member.lane = None, None
    if room.status == 'locked':
        db.session.flush()
        run = None if user.is_retoq else user.active_run()
        taken = {m.lane for m in room.members if m.lane and m.user_id != user.id}
        if run and run.lane.upper() not in taken:
            member.role, member.lane = 'main', run.lane.upper()
        elif _secondary_ready(run) and run.secondary_lane.upper() not in taken:
            member.role, member.lane = 'secondary', run.secondary_lane.upper()
        else:
            member.role = 'free'
    return member


# ---------------------------------------------------------------------------
# Draw
# ---------------------------------------------------------------------------
def _secondary_ready(run):
    return bool(run and run.secondary_lane and any(c.is_alive for c in run.secondary_champions()))


def draw_roles(room, rng=random):
    """Everyone wants their main lane. A lane wanted twice is drawn: the winner stays, the rest
    move to their secondary lane; a secondary lane that is taken (or drawn and lost) means a
    free game. Players without a Nuzlocke always play free."""
    members = room.members.all()
    runs = {m.user_id: (None if m.user.is_retoq else m.user.active_run()) for m in members}
    for m in members:
        m.role, m.lane = 'free', None
    steps = []

    wanted = {}
    for m in members:
        run = runs[m.user_id]
        if run:
            wanted.setdefault(run.lane.upper(), []).append(m)
    taken, movers = set(), []
    for lane, group in wanted.items():
        order = group[:]
        rng.shuffle(order)
        winner = order[0]
        winner.role, winner.lane = 'main', lane
        taken.add(lane)
        if len(group) > 1:
            steps.append({'lane': lane, 'kind': 'main', 'winner': winner.user_id,
                          'candidates': [m.user_id for m in group]})
            movers.extend(order[1:])

    second = {}
    for m in movers:
        run = runs[m.user_id]
        if _secondary_ready(run):
            second.setdefault(run.secondary_lane.upper(), []).append(m)
    for lane, group in second.items():
        if lane in taken:
            continue  # someone plays it as their main: every mover there plays free
        order = group[:]
        rng.shuffle(order)
        winner = order[0]
        winner.role, winner.lane = 'secondary', lane
        taken.add(lane)
        if len(group) > 1:
            steps.append({'lane': lane, 'kind': 'secondary', 'winner': winner.user_id,
                          'candidates': [m.user_id for m in group]})

    now = utcnow()
    room.status, room.locked_at, room.expires_at = 'locked', now, now + SESSION_LENGTH
    room.draw_json = json.dumps({'steps': steps, 'at': int(now.timestamp() * 1000)})
    return steps


# ---------------------------------------------------------------------------
# Counting games
# ---------------------------------------------------------------------------
def assignment_at(user_id, game_ms):
    """The role a locked room gave this user for a game created at game_ms, or None."""
    at = ms_to_dt(game_ms)
    return (FlexRoomMember.query.join(FlexRoom, FlexRoomMember.room_id == FlexRoom.id)
            .filter(FlexRoomMember.user_id == user_id, FlexRoom.locked_at.isnot(None),
                    FlexRoom.locked_at <= at, FlexRoom.expires_at >= at,
                    # inside the room when the game started: drawn or joined before it, not gone yet
                    FlexRoomMember.joined_at <= at,
                    or_(FlexRoomMember.left_at.is_(None), FlexRoomMember.left_at >= at))
            .order_by(FlexRoom.locked_at.desc()).first())


def classify_game(user, run, pool, participant, game_ms):
    """How a Flex game with one of the run's champions counts: 'main', 'secondary', 'free'
    (stored, never counts) or None (not a Nuzlocke game at all).

    Without a room nothing changes: main champions count wherever they are played and the
    secondary team cannot be used. Inside a room the game must match the drawn role and lane."""
    member = assignment_at(user.id, game_ms)
    if member is None:
        return 'main' if pool == 'main' else None
    played = position_of(participant)
    if member.role == 'main':
        return 'main' if pool == 'main' and played in ('', (run.lane or '').upper()) else 'free'
    if member.role == 'secondary':
        lane = (run.secondary_lane or '').upper()
        return 'secondary' if pool == 'secondary' and played in ('', lane) else 'free'
    return 'free'


def secondary_wins(run):
    return NuzlockeMatch.query.filter_by(run_id=run.id, pool='secondary', win=True, is_ignored=False).count()


# ---------------------------------------------------------------------------
# Live scouting
# ---------------------------------------------------------------------------
def _claim_live_check(room, now):
    """One request per room does the Riot calls; the others read what it stored."""
    res = db.session.execute(
        sa_update(FlexRoom).where(FlexRoom.id == room.id, or_(
            FlexRoom.live_checked_at.is_(None), FlexRoom.live_checked_at < now - LIVE_CHECK_EVERY))
        .values(live_checked_at=now))
    db.session.commit()
    return res.rowcount == 1


def _entry(entries, queue_type):
    e = next((x for x in entries if x.get('queueType') == queue_type), None)
    if not e:
        return None
    games = e.get('wins', 0) + e.get('losses', 0)
    return {'tier': e.get('tier', 'UNRANKED'), 'rank': e.get('rank', ''), 'lp': e.get('leaguePoints', 0),
            'wins': e.get('wins', 0), 'losses': e.get('losses', 0),
            'winrate': round(e.get('wins', 0) / games * 100) if games else 0,
            'hot': bool(e.get('hotStreak')), 'veteran': bool(e.get('veteran')),
            'fresh': bool(e.get('freshBlood'))}


def _tags(ranked, mastery_points, champ):
    tags = []
    if mastery_points is None or mastery_points < 10000:
        tags.append(('bad', 'Primera vez con {c}' if not mastery_points else 'Poca experiencia con {c}'))
    elif mastery_points >= 300000:
        tags.append(('good', 'Main de {c}'))
    elif mastery_points >= 100000:
        tags.append(('good', 'Experto en {c}'))
    if ranked:
        if ranked['hot']:
            tags.append(('good', 'En racha'))
        games = ranked['wins'] + ranked['losses']
        if games >= 20 and ranked['winrate'] >= 58:
            tags.append(('good', 'Winrate alto'))
        elif games >= 20 and ranked['winrate'] <= 45:
            tags.append(('bad', 'Winrate bajo'))
        if ranked['veteran']:
            tags.append(('info', 'Veterano'))
        if ranked['fresh']:
            tags.append(('info', 'Recién ascendido'))
    return [{'tone': tone, 'text': text, 'champ': champ} for tone, text in tags]


def today_start(now=None):
    """Midnight of the current day in Argentina, as an aware datetime."""
    now = (now or utcnow()).replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def player_insights(puuid, now=None):
    """Main role and vision from the last ranked games, and how many games they already played today."""
    today = riot.match_ids(puuid, count=20, start_time=today_start(now).timestamp())
    recent = riot.match_ids(puuid, count=INSIGHT_GAMES, match_type='ranked')
    roles, vision, minutes, games = Counter(), 0.0, 0.0, 0
    for match_id in recent:
        info = (riot.match(match_id) or {}).get('info') or {}
        me = next((x for x in info.get('participants', []) if x.get('puuid') == puuid), None)
        seconds = info.get('gameDuration') or 0
        if not me or seconds < MIN_INSIGHT_GAME_SECONDS:
            continue
        games += 1
        if position_of(me):
            roles[position_of(me)] += 1
        vision += me.get('visionScore') or 0
        minutes += seconds / 60
    main, main_games = roles.most_common(1)[0] if roles else (None, 0)
    per_min = round(vision / minutes, 2) if minutes else None
    tone = None
    if per_min is not None:
        low, high = VISION_BENCH.get(main, VISION_BENCH_DEFAULT)
        tone = 'good' if per_min >= high else 'bad' if per_min < low else 'ok'
    return {'games_today': len(today), 'main_role': main, 'main_games': main_games, 'sample': games,
            'vision': per_min, 'vision_tone': tone}


def _fill_insights(snapshot, now=None):
    """Compute insights for the next few players still missing them. Returns True if anything changed."""
    pending = [c for c in snapshot['enemies'] + snapshot['allies']
               if c.get('insights') is None and c.get('_puuid') and c.get('_tries', 0) < INSIGHT_MAX_TRIES]
    for card in pending[:INSIGHTS_PER_PASS]:
        try:
            card['insights'] = player_insights(card['_puuid'], now)
        except RiotAPIError as exc:
            card['_tries'] = card.get('_tries', 0) + 1
            log.warning('Insights failed for a live player: %s', exc)
            if card['_tries'] >= INSIGHT_MAX_TRIES:
                card['insights'] = {'unavailable': True}
    return bool(pending)


def public_snapshot(snapshot):
    """The snapshot without the fields only the server needs (puuids, retry counters)."""
    if not snapshot:
        return snapshot
    clean = lambda cards: [{k: v for k, v in c.items() if not k.startswith('_')} for c in cards]
    return {**snapshot, 'allies': clean(snapshot['allies']), 'enemies': clean(snapshot['enemies'])}


def _scout_participant(p, app_user, flex_queue):
    champ = ddragon.champ_by_key.get(str(p.get('championId')), '')
    card = {'riot_id': p.get('riotId') or '', 'champion': champ,
            'champ_img': ddragon.champion_img(champ) if champ else '', 'team': p.get('teamId'),
            'is_member': app_user is not None, 'profile': None,
            '_puuid': p.get('puuid'), 'insights': None if p.get('puuid') else {'unavailable': True}}
    if app_user is not None:
        from app.routes.main import profile_data, win_streaks
        data = profile_data(app_user)
        streak = win_streaks([app_user.id]).get(app_user.id, 0)
        tags = []
        if streak >= 3:
            word = 'Imparable' if streak >= 8 else 'En llamas' if streak >= 5 else 'En racha'
            tags.append({'tone': 'good', 'text': word, 'champ': champ})
        solo = {'tier': data['tier'], 'rank': data['rank'], 'lp': data['lp'], 'wins': data['wins'],
                'losses': data['losses'], 'winrate': data['winrate'], 'hot': False, 'veteran': False, 'fresh': False}
        flex = {'tier': data['flex_tier'], 'rank': data['flex_rank'], 'lp': data['flex_lp'],
                'wins': data['flex_wins'], 'losses': data['flex_losses'], 'winrate': data['flex_winrate'],
                'hot': False, 'veteran': False, 'fresh': False}
        card.update(riot_id=app_user.riot_id, solo=solo, flex=flex, mastery=None, tags=tags,
                    profile=[app_user.riot_name, app_user.riot_tag])
        return card
    entries = riot.league_entries(p['puuid']) if p.get('puuid') else []
    solo, flex = _entry(entries, 'RANKED_SOLO_5x5'), _entry(entries, 'RANKED_FLEX_SR')
    mastery = riot.champion_mastery(p['puuid'], p.get('championId')) if p.get('puuid') and champ else None
    points = mastery.get('championPoints') if mastery else None
    card.update(solo=solo, flex=flex,
                mastery={'level': mastery.get('championLevel'), 'points': points} if mastery else None,
                tags=_tags(flex if flex_queue else solo, points, champ))
    return card


def scout(room):
    """Scouting of the game the room is playing, refreshed at most every 30 s. Returns the stored
    snapshot (or None) and never raises on Riot errors."""
    now = utcnow()
    if room.status != 'locked' or not room_is_live(room, now) or not _claim_live_check(room, now):
        return json.loads(room.live_json) if room.live_json else None
    users = [m.user for m in room.members if m.user.riot_puuid]
    users.sort(key=lambda u: not (u.profile_cache and u.profile_cache.is_live))
    if not users:
        return None
    try:
        game = riot.active_game(users[0].riot_puuid)
        if not game:
            room.live_game_id, room.live_json = None, None
            db.session.commit()
            return None
        if game.get('gameId') == room.live_game_id and room.live_json:
            snapshot = json.loads(room.live_json)
            if _fill_insights(snapshot, now):
                room.live_json = json.dumps(snapshot)
                db.session.commit()
            return snapshot
        ddragon.ensure_loaded()
        puuids = [p.get('puuid') for p in game.get('participants', []) if p.get('puuid')]
        known = {u.riot_puuid: u for u in User.query.filter(User.riot_puuid.in_(puuids))} if puuids else {}
        flex_queue = game.get('gameQueueConfigId') == QUEUE_FLEX
        ours = next((p.get('teamId') for p in game['participants'] if p.get('puuid') == users[0].riot_puuid), None)
        cards = [_scout_participant(p, known.get(p.get('puuid')), flex_queue) for p in game['participants']]
        snapshot = {'game_id': game.get('gameId'), 'queue': game.get('gameQueueConfigId'),
                    'started': game.get('gameStartTime') or 0,
                    'allies': [c for c in cards if c['team'] == ours],
                    'enemies': [c for c in cards if c['team'] != ours]}
        _fill_insights(snapshot, now)
        room.live_game_id, room.live_json = game.get('gameId'), json.dumps(snapshot)
        db.session.commit()
        return snapshot
    except RiotAPIError as exc:
        db.session.rollback()
        log.warning('Scouting failed for room %s: %s', room.code, exc)
        return json.loads(room.live_json) if room.live_json else None
