import json
import random
from datetime import timedelta

from app import db
from app.models import FlexRoom, NuzlockeChampion, NuzlockeMatch, NuzlockeRun, User, to_ms, utcnow
from app.services import flexroom, sync
from app.services.riot_api import QUEUE_FLEX, riot
from tests.test_app import TEAM, login, make_user


def give_run(user, lane, secondary=None, secondary_champs=()):
    run = NuzlockeRun(user_id=user.id, lane=lane, start_date=utcnow() - timedelta(days=1), secondary_lane=secondary)
    db.session.add(run)
    db.session.flush()
    for i, c in enumerate(TEAM):
        db.session.add(NuzlockeChampion(run_id=run.id, champion_id=c, champion_name=c, position_slot=i + 1))
    for i, c in enumerate(secondary_champs):
        db.session.add(NuzlockeChampion(run_id=run.id, champion_id=c, champion_name=c, position_slot=i + 1,
                                        pool='secondary'))
    db.session.commit()
    return run


def locked_room(*members_roles):
    """members_roles: (user, role, lane) already decided."""
    room = flexroom.create_room(members_roles[0][0])
    db.session.flush()
    for user, _, _ in members_roles[1:]:
        from app.models import FlexRoomMember
        db.session.add(FlexRoomMember(room_id=room.id, user_id=user.id, joined_at=utcnow()))
    db.session.flush()
    for m in room.members:
        _, role, lane = next(x for x in members_roles if x[0].id == m.user_id)
        m.role, m.lane = role, lane
    now = utcnow() - timedelta(minutes=30)
    room.status, room.locked_at, room.expires_at = 'locked', now, now + flexroom.SESSION_LENGTH
    for m in room.members:
        m.joined_at = now - timedelta(minutes=1)  # they were all there for the draw
    db.session.commit()
    return room


def set_position(fake, match_id, puuid, position):
    for p in fake.matches[match_id]['info']['participants']:
        if p['puuid'] == puuid:
            p['teamPosition'] = position


# --- Draw ---------------------------------------------------------------------
def test_draw_sends_duplicate_lane_to_secondary_or_free(app, fake_riot):
    ana, beto, caro, dani = (make_user(fake_riot, n) for n in ('Ana', 'Beto', 'Caro', 'Dani'))
    give_run(ana, 'SUPPORT', 'TOP', ['Darius', 'Garen2'])
    give_run(beto, 'SUPPORT', 'JUNGLE', ['Vi', 'Ekko'])
    give_run(caro, 'JUNGLE')          # takes Beto's secondary lane as her main
    room = flexroom.create_room(ana)
    db.session.flush()
    from app.models import FlexRoomMember
    for u in (beto, caro, dani):      # Dani has no Nuzlocke: always free
        db.session.add(FlexRoomMember(room_id=room.id, user_id=u.id, joined_at=utcnow()))
    db.session.commit()

    steps = flexroom.draw_roles(room, rng=random.Random(1))
    db.session.commit()
    roles = {m.user.riot_name: (m.role, m.lane) for m in room.members}
    assert roles['Caro'] == ('main', 'JUNGLE')
    assert roles['Dani'] == ('free', None)
    support_winner = next(n for n in ('Ana', 'Beto') if roles[n] == ('main', 'SUPPORT'))
    loser = 'Beto' if support_winner == 'Ana' else 'Ana'
    # Ana's secondary (TOP) is free; Beto's (JUNGLE) belongs to Caro, so he would play free.
    assert roles[loser] == (('secondary', 'TOP') if loser == 'Ana' else ('free', None))
    assert room.status == 'locked' and room.expires_at > utcnow()
    assert steps[0]['lane'] == 'SUPPORT' and set(steps[0]['candidates']) == {ana.id, beto.id}


def test_room_join_leave_and_host_only_draw(client, fake_riot):
    make_user(fake_riot, 'Ana')
    make_user(fake_riot, 'Beto')
    login(client, 'Ana')
    r = client.post('/sala/crear')
    code = r.headers['Location'].rsplit('/', 1)[-1]
    client.post('/logout')
    login(client, 'Beto')
    client.post(f'/sala/{code}/unirse')
    assert FlexRoom.query.one().members.count() == 2
    assert client.post(f'/sala/{code}/sortear').status_code == 403
    state = client.get(f'/sala/{code}/estado').json
    assert state['status'] == 'open' and state['is_member'] and not state['is_host']
    client.post(f'/sala/{code}/salir')
    assert FlexRoom.query.one().members.count() == 1


