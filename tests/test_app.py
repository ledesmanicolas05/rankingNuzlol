from datetime import timedelta

import pytest

from app import create_app, db
from app.models import (NuzlockeMatch, RetoQEntry, RetoQSeason, ShopItem, SoloMatch, User, to_ms, utcnow)
from app.services import retoq, sync
from app.services.riot_api import QUEUE_FLEX, QUEUE_SOLO
from tests.conftest import TestConfig


def make_user(fake, name, password='secret1'):
    acc = fake.add_account(name, 'LAS')
    user = User(riot_name=name, riot_tag='LAS', riot_puuid=acc['puuid'])
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return user


def login(client, name, password='secret1'):
    return client.post('/login', data={'riot_name': name, 'riot_tag': 'las', 'password': password})


# --- Auth & security --------------------------------------------------------
def register(client, fake, name, tag, password='secret1'):
    """Both sign-up steps: claim the Riot ID, equip the requested icon, verify."""
    r = client.post('/register', data={'riot_name': name, 'riot_tag': tag,
                                       'password': password, 'confirm_password': password})
    assert r.status_code == 302 and r.headers['Location'].endswith('/register/verify')
    with client.session_transaction() as s:
        pending = s['pending_reg']
    fake.icons[pending['puuid']] = pending['icon']
    return client.post('/register/verify')


def test_register_login_case_insensitive(client, fake_riot):
    fake_riot.add_account('Faker', 'KR1')
    r = register(client, fake_riot, 'faker', 'kr1')
    assert r.status_code == 302
    user = User.query.one()
    assert user.riot_name == 'Faker'  # canonical spelling from Riot
    client.post('/logout')
    r = client.post('/login', data={'riot_name': 'FAKER', 'riot_tag': 'Kr1', 'password': 'secret1'})
    assert r.status_code == 302 and '/summoner/Faker/KR1' in r.headers['Location']


def test_register_rejects_short_password_and_unknown_account(client, fake_riot):
    r = client.post('/register', data={'riot_name': 'Nobody', 'riot_tag': 'X',
                                       'password': 'abc', 'confirm_password': 'abc'})
    assert r.status_code == 200 and User.query.count() == 0
    r = client.post('/register', data={'riot_name': 'Nobody', 'riot_tag': 'X',
                                       'password': 'secret1', 'confirm_password': 'secret1'})
    assert User.query.count() == 0


def test_register_needs_the_requested_icon(client, fake_riot):
    acc = fake_riot.add_account('Faker', 'KR1')
    client.post('/register', data={'riot_name': 'Faker', 'riot_tag': 'KR1',
                                   'password': 'secret1', 'confirm_password': 'secret1'})
    assert User.query.count() == 0  # nothing is created before the icon check
    with client.session_transaction() as s:
        icon = s['pending_reg']['icon']
        assert 'secret1' not in str(s['pending_reg'])  # only the hash is kept
    assert icon in range(0, 29) and icon != 1  # a starter icon the account is not wearing yet
    r = client.get('/register/verify')
    assert r.status_code == 200 and f'profileicon/{icon}.png'.encode() in r.data

    r = client.post('/register/verify')  # still wearing the old icon
    assert User.query.count() == 0
    r = client.post('/register/verify', follow_redirects=True)
    assert b'Espera unos segundos' in r.data  # checks are rate limited

    with client.session_transaction() as s:
        s['pending_reg']['checked'] = 0
        s.modified = True
    fake_riot.icons[acc['puuid']] = icon
    r = client.post('/register/verify')
    assert r.status_code == 302 and '/summoner/Faker/KR1' in r.headers['Location']
    user = User.query.one()
    assert user.check_password('secret1')


def test_register_verify_without_pending_signup_goes_back(client, fake_riot):
    r = client.post('/register/verify')
    assert r.status_code == 302 and r.headers['Location'].endswith('/register')
    assert User.query.count() == 0


