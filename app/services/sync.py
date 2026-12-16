"""Pulls data from Riot and persists it. Called by the background worker and,
for a few on-demand actions (registration, manual refresh), by the web app."""
import json
import logging
from collections import Counter
from datetime import timedelta

from flask import current_app
from sqlalchemy import update as sa_update

from app import db
from app.constants import division_value, ladder_score, tier_value
from app.models import (NuzlockeChampion, NuzlockeMatch, NuzlockeRun, ProfileCache, SoloMatch, SoloStats, User,
                        to_ms, utcnow)
from app.services import flexroom, retoq
from app.services.riot_api import QUEUE_FLEX, QUEUE_SOLO, RiotAPIError, ddragon, riot

log = logging.getLogger(__name__)

SOLO_HISTORY_KEEP = 50
NUZLOCKE_START_BUFFER_MS = 5 * 60 * 1000


def _duration_text(seconds):
    return f'{seconds // 60}m {seconds % 60}s'


def _participant(info, puuid):
    return next((p for p in info['participants'] if p['puuid'] == puuid), None)


def _norm_champ(name):
    name = (name or '').lower()
    return 'monkeyking' if name == 'wukong' else name


def get_cache(user):
    if not user.profile_cache:
        user.profile_cache = ProfileCache(user_id=user.id, data_json='{}')
        db.session.add(user.profile_cache)
    return user.profile_cache


def default_profile(user):
    return {
        'tier': 'UNRANKED', 'rank': '', 'lp': 0, 'wins': 0, 'losses': 0, 'winrate': 0,
        'flex_tier': 'UNRANKED', 'flex_rank': '', 'flex_lp': 0, 'flex_wins': 0, 'flex_losses': 0, 'flex_winrate': 0,
        'top_champs': [], 'main_lane': 'FILL', 'icon': ddragon.profile_icon(29), 'level': 1,
    }


# ---------------------------------------------------------------------------
# Profile (league entries, mastery, icon)
# ---------------------------------------------------------------------------
def refresh_profile(user):
    """Fetch rank/icon/mastery for one user and store them. Raises RiotAPIError."""
    data = default_profile(user)
    data.update(get_cache(user).data)

    entries = riot.league_entries(user.riot_puuid)
    solo = next((e for e in entries if e['queueType'] == 'RANKED_SOLO_5x5'), None)
    flex = next((e for e in entries if e['queueType'] == 'RANKED_FLEX_SR'), None)

    if solo:
        games = solo['wins'] + solo['losses']
        data.update(tier=solo['tier'], rank=solo['rank'], lp=solo['leaguePoints'], wins=solo['wins'],
                    losses=solo['losses'], winrate=round(solo['wins'] / games * 100, 1) if games else 0)
    else:
        data.update(tier='UNRANKED', rank='', lp=0, wins=0, losses=0, winrate=0)
    if flex:
        games = flex['wins'] + flex['losses']
        data.update(flex_tier=flex['tier'], flex_rank=flex['rank'], flex_lp=flex['leaguePoints'],
                    flex_wins=flex['wins'], flex_losses=flex['losses'],
                    flex_winrate=round(flex['wins'] / games * 100, 1) if games else 0)
    else:
        data.update(flex_tier='UNRANKED', flex_rank='', flex_lp=0, flex_wins=0, flex_losses=0, flex_winrate=0)

    summoner = riot.summoner_by_puuid(user.riot_puuid)
    if summoner:
        data['icon'] = ddragon.profile_icon(summoner['profileIconId'])
        data['level'] = summoner['summonerLevel']

    top = []
    for m in riot.top_masteries(user.riot_puuid, 3):
        champ = ddragon.champ_by_key.get(str(m['championId']))
        if champ:
            top.append({'name': champ, 'img': ddragon.champion_img(champ)})
    data['top_champs'] = top

    lanes = [m.lane for m in user.solo_matches.filter_by(queue_id=QUEUE_SOLO).order_by(SoloMatch.date.desc()).limit(20) if m.lane]
    data['main_lane'] = Counter(lanes).most_common(1)[0][0] if lanes else 'FILL'
    if data['main_lane'] == 'UTILITY':
        data['main_lane'] = 'SUPPORT'

    cache = get_cache(user)
    cache.data = data
    cache.last_full_update = utcnow()

    _update_solo_stats(user, data)
    run = user.active_run()
    if run:
        apply_rank_rewards(run, data['flex_tier'], data['flex_rank'], data['flex_lp'])
    db.session.commit()
    return data