# --- Counting games -------------------------------------------------------------
def test_room_role_decides_how_flex_games_count(app, fake_riot):
    ana = make_user(fake_riot, 'Ana')
    run = give_run(ana, 'MIDDLE', 'TOP', ['Darius', 'Garen2'])
    locked_room((ana, 'secondary', 'TOP'))
    now = to_ms(utcnow())
    # Secondary champion in the secondary lane: counts, with the 25% bonus.
    fake_riot.add_match('M1', QUEUE_FLEX, now - 50_000, [(ana.riot_puuid, 'Darius', True)])
    set_position(fake_riot, 'M1', ana.riot_puuid, 'TOP')
    # Main champion while the room sent Ana to her secondary: stored, never counts.
    fake_riot.add_match('M2', QUEUE_FLEX, now - 40_000, [(ana.riot_puuid, 'Ahri', False)])
    set_position(fake_riot, 'M2', ana.riot_puuid, 'MIDDLE')
    # Secondary champion played in the wrong lane: free.
    fake_riot.add_match('M3', QUEUE_FLEX, now - 30_000, [(ana.riot_puuid, 'Garen2', False)])
    set_position(fake_riot, 'M3', ana.riot_puuid, 'BOTTOM')
    sync.sync_nuzlocke_matches(ana, run)

    m1, m2, m3 = (NuzlockeMatch.query.filter_by(match_id=i).one() for i in ('M1', 'M2', 'M3'))
    assert m1.pool == 'secondary' and not m1.is_ignored
    base = 5 * 10 - 2 * 10 + 7 * 5
    assert m1.points_awarded == round(base * flexroom.SECONDARY_POINTS_MULT)
    assert m2.pool == 'free' and m2.is_ignored
    assert m3.pool == 'free' and m3.is_ignored
    assert run.champions.filter_by(champion_id='Ahri').one().is_alive
    assert run.champions.filter_by(champion_id='Garen2').one().is_alive


def test_without_room_main_counts_as_before_and_secondary_is_ignored(app, fake_riot):
    ana = make_user(fake_riot, 'Ana')
    run = give_run(ana, 'MIDDLE', 'TOP', ['Darius', 'Garen2'])
    now = to_ms(utcnow())
    fake_riot.add_match('N1', QUEUE_FLEX, now - 50_000, [(ana.riot_puuid, 'Ahri', False)])
    set_position(fake_riot, 'N1', ana.riot_puuid, 'TOP')  # off-lane, but no room: as today
    fake_riot.add_match('N2', QUEUE_FLEX, now - 40_000, [(ana.riot_puuid, 'Darius', False)])
    sync.sync_nuzlocke_matches(ana, run)
    assert not run.champions.filter_by(champion_id='Ahri').one().is_alive
    assert NuzlockeMatch.query.filter_by(match_id='N2').first() is None
    assert run.champions.filter_by(champion_id='Darius').one().is_alive


def test_main_role_in_room_requires_the_main_lane(app, fake_riot):
    ana = make_user(fake_riot, 'Ana')
    run = give_run(ana, 'MIDDLE')
    locked_room((ana, 'main', 'MIDDLE'))
    now = to_ms(utcnow())
    fake_riot.add_match('R1', QUEUE_FLEX, now - 50_000, [(ana.riot_puuid, 'Ahri', False)])
    set_position(fake_riot, 'R1', ana.riot_puuid, 'JUNGLE')
    fake_riot.add_match('R2', QUEUE_FLEX, now - 40_000, [(ana.riot_puuid, 'Lux', False)])
    set_position(fake_riot, 'R2', ana.riot_puuid, '')  # Riot left it blank: counts as the drawn lane
    sync.sync_nuzlocke_matches(ana, run)
    assert run.champions.filter_by(champion_id='Ahri').one().is_alive
    assert not run.champions.filter_by(champion_id='Lux').one().is_alive


# --- Secondary role -------------------------------------------------------------
def test_secondary_pick_and_bonus_unlock(client, fake_riot):
    ana = make_user(fake_riot, 'Ana')
    login(client, 'Ana')
    run = give_run(ana, 'MIDDLE')
    assert client.post('/nuzlocke/secondary', json={'lane': 'MIDDLE', 'champions': ['Ahri', 'Zed']}).status_code == 400
    # The champions are chosen: they must be two different ones from that lane's pool.
    assert client.post('/nuzlocke/secondary', json={'lane': 'TOP'}).status_code == 400
    assert client.post('/nuzlocke/secondary', json={'lane': 'TOP', 'champions': ['Darius', 'Darius']}).status_code == 400
    assert client.post('/nuzlocke/secondary', json={'lane': 'TOP', 'champions': ['Darius', 'Caitlyn']}).status_code == 400
    assert client.post('/nuzlocke/secondary', json={'lane': 'TOP', 'champions': ['Darius', 'Garen']}).status_code == 400  # Garen is in the main team
    r = client.post('/nuzlocke/secondary', json={'lane': 'TOP', 'champions': ['Darius', 'Fiora']}).json
    assert r['success'] and [c['id'] for c in r['champions']] == ['Darius', 'Fiora']
    assert client.post('/nuzlocke/secondary', json={'lane': 'JUNGLE', 'champions': ['Vi', 'Lee']}).status_code == 400
    assert client.post('/nuzlocke/secondary/bonus', json={'champions': ['Riven']}).status_code == 400

    for i in range(flexroom.SECONDARY_BONUS_WINS):
        db.session.add(NuzlockeMatch(run_id=run.id, match_id=f'W{i}', champion_name='x', win=True,
                                     date=i, pool='secondary'))
    db.session.commit()
    assert client.post('/nuzlocke/secondary/bonus', json={'champions': ['Darius']}).status_code == 400  # already his
    assert client.post('/nuzlocke/secondary/bonus', json={'champions': ['Riven']}).json['success']
    assert len(run.secondary_champions()) == flexroom.SECONDARY_MAX
    assert client.post('/nuzlocke/secondary/bonus', json={'champions': ['Gnar']}).status_code == 400
    # The main team and its summary ignore the secondary pool.
    assert len(sync.run_summary(run)['champions']) == len(TEAM)