def test_register_restart_and_expiry(client, fake_riot):
    fake_riot.add_account('Faker', 'KR1')
    client.post('/register', data={'riot_name': 'Faker', 'riot_tag': 'KR1',
                                   'password': 'secret1', 'confirm_password': 'secret1'})
    assert client.get('/register').status_code == 302  # resumes the pending check
    assert client.get('/register?restart=1').status_code == 200
    with client.session_transaction() as s:
        assert 'pending_reg' not in s
    client.post('/register', data={'riot_name': 'Faker', 'riot_tag': 'KR1',
                                   'password': 'secret1', 'confirm_password': 'secret1'})
    with client.session_transaction() as s:
        s['pending_reg']['exp'] = 0
        s.modified = True
    assert client.get('/register/verify').headers['Location'].endswith('/register')


def test_register_lookups_are_rate_limited(client, fake_riot):
    for _ in range(10):
        client.post('/register', data={'riot_name': 'Nobody', 'riot_tag': 'X',
                                       'password': 'secret1', 'confirm_password': 'secret1'})
    r = client.post('/register', data={'riot_name': 'Nobody', 'riot_tag': 'X',
                                       'password': 'secret1', 'confirm_password': 'secret1'})
    assert 'Demasiados intentos de registro'.encode() in r.data


def test_cheat_routes_are_gone(client, fake_riot):
    make_user(fake_riot, 'Ana')
    login(client, 'Ana')
    for path in ('/cheat/division', '/cheat/tier', '/cheat/lose', '/cheat/fill-history'):
        assert client.get(path).status_code == 404


def test_csrf_enforced(fake_riot):
    class CsrfConfig(TestConfig):
        WTF_CSRF_ENABLED = True
    app = create_app(CsrfConfig)
    with app.app_context():
        db.create_all()
        make_user(fake_riot, 'Ana')
        c = app.test_client()
        r = c.post('/login', data={'riot_name': 'Ana', 'riot_tag': 'LAS', 'password': 'secret1'})
        assert r.status_code == 200 and b'CSRF' in r.data or r.status_code == 400
        db.drop_all()


def test_cosmetics_require_ownership(client, fake_riot):
    user = make_user(fake_riot, 'Ana')
    login(client, 'Ana')
    r = client.post('/api/user/update-cosmetics', json={'bg': 'kaisa.jpg', 'border': 'none'})
    assert r.status_code == 403
    item = ShopItem(name='Kaisa', type='background', image_url='kaisa.jpg', price=100)
    db.session.add(item)
    user.points = 150
    db.session.commit()
    assert client.post(f'/shop/buy/{item.id}').json['success']
    assert client.post(f'/shop/buy/{item.id}').json['success'] is False  # already owned
    assert db.session.get(User, user.id).points == 50
    assert client.post('/api/user/update-cosmetics', json={'bg': 'kaisa.jpg', 'border': 'none'}).json['success']


# --- Sync -------------------------------------------------------------------
def test_shared_solo_match_is_stored_for_both_players(app, fake_riot):
    a, b = make_user(fake_riot, 'Ana'), make_user(fake_riot, 'Beto')
    fake_riot.add_match('LA2_1', QUEUE_SOLO, to_ms(utcnow()),
                        [(a.riot_puuid, 'Ahri', True), (b.riot_puuid, 'Zed', True)])
    sync.sync_solo_matches(a)
    sync.sync_solo_matches(b)
    assert SoloMatch.query.filter_by(match_id='LA2_1').count() == 2


def test_ranking_and_profile_pages(client, fake_riot):
    user = make_user(fake_riot, 'Ana')
    fake_riot.leagues[user.riot_puuid] = [{'queueType': 'RANKED_SOLO_5x5', 'tier': 'GOLD', 'rank': 'II',
                                           'leaguePoints': 40, 'wins': 10, 'losses': 5}]
    assert client.get('/summoner/ana/las').status_code == 200   # first visit fetches data
    rows = client.get('/api/data').json
    assert rows[0]['tier'] == 'GOLD' and rows[0]['winrate'] == 66.7
    assert client.get('/summoner/Nobody/LAS').status_code == 404


# --- Nuzlocke ---------------------------------------------------------------
TEAM = ['Ahri', 'Garen', 'Lux', 'Jinx', 'Thresh', 'Zed']