def _update_solo_stats(user, data):
    if not user.solo_stats:
        user.solo_stats = SoloStats(user_id=user.id)
        db.session.add(user.solo_stats)
    stats = user.solo_stats
    stats.tier, stats.rank, stats.lp = data['tier'], data['rank'], data['lp']
    stats.wins, stats.losses = data['wins'], data['losses']
    stats.ladder_score = ladder_score(stats.tier, stats.rank, stats.lp)
    stats.last_update = utcnow()
    retoq.take_snapshot_if_missing(user)


def apply_rank_rewards(run, tier, rank, lp):
    """Grant Nuzlocke rewards when the Flex rank goes above the best one recorded."""
    new_t, new_d = tier_value(tier), division_value(rank)
    old_t, old_d = tier_value(run.current_tier), division_value(run.current_rank)
    if new_t > old_t:
        run.reward_tier = True
        run.current_tier, run.current_rank, run.current_lp = tier, rank, lp
    elif new_t == old_t and new_d > old_d:
        run.reward_division = True
        run.current_rank, run.current_lp = rank, lp
    elif new_t == old_t and new_d == old_d:
        run.current_lp = lp


# ---------------------------------------------------------------------------
# SoloQ matches
# ---------------------------------------------------------------------------
def sync_ranked_matches(user, queue, count=20):
    """Store new ranked games of one queue (SoloQ or Flex) for one user. Raises RiotAPIError."""
    ids = riot.match_ids(user.riot_puuid, queue, count=count)
    known = {m for (m,) in db.session.query(SoloMatch.match_id).filter(
        SoloMatch.user_id == user.id, SoloMatch.match_id.in_(ids))} if ids else set()
    added = 0
    for match_id in ids:
        if match_id in known:
            continue
        data = riot.match(match_id)
        if not data:
            continue
        info = data['info']
        me = _participant(info, user.riot_puuid)
        if not me:
            continue
        db.session.add(SoloMatch(
            user_id=user.id, match_id=match_id, queue_id=queue, champion_name=me['championName'], win=me['win'],
            kda=f"{me['kills']}/{me['deaths']}/{me['assists']}", lane=me.get('teamPosition') or 'FILL',
            date=info['gameCreation'], duration=info['gameDuration'],
            match_data_json=json.dumps({
                'cs': me['totalMinionsKilled'] + me['neutralMinionsKilled'],
                'duration': _duration_text(info['gameDuration']),
                'img': ddragon.champion_img(me['championName']),
                'inventory': [me.get(f'item{i}', 0) for i in range(7)],
            })))
        added += 1
    db.session.flush()

    # Trim old history per queue, but never SoloQ games that a running Reto-Q still needs.
    keep_after = retoq.history_floor_ms(user) if queue == QUEUE_SOLO else None
    old = (user.solo_matches.filter_by(queue_id=queue).order_by(SoloMatch.date.desc())
           .offset(SOLO_HISTORY_KEEP).all())
    for m in old:
        if keep_after is None or (m.date or 0) < keep_after:
            db.session.delete(m)

    if queue == QUEUE_SOLO:
        retoq.check_weekly_limit(user)
    db.session.commit()
    return added


def sync_solo_matches(user, count=20):
    return sync_ranked_matches(user, QUEUE_SOLO, count)


def sync_flex_matches(user, count=20):
    return sync_ranked_matches(user, QUEUE_FLEX, count)


# ---------------------------------------------------------------------------
# Nuzlocke (Flex) matches
# ---------------------------------------------------------------------------
def _active_runs_by_puuid():
    rows = (db.session.query(User, NuzlockeRun).join(NuzlockeRun, NuzlockeRun.user_id == User.id)
            .filter(NuzlockeRun.is_active.is_(True), User.riot_puuid.isnot(None)).all())
    return {u.riot_puuid: (u, r) for u, r in rows}