# --- Scouting ---------------------------------------------------------------------
def test_scouting_reads_live_game_once_per_window(app, fake_riot, monkeypatch):
    ana = make_user(fake_riot, 'Ana')
    give_run(ana, 'MIDDLE')
    room = locked_room((ana, 'main', 'MIDDLE'))
    calls = {'game': 0, 'league': 0}
    game = {'gameId': 77, 'gameQueueConfigId': QUEUE_FLEX, 'participants': [
        {'puuid': ana.riot_puuid, 'teamId': 100, 'championId': 266, 'riotId': 'Ana#LAS'},
        {'puuid': 'enemy-1', 'teamId': 200, 'championId': 266, 'riotId': 'Rival#LAS'}]}

    def active_game(puuid):
        calls['game'] += 1
        return game

    def league_entries(puuid):
        calls['league'] += 1
        return [{'queueType': 'RANKED_FLEX_SR', 'tier': 'GOLD', 'rank': 'II', 'leaguePoints': 40,
                 'wins': 40, 'losses': 20, 'hotStreak': True}]

    monkeypatch.setattr(riot, 'active_game', active_game, raising=False)
    monkeypatch.setattr(riot, 'league_entries', league_entries)
    monkeypatch.setattr(riot, 'champion_mastery', lambda p, k: {'championLevel': 7, 'championPoints': 350000},
                        raising=False)
    snap = flexroom.scout(room)
    assert [c['riot_id'] for c in snap['enemies']] == ['Rival#LAS']
    rival = snap['enemies'][0]
    assert rival['flex']['winrate'] == 67
    assert {t['text'] for t in rival['tags']} >= {'Main de {c}', 'En racha', 'Winrate alto'}
    assert snap['allies'][0]['is_member'] and calls['league'] == 1  # members come from our own data
    flexroom.scout(room)
    assert calls['game'] == 1  # second read inside the 30 s window uses the stored snapshot


def test_player_insights_main_role_vision_and_games_today(app, fake_riot):
    now_ms = to_ms(utcnow())
    for i, (pos, vision) in enumerate([('JUNGLE', 40), ('JUNGLE', 36), ('JUNGLE', 44), ('TOP', 20), ('UTILITY', 60)]):
        fake_riot.add_match(f'M{i}', QUEUE_FLEX, now_ms - (i + 1) * 3_600_000, [('p1', 'Vi', True)], duration=1800)
        part = fake_riot.matches[f'M{i}']['info']['participants'][0]
        part['teamPosition'], part['visionScore'] = pos, vision
    ins = flexroom.player_insights('p1')
    assert ins['main_role'] == 'JUNGLE' and ins['main_games'] == 3 and ins['sample'] == 5
    assert ins['vision'] == round(200 / 150, 2) and ins['vision_tone'] == 'good'  # 1.33/min is good for a jungler
    assert ins['games_today'] == 5  # the fake ignores the start filter: every game counts as today

    assert flexroom.player_insights('nobody') == {'games_today': 0, 'main_role': None, 'main_games': 0,
                                                  'sample': 0, 'vision': None, 'vision_tone': None}


def test_insights_fill_a_few_players_per_pass_and_stay_private(app, fake_riot, monkeypatch):
    snapshot = {'allies': [{'_puuid': f'a{i}', 'insights': None} for i in range(5)],
                'enemies': [{'_puuid': f'e{i}', 'insights': None} for i in range(5)]}
    assert flexroom._fill_insights(snapshot)
    done = [c for c in snapshot['enemies'] + snapshot['allies'] if c['insights'] is not None]
    assert len(done) == flexroom.INSIGHTS_PER_PASS and all(c['_puuid'].startswith('e') for c in done)
    while flexroom._fill_insights(snapshot):
        pass
    assert all(c['insights'] is not None for c in snapshot['allies'] + snapshot['enemies'])
    public = flexroom.public_snapshot(snapshot)
    assert all('_puuid' not in c for c in public['allies'] + public['enemies'])