def start_run(client):
    return client.post('/nuzlocke/start', json={'lane': 'MIDDLE', 'champions': TEAM})


def test_nuzlocke_start_validation_and_single_active_run(client, fake_riot):
    user = make_user(fake_riot, 'Ana')
    login(client, 'Ana')
    assert client.post('/nuzlocke/start', json={'lane': 'MIDDLE', 'champions': TEAM[:5]}).status_code == 400
    assert client.post('/nuzlocke/start', json={'lane': 'NOPE', 'champions': TEAM}).status_code == 400
    assert start_run(client).json['success']
    assert start_run(client).json['success']
    assert user.nuzlockes.filter_by(is_active=True).count() == 1


def test_death_revive_and_paused_points(client, fake_riot):
    user = make_user(fake_riot, 'Ana')
    login(client, 'Ana')
    start_run(client)
    run = user.active_run()
    now = to_ms(utcnow())
    fake_riot.add_match('LA2_10', QUEUE_FLEX, now - 60_000, [(user.riot_puuid, 'Ahri', False)])
    sync.sync_nuzlocke_matches(user, run)
    ahri = run.champions.filter_by(champion_id='Ahri').one()
    assert ahri.is_alive is False

    run.reward_tier = True
    db.session.commit()
    assert client.post('/nuzlocke/revive', json={'champion_id': 'Ahri'}).json['success']
    db.session.refresh(ahri)
    assert ahri.is_alive and ahri.deaths_tolerated == 1

    # A later loss kills the revived champion again (it used to be immortal).
    fake_riot.add_match('LA2_11', QUEUE_FLEX, to_ms(utcnow()) + 60_000, [(user.riot_puuid, 'Ahri', False)])
    run.last_update = None
    sync.sync_nuzlocke_matches(user, run)
    db.session.refresh(ahri)
    assert ahri.is_alive is False

    # Wins while paused are recorded as ignored and give no points.
    run.set_paused(True)
    db.session.commit()
    fake_riot.add_match('LA2_12', QUEUE_FLEX, to_ms(utcnow()) + 120_000, [(user.riot_puuid, 'Lux', True)])
    sync.sync_nuzlocke_matches(user, run)
    m = NuzlockeMatch.query.filter_by(match_id='LA2_12').one()
    assert m.is_ignored and m.points_awarded == 0 and db.session.get(User, user.id).points == 0


def test_roulette_winner_is_decided_by_server(client, fake_riot):
    user = make_user(fake_riot, 'Ana')
    login(client, 'Ana')
    start_run(client)
    run = user.active_run()
    assert client.post('/nuzlocke/roulette/accept').status_code == 400  # must spin first
    run.reward_division = True
    db.session.commit()
    winner = client.post('/nuzlocke/roulette/spin').json['winner_data']['id']
    assert client.post('/nuzlocke/roulette/accept', json={'champion_id': 'Garen'}).json['success']
    assert run.champions.filter_by(champion_id=winner).count() == 1
    assert run.reward_division is False


# --- Reto-Q -----------------------------------------------------------------
def solo_entry(tier='GOLD', rank='IV', lp=0, wins=10, losses=10):
    return [{'queueType': 'RANKED_SOLO_5x5', 'tier': tier, 'rank': rank, 'leaguePoints': lp,
             'wins': wins, 'losses': losses}]


def test_retoq_starts_only_when_everyone_is_ready(client, fake_riot):
    a, b = make_user(fake_riot, 'Ana'), make_user(fake_riot, 'Beto')
    for u in (a, b):
        fake_riot.leagues[u.riot_puuid] = solo_entry()
    login(client, 'Ana')
    client.post('/retoq/join')
    client.post('/retoq/ready', data={'ready': '1'})
    season = RetoQSeason.query.one()
    assert season.status == 'lobby'  # alone: cannot start

    retoq.join(b)  # a newcomer resets everybody's ready flag
    assert all(not e.is_ready for e in season.entries)
    client.post('/retoq/ready', data={'ready': '1'})
    assert season.status == 'lobby'
    retoq.set_ready(b, True)
    assert season.status == 'active' and season.started_at
    assert db.session.get(User, a.id).is_retoq
    assert [e.initial_ladder_score for e in season.entries] == [1200, 1200]  # GOLD IV 0 LP
    assert client.get('/retoq/').status_code == 200
    assert client.post('/retoq/leave').status_code == 302 and season.entries.count() == 2