SUMMONERS_RIFT = 11


def _counts_for_nuzlocke(info):
    """Flex (440) or any other ranked Summoner's Rift queue except Solo/Duo, i.e. Ranked 5s."""
    queue = info.get('queueId')
    if queue == QUEUE_FLEX:
        return True
    return queue not in (QUEUE_SOLO, None) and info.get('mapId') == SUMMONERS_RIFT


def sync_nuzlocke_matches(user, run):
    """Scan the user's recent 5-player ranked games (Flex and the Ranked 5s queue) and record them
    for *every* app player with an active Nuzlocke who took part. Raises RiotAPIError.

    Ranked 5s has no published queue id, so we ask for every *ranked* game and keep the ones on
    Summoner's Rift that are not Solo/Duo."""
    start_ms = to_ms(run.start_date) - NUZLOCKE_START_BUFFER_MS
    ids = riot.match_ids(user.riot_puuid, count=30, start_time=start_ms // 1000, match_type='ranked')
    # Solo/Duo games are already stored by sync_solo_matches: drop them without downloading.
    solo_ids = {m for (m,) in db.session.query(SoloMatch.match_id)
                .filter(SoloMatch.user_id == user.id, SoloMatch.queue_id == QUEUE_SOLO,
                        SoloMatch.match_id.in_(ids))} if ids else set()
    ids = [i for i in ids if i not in solo_ids]
    if not ids:
        run.last_update = utcnow()
        db.session.commit()
        return 0

    runs_by_puuid = _active_runs_by_puuid()
    run_ids = [r.id for _, r in runs_by_puuid.values()]
    existing = set(db.session.query(NuzlockeMatch.run_id, NuzlockeMatch.match_id)
                   .filter(NuzlockeMatch.match_id.in_(ids), NuzlockeMatch.run_id.in_(run_ids)).all())

    touched_runs = set()
    added = 0
    for match_id in ids:
        # Skip the download when every app player in this game is already recorded.
        if (run.id, match_id) in existing:
            continue
        data = riot.match(match_id)
        if not data:
            continue
        info = data['info']
        if not _counts_for_nuzlocke(info):
            continue
        for p in info['participants']:
            owner = runs_by_puuid.get(p['puuid'])
            if not owner:
                continue
            target_user, target_run = owner
            if (target_run.id, match_id) in existing:
                continue
            if info.get('gameCreation', 0) < to_ms(target_run.start_date) - NUZLOCKE_START_BUFFER_MS:
                continue
            pools = {_norm_champ(c.champion_id): c.pool for c in target_run.champions}
            pool = pools.get(_norm_champ(p['championName']))
            if pool is None:
                continue
            counted_as = flexroom.classify_game(target_user, target_run, pool, p, info.get('gameCreation', 0))
            if counted_as is None:
                continue

            ended_ms = info.get('gameEndTimestamp') or info.get('gameCreation', 0) + info.get('gameDuration', 0) * 1000
            ignored = target_run.was_paused_at(ended_ms) or counted_as == 'free'
            points = 0
            if p['win'] and not ignored:
                lane = target_run.secondary_lane if counted_as == 'secondary' else target_run.lane
                if (lane or '').upper() == 'SUPPORT':
                    points = p['kills'] * 10 - p['deaths'] * 7 + p['assists'] * 10
                else:
                    points = p['kills'] * 10 - p['deaths'] * 10 + p['assists'] * 5
                points = max(0, points)
                if counted_as == 'secondary':  # covering another lane for the group pays more
                    points = round(points * flexroom.SECONDARY_POINTS_MULT)
                # SQL-side increment (SET points = points + n): never overwrites a purchase made meanwhile.
                db.session.execute(sa_update(User).where(User.id == target_user.id)
                                   .values(points=User.points + points))

            db.session.add(NuzlockeMatch(
                run_id=target_run.id, match_id=match_id, champion_name=p['championName'], win=p['win'],
                kda=f"{p['kills']}/{p['deaths']}/{p['assists']}", date=info['gameCreation'],
                is_ignored=ignored, points_awarded=points, pool=counted_as,
                match_data_json=json.dumps({
                    'cs': p['totalMinionsKilled'] + p['neutralMinionsKilled'],
                    'duration': _duration_text(info['gameDuration']),
                    'img': ddragon.champion_img(p['championName']),
                    'inventory': [p.get(f'item{i}', 0) for i in range(7)],
                })))
            existing.add((target_run.id, match_id))
            touched_runs.add(target_run)
            added += 1

    db.session.flush()
    for r in touched_runs | {run}:
        recompute_champion_status(r)
    run.last_update = utcnow()
    db.session.commit()
    return added


def recompute_champion_status(run):
    """A champion is dead if it lost a counted game after its last revive."""
    losses = {}
    for name, date in (db.session.query(NuzlockeMatch.champion_name, NuzlockeMatch.date)
                       .filter_by(run_id=run.id, win=False, is_ignored=False)):
        key = _norm_champ(name)
        losses[key] = max(losses.get(key, 0), date or 0)
    for champ in run.champions:
        last_loss = losses.get(_norm_champ(champ.champion_id), 0)
        champ.is_alive = not (last_loss and last_loss > (champ.revived_at or 0))


def graveyard(run, champs):
    """Dead champions of a run with the counted loss that killed each one (newest first)."""
    dead = [c for c in champs if not c.is_alive]
    if not dead:
        return []
    losses = (NuzlockeMatch.query.filter_by(run_id=run.id, win=False, is_ignored=False)
              .order_by(NuzlockeMatch.date.desc()).all())
    out = []
    for c in dead:
        key = _norm_champ(c.champion_id)
        killer = next((m for m in losses if _norm_champ(m.champion_name) == key
                       and (m.date or 0) > (c.revived_at or 0)), None)
        out.append({'champion': c.champion_id, 'img': ddragon.champion_img(c.champion_id),
                    'revives': c.deaths_tolerated or 0,
                    'match_id': killer.match_id if killer else None,
                    'kda': killer.kda if killer else None, 'date': killer.date if killer else 0})
    return sorted(out, key=lambda g: g['date'], reverse=True)


def activity_feed(limit=12):
    """Latest Nuzlocke events across the group: champions that fell, wins and new runs."""
    events = []
    rows = (db.session.query(NuzlockeMatch, NuzlockeRun, User)
            .join(NuzlockeRun, NuzlockeMatch.run_id == NuzlockeRun.id).join(User, NuzlockeRun.user_id == User.id)
            .filter(NuzlockeMatch.is_ignored.is_(False), User.is_retoq.is_(False))
            .order_by(NuzlockeMatch.date.desc()).limit(limit).all())
    for m, run, user in rows:
        events.append({'kind': 'win' if m.win else 'fell', 'at': m.date or 0, 'user': user,
                       'champion': m.champion_name, 'img': ddragon.champion_img(m.champion_name),
                       'kda': m.kda, 'points': m.points_awarded or 0, 'match_id': m.match_id})
    for run, user in (db.session.query(NuzlockeRun, User).join(User, NuzlockeRun.user_id == User.id)
                      .filter(User.is_retoq.is_(False)).order_by(NuzlockeRun.start_date.desc()).limit(limit)):
        if run.start_date:
            events.append({'kind': 'start', 'at': to_ms(run.start_date), 'user': user, 'lane': run.lane})
    return sorted(events, key=lambda e: e['at'], reverse=True)[:limit]


def _summarize(champs, rows):
    """champs: the run's champions; rows: (champion_name, win, kda) of its counted games."""
    wins = Counter(name for name, win, _ in rows if win)
    dead = sum(1 for c in champs if not c.is_alive)
    mvp = None
    if wins:
        name, count = wins.most_common(1)[0]
        mvp = {'name': name, 'wins': count, 'img': ddragon.champion_img(name)}
    # Run KDA over every counted game: (kills + assists) / deaths, deaths floored at 1.
    k = d = a = games = 0
    for _, _, kda in rows:
        try:
            kk, dd, aa = (int(x) for x in (kda or '').split('/'))
        except ValueError:
            continue
        k, d, a, games = k + kk, d + dd, a + aa, games + 1
    return {
        'champions': champs,
        'alive': len(champs) - dead,
        'kda': round((k + a) / max(d, 1), 2) if games else None,
        'kda_line': f"{k / games:.1f} / {d / games:.1f} / {a / games:.1f}" if games else None,
        'total_wins': sum(wins.values()),
        'mvp': mvp,
        'all_alive': bool(champs) and dead == 0,
        'game_over': bool(champs) and dead == len(champs),
    }


def _counted_rows(run_ids):
    return (db.session.query(NuzlockeMatch.run_id, NuzlockeMatch.champion_name, NuzlockeMatch.win, NuzlockeMatch.kda)
            .filter(NuzlockeMatch.run_id.in_(run_ids), NuzlockeMatch.is_ignored.is_(False)).all())


def run_summary(run):
    """Aggregates used by the profile and the ranking table."""
    rows = [(n, w, k) for _, n, w, k in _counted_rows([run.id])]
    return _summarize(run.main_champions(), rows)


def run_summaries(runs):
    """run_summary for many runs in two queries (the ranking page)."""
    ids = [r.id for r in runs]
    if not ids:
        return {}
    champs, rows = {i: [] for i in ids}, {i: [] for i in ids}
    for c in (NuzlockeChampion.query.filter(NuzlockeChampion.run_id.in_(ids), NuzlockeChampion.pool == 'main')
              .order_by(NuzlockeChampion.position_slot)):
        champs[c.run_id].append(c)
    for run_id, n, w, k in _counted_rows(ids):
        rows[run_id].append((n, w, k))
    return {i: _summarize(champs[i], rows[i]) for i in ids}


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def refresh_riot_id(user):
    """Follow Riot name changes: the puuid never changes, the name#tag can."""
    account = riot.account_by_puuid(user.riot_puuid) if user.riot_puuid else None
    if not account:
        return
    name, tag = account.get('gameName'), account.get('tagLine')
    if name and tag and (name, tag) != (user.riot_name, user.riot_tag):
        log.info('Riot ID changed: %s -> %s#%s', user.riot_id, name, tag)
        user.riot_name, user.riot_tag = name, tag
        db.session.commit()


def full_update(user):
    """Matches first (so main lane / Reto-Q counts are fresh), then profile."""
    refresh_riot_id(user)
    sync_solo_matches(user)
    if not user.is_retoq:
        sync_flex_matches(user)
    run = None if user.is_retoq else user.active_run()  # the Nuzlocke is frozen during Reto-Q
    if run:
        sync_nuzlocke_matches(user, run)
    refresh_profile(user)


def safe_full_update(user):
    try:
        full_update(user)
        return True
    except RiotAPIError as exc:
        db.session.rollback()
        log.warning('Update failed for %s: %s', user.riot_id, exc)
    except Exception:
        db.session.rollback()
        log.exception('Unexpected error updating %s', user.riot_id)
    return False


def worker_cycle():
    """One pass of the background radar: live checks, refreshes, Reto-Q judgement."""
    refresh_every = timedelta(seconds=current_app.config['PROFILE_REFRESH_SECONDS'])
    now = utcnow()
    for user in User.query.filter(User.riot_puuid.isnot(None)).all():
        cache = get_cache(user)
        try:
            live = riot.is_in_game(user.riot_puuid)
        except RiotAPIError as exc:
            log.warning('Live check failed for %s: %s', user.riot_id, exc)
            live = cache.is_live
        just_finished = cache.was_live and not live
        cache.is_live = live
        cache.last_live_check = now
        db.session.commit()

        stale = not cache.last_full_update or now - cache.last_full_update > refresh_every
        if just_finished or stale:
            log.info('Refreshing %s (%s)', user.riot_id, 'game ended' if just_finished else 'stale')
            if not safe_full_update(user):
                continue
        cache = get_cache(user)
        cache.was_live = live
        db.session.commit()

    retoq.judge_due_weeks(sync_user=safe_full_update)