def test_today_starts_at_midnight_in_argentina():
    from datetime import datetime
    # 02:00 UTC is still 23:00 of the day before in Argentina.
    start = flexroom.today_start(datetime(2026, 12, 16, 2, 0))
    assert (start.year, start.month, start.day, start.hour) == (2026, 12, 15, 0)


# --- Leaving, ending and joining late ---------------------------------------------
def test_draw_needs_at_least_two_players(client, fake_riot):
    make_user(fake_riot, 'Ana')
    login(client, 'Ana')
    code = client.post('/sala/crear').headers['Location'].rsplit('/', 1)[-1]
    r = client.post(f'/sala/{code}/sortear')
    assert r.status_code == 400 and FlexRoom.query.one().status == 'open'


def test_leaving_after_the_draw_keeps_earlier_games(client, fake_riot):
    ana, beto = make_user(fake_riot, 'Ana'), make_user(fake_riot, 'Beto')
    give_run(ana, 'MIDDLE')
    room = locked_room((ana, 'main', 'MIDDLE'), (beto, 'free', None))
    before = to_ms(utcnow() - timedelta(minutes=10))
    login(client, 'Ana')
    client.post(f'/sala/{room.code}/salir')
    after = to_ms(utcnow() + timedelta(minutes=1))
    assert flexroom.assignment_at(ana.id, before).role == 'main'  # played inside: keeps the role
    assert flexroom.assignment_at(ana.id, after) is None            # after leaving: counts as before
    assert room.host_id == beto.id and room.status == 'locked'      # the crown moves on
    assert flexroom.room_of(ana) is None
    assert client.post('/sala/crear').status_code == 302 and flexroom.room_of(ana) is not None


def test_last_one_leaving_closes_the_room(app, fake_riot):
    ana = make_user(fake_riot, 'Ana')
    room = locked_room((ana, 'free', None))
    flexroom.leave_room(room, ana)
    db.session.commit()
    assert room.status == 'closed'


def test_host_ends_the_session_for_everyone(client, fake_riot):
    ana, beto = make_user(fake_riot, 'Ana'), make_user(fake_riot, 'Beto')
    room = locked_room((ana, 'free', None), (beto, 'free', None))
    login(client, 'Beto')
    client.post(f'/sala/{room.code}/terminar')
    assert room.status == 'locked'  # only the host can end it
    client.post('/logout')
    login(client, 'Ana')
    client.post(f'/sala/{room.code}/terminar')
    assert room.status == 'closed' and room.expires_at <= utcnow()
    assert flexroom.room_of(ana) is None and flexroom.room_of(beto) is None


def test_joining_after_the_draw_takes_what_is_free(client, fake_riot):
    ana, beto, caro = (make_user(fake_riot, n) for n in ('Ana', 'Beto', 'Caro'))
    give_run(ana, 'MIDDLE')
    give_run(beto, 'TOP')
    give_run(caro, 'MIDDLE')
    room = locked_room((ana, 'main', 'MIDDLE'))
    login(client, 'Beto')
    client.post(f'/sala/{room.code}/unirse')
    client.post('/logout')
    login(client, 'Caro')
    client.post(f'/sala/{room.code}/unirse')
    roles = {m.user_id: (m.role, m.lane) for m in room.members}
    assert roles[beto.id] == ('main', 'TOP')
    assert roles[caro.id] == ('free', None)  # Mid is Ana's and Caro has no secondary
    # Games from before they joined do not count with the room role.
    assert flexroom.assignment_at(beto.id, to_ms(utcnow() - timedelta(minutes=20))) is None


def test_secondary_champions_can_change_until_played(client, fake_riot):
    ana = make_user(fake_riot, 'Ana')
    login(client, 'Ana')
    run = give_run(ana, 'MIDDLE')
    client.post('/nuzlocke/secondary', json={'lane': 'BOTTOM', 'champions': ['Yasuo', 'Swain']})
    r = client.post('/nuzlocke/secondary/champions', json={'champions': ['Caitlyn', 'Ashe']}).json
    assert r['success'] and sorted(c.champion_id for c in run.secondary_champions()) == ['Ashe', 'Caitlyn']
    assert [c.position_slot for c in run.secondary_champions()] == [1, 2]
    db.session.add(NuzlockeMatch(run_id=run.id, match_id='S1', champion_name='Ashe', win=False, date=1,
                                 pool='secondary'))
    db.session.commit()
    assert client.post('/nuzlocke/secondary/champions', json={'champions': ['Ashe', 'Sivir']}).status_code == 400