def test_retoq_weekly_judgement(app, fake_riot):
    players = [make_user(fake_riot, n) for n in ('Ana', 'Beto', 'Caro')]
    for u in players:
        fake_riot.leagues[u.riot_puuid] = solo_entry()
        retoq.join(u)
    for u in players:
        retoq.set_ready(u, True)
    season = RetoQSeason.query.one()
    season.started_at = utcnow() - timedelta(days=7, hours=3)  # week 1 is over (and past the 2 h grace)
    db.session.commit()
    week_start = to_ms(season.started_at)

    ana, beto, caro = players
    for i in range(5):   # Ana: exactly 5 -> safe
        fake_riot.add_match(f'LA2_A{i}', QUEUE_SOLO, week_start + i * 3_600_000, [(ana.riot_puuid, 'Ahri', True)])
    for i in range(3):   # Beto: 3 -> out
        fake_riot.add_match(f'LA2_B{i}', QUEUE_SOLO, week_start + i * 3_600_000, [(beto.riot_puuid, 'Zed', True)])
    for i in range(6):   # Caro: 6, one is a remake that does not count -> 5 -> safe
        fake_riot.add_match(f'LA2_C{i}', QUEUE_SOLO, week_start + i * 3_600_000, [(caro.riot_puuid, 'Lux', True)],
                            duration=180 if i == 0 else 1800)

    retoq.judge_due_weeks(sync_user=sync.safe_full_update)
    entries = {e.user.riot_name: e for e in season.entries}
    assert not entries['Ana'].is_banned
    assert entries['Beto'].is_banned and 'menos' in entries['Beto'].ban_reason
    assert not entries['Caro'].is_banned
    assert season.weeks_judged == 1 and season.status == 'active'


def test_retoq_over_limit_ban_and_season_end(app, fake_riot):
    a, b = make_user(fake_riot, 'Ana'), make_user(fake_riot, 'Beto')
    for u in (a, b):
        fake_riot.leagues[u.riot_puuid] = solo_entry()
        retoq.join(u)
    retoq.set_ready(a, True)
    retoq.set_ready(b, True)
    season = RetoQSeason.query.one()
    start = to_ms(season.started_at)
    for i in range(6):
        fake_riot.add_match(f'LA2_X{i}', QUEUE_SOLO, start + 1000 + i, [(b.riot_puuid, 'Zed', False)])
    sync.sync_solo_matches(b)
    entry_b = RetoQEntry.query.filter_by(user_id=b.id).one()
    assert entry_b.is_banned and 'más' in entry_b.ban_reason

    # Next judgement: Ana is the last one standing only if she also survives; she played 0 -> out, no winner.
    season.started_at = utcnow() - timedelta(days=8)
    db.session.commit()
    retoq.judge_due_weeks(sync_user=sync.safe_full_update)
    assert season.status == 'finished' and season.winner_user_id is None
    assert not db.session.get(User, a.id).is_retoq


# --- Flex history -------------------------------------------------------------
def test_flex_history_is_stored_and_shown_apart_from_solo(client, fake_riot):
    ana = make_user(fake_riot, 'Ana')
    now = to_ms(utcnow())
    fake_riot.add_match('LA2_S1', QUEUE_SOLO, now - 60_000, [(ana.riot_puuid, 'Ahri', True)])
    fake_riot.add_match('LA2_F1', QUEUE_FLEX, now - 30_000, [(ana.riot_puuid, 'Garen', False)])
    fake_riot.add_match('LA2_F2', QUEUE_FLEX, now, [(ana.riot_puuid, 'Darius', True)])
    sync.full_update(ana)

    assert {m.match_id: m.queue_id for m in SoloMatch.query.filter_by(user_id=ana.id)} == {
        'LA2_S1': QUEUE_SOLO, 'LA2_F1': QUEUE_FLEX, 'LA2_F2': QUEUE_FLEX}
    page = client.get('/summoner/Ana/LAS').get_data(as_text=True)
    assert 'Garen' in page and 'Darius' in page and 'Ranked Flex' in page
    for modal in ('roulette-modal', 'champ-modal', 'confirm-modal'):  # used by the page scripts
        assert f'id="{modal}"' in page


def test_flex_games_do_not_count_for_retoq(app, fake_riot):
    ana = make_user(fake_riot, 'Ana')
    now = to_ms(utcnow())
    for i in range(3):
        fake_riot.add_match(f'LA2_F{i}', QUEUE_FLEX, now - i * 60_000, [(ana.riot_puuid, 'Garen', True)])
    fake_riot.add_match('LA2_S0', QUEUE_SOLO, now, [(ana.riot_puuid, 'Ahri', True)])
    sync.sync_flex_matches(ana)
    sync.sync_solo_matches(ana)
    start = utcnow() - timedelta(hours=1)
    assert retoq.count_games(ana.id, start, utcnow() + timedelta(minutes=1)) == 1


def test_nuzlocke_counts_ranked_5s_but_not_solo(client, fake_riot):
    user = make_user(fake_riot, 'Ana')
    login(client, 'Ana')
    start_run(client)
    run = user.active_run()
    now = to_ms(utcnow())
    fake_riot.add_match('LA2_R5', 9999, now - 60_000, [(user.riot_puuid, 'Ahri', True)])       # Ranked 5s
    fake_riot.add_match('LA2_SQ', QUEUE_SOLO, now - 30_000, [(user.riot_puuid, 'Ahri', True)])  # Solo/Duo
    sync.sync_nuzlocke_matches(user, run)
    recorded = {m.match_id for m in NuzlockeMatch.query.filter_by(run_id=run.id)}
    assert recorded == {'LA2_R5'}


def test_pausing_after_a_loss_does_not_save_the_champion(client, fake_riot):
    user = make_user(fake_riot, 'Ana')
    login(client, 'Ana')
    start_run(client)
    run = user.active_run()
    # The loss ended before the pause, but the worker only sees it afterwards.
    fake_riot.add_match('LA2_20', QUEUE_FLEX, to_ms(utcnow()) - 120_000, [(user.riot_puuid, 'Ahri', False)], duration=60)
    client.post('/nuzlocke/toggle-pause')
    db.session.refresh(run)
    assert run.is_paused
    sync.sync_nuzlocke_matches(user, run)
    assert NuzlockeMatch.query.filter_by(match_id='LA2_20').one().is_ignored is False
    assert run.champions.filter_by(champion_id='Ahri').one().is_alive is False


def test_password_change_needs_current_password(client, fake_riot):
    user = make_user(fake_riot, 'Ana')
    login(client, 'Ana')
    data = {'new_password': 'brandnew1', 'confirm_password': 'brandnew1'}
    client.post('/settings/change-password', data={**data, 'current_password': 'wrong'})
    db.session.refresh(user)
    assert user.check_password('secret1')
    client.post('/settings/change-password', data={**data, 'current_password': 'secret1'})
    db.session.refresh(user)
    assert user.check_password('brandnew1')


def test_login_locks_after_repeated_failures(client, fake_riot):
    make_user(fake_riot, 'Ana')
    for _ in range(5):
        login(client, 'Ana', password='nope')
    r = login(client, 'Ana')  # right password, but the account is locked for now
    assert r.status_code == 200 and b'Demasiados intentos' in r.data


def test_riot_name_change_is_followed(app, fake_riot):
    user = make_user(fake_riot, 'Ana')
    account = next(a for a in fake_riot.accounts.values() if a['puuid'] == user.riot_puuid)
    account.update(gameName='AnaNueva', tagLine='LAN')
    sync.full_update(user)
    assert (user.riot_name, user.riot_tag) == ('AnaNueva', 'LAN')


def test_display_settings_persist_for_guests_and_users(client, fake_riot):
    # Guest: stored in a cookie and rendered on <html>.
    assert client.post('/api/ui', json={'theme': 'light', 'lang': 'en'}).json['success']
    page = client.get('/login').data
    assert b'data-theme="light"' in page and b'lang="en"' in page
    assert client.post('/api/ui', json={'theme': 'neon'}).status_code == 400
    # Signed-in user: stored in prefs too, and the settings form does not wipe it.
    user = make_user(fake_riot, 'Ana')
    login(client, 'Ana')
    client.post('/api/ui', json={'lang': 'en'})
    db.session.refresh(user)
    assert user.prefs['lang'] == 'en' and b'lang="en"' in client.get('/settings').data


def test_next_reward_explains_the_target():
    from types import SimpleNamespace
    from app.services.progress import next_reward
    run = SimpleNamespace(current_tier='GOLD', current_rank='II', current_lp=13)
    at_best = next_reward(run, 'GOLD', 'II', 40)
    assert at_best['kind'] == 'division' and at_best['target'] == 'Gold I' and at_best['lp_left'] == 60
    dropped = next_reward(run, 'GOLD', 'III', 80)  # lost a division: winning it back gives nothing
    assert dropped['behind_lp'] == 20 and dropped['lp_left'] == 120
    top_div = next_reward(SimpleNamespace(current_tier='GOLD', current_rank='I', current_lp=0), 'GOLD', 'I', 50)
    assert top_div['kind'] == 'tier' and top_div['target'] == 'Platinum IV'
    assert next_reward(SimpleNamespace(current_tier='MASTER', current_rank='I', current_lp=0), 'MASTER', 'I', 10) is None


def test_feed_and_graveyard_show_the_fallen_champion(client, fake_riot):
    user = make_user(fake_riot, 'Ana')
    login(client, 'Ana')
    start_run(client)
    run = user.active_run()
    fake_riot.add_match('LA2_30', QUEUE_FLEX, to_ms(utcnow()) - 60_000, [(user.riot_puuid, 'Ahri', False)])
    sync.sync_nuzlocke_matches(user, run)
    feed = client.get('/api/feed').json
    assert any(e['kind'] == 'fell' and e['champion'] == 'Ahri' for e in feed)
    assert any(e['kind'] == 'start' for e in feed)
    page = client.get('/summoner/Ana/LAS').data.decode()
    assert 'graveyard' in page and '/match/LA2_30' in page


def test_ranking_reports_current_win_streak(client, fake_riot):
    ana, beto = make_user(fake_riot, 'Ana'), make_user(fake_riot, 'Beto')
    # Ana, newest first: W W W W (solo and flex both count) then a loss; Beto lost his last game.
    for i, (win, queue) in enumerate([(True, QUEUE_SOLO), (True, QUEUE_FLEX), (True, QUEUE_SOLO),
                                      (True, QUEUE_SOLO), (False, QUEUE_SOLO), (True, QUEUE_SOLO)]):
        db.session.add(SoloMatch(user_id=ana.id, match_id=f'A{i}', win=win, date=1000 - i, queue_id=queue))
    db.session.add(SoloMatch(user_id=beto.id, match_id='B0', win=False, date=999, queue_id=QUEUE_SOLO))
    db.session.add(SoloMatch(user_id=beto.id, match_id='B1', win=True, date=998, queue_id=QUEUE_SOLO))
    db.session.commit()
    streaks = {r['name']: r['streak'] for r in client.get('/api/data').json}
    assert streaks == {'Ana': 4, 'Beto': 0}


def test_dev_infinite_roulette_only_for_named_account_outside_production(client, fake_riot, app):
    from app.views_helpers import infinite_roulette
    ana, beto = make_user(fake_riot, 'Ana'), make_user(fake_riot, 'Beto')
    app.config['DEV_INFINITE_ROULETTE'] = 'ana'
    with app.test_request_context():
        assert infinite_roulette(ana) and not infinite_roulette(beto)
        app.config['IS_PRODUCTION'] = True
        assert not infinite_roulette(ana)


def test_riot_verification_file_serves_only_the_code(client):
    resp = client.get('/riot.txt')
    assert resp.status_code == 200
    assert resp.mimetype == 'text/plain'
    assert resp.get_data(as_text=True) == 'ccb7530e-b30d-4bb1-b93e-26456469d9a7'
