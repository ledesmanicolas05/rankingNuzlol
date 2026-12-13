"""Reto-Q: a SoloQ challenge where each player must play exactly N ranked games
per week. A season starts only when every enrolled player has confirmed they
are ready; weeks are counted in 7-day blocks from that moment."""
import logging
from datetime import timedelta

from flask import current_app

from app import db
from app.models import RetoQEntry, RetoQSeason, SoloMatch, User, to_ms, utcnow

log = logging.getLogger(__name__)

WEEK = timedelta(days=7)


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------
def open_season():
    """The season currently in lobby or active state, if any."""
    return (RetoQSeason.query.filter(RetoQSeason.status.in_(('lobby', 'active')))
            .order_by(RetoQSeason.id.desc()).first())


def latest_season():
    return RetoQSeason.query.order_by(RetoQSeason.id.desc()).first()


def entry_for(season, user):
    if not season or not user:
        return None
    return season.entries.filter_by(user_id=user.id).first()


def active_entry(user):
    season = open_season()
    if season and season.status == 'active':
        return entry_for(season, user)
    return None


def week_bounds(season, index):
    start = season.started_at + WEEK * index
    return start, start + WEEK


def current_week_index(season, now=None):
    now = now or utcnow()
    return max(0, int((now - season.started_at) / WEEK))


def count_games(user_id, start, end):
    min_secs = current_app.config['RETOQ_MIN_GAME_SECONDS']
    return (SoloMatch.query.filter(SoloMatch.user_id == user_id, SoloMatch.queue_id == 420,
                                   SoloMatch.date >= to_ms(start), SoloMatch.date < to_ms(end),
                                   SoloMatch.duration >= min_secs).count())


def history_floor_ms(user):
    """Solo games newer than this must be kept while the user plays a season."""
    entry = active_entry(user)
    return to_ms(entry.season.started_at) if entry else None


# ---------------------------------------------------------------------------
# Lobby
# ---------------------------------------------------------------------------
def join(user):
    season = open_season()
    if season and season.status == 'active':
        return False, 'Ya hay un Reto-Q en curso. Espera a que termine.'
    if not season:
        season = RetoQSeason(status='lobby', games_per_week=current_app.config['RETOQ_GAMES_PER_WEEK'])
        db.session.add(season)
        db.session.flush()
    if entry_for(season, user):
        return False, 'Ya estás en el lobby.'
    db.session.add(RetoQEntry(season_id=season.id, user_id=user.id))
    # Someone new joined: everybody has to confirm again.
    for e in season.entries:
        e.is_ready = False
    db.session.commit()
    return True, 'Te uniste al lobby del Reto-Q.'


def leave(user):
    season = open_season()
    entry = entry_for(season, user)
    if not entry or season.status != 'lobby':
        return False, 'No puedes salir ahora.'
    db.session.delete(entry)
    db.session.flush()
    if season.entries.count() == 0:
        db.session.delete(season)
    db.session.commit()
    return True, 'Saliste del lobby.'


def set_ready(user, ready):
    season = open_season()
    entry = entry_for(season, user)
    if not entry or season.status != 'lobby':
        return False, 'No estás en un lobby abierto.'
    entry.is_ready = bool(ready)
    db.session.commit()
    if ready and try_start(season):
        return True, '¡Todos listos! El Reto-Q comenzó.'
    return True, 'Marcado como listo.' if ready else 'Ya no estás listo.'


def try_start(season):
    entries = season.entries.all()
    if season.status != 'lobby' or len(entries) < current_app.config['RETOQ_MIN_PLAYERS']:
        return False
    if not all(e.is_ready for e in entries):
        return False
    season.status = 'active'
    season.started_at = utcnow()
    season.weeks_judged = 0
    for e in entries:
        e.user.is_retoq = True
    db.session.commit()

    # Snapshot everyone's current rank; refresh_profile snapshots through
    # take_snapshot_if_missing. If Riot fails, fall back to the stored stats.
    from app.services.sync import refresh_profile  # local import: sync imports this module
    from app.services.riot_api import RiotAPIError
    for e in entries:
        try:
            refresh_profile(e.user)
        except RiotAPIError as exc:
            db.session.rollback()
            log.warning('Snapshot refresh failed for %s: %s', e.user.riot_id, exc)
        take_snapshot_if_missing(e.user, entry=e)
    db.session.commit()
    log.info('Reto-Q season %s started with %d players', season.id, len(entries))
    return True


# ---------------------------------------------------------------------------
# Running season
# ---------------------------------------------------------------------------
def take_snapshot_if_missing(user, entry=None):
    """Remember the SoloQ standing at season start (or when first ranked)."""
    entry = entry or active_entry(user)
    stats = user.solo_stats
    if not entry or entry.initial_ladder_score is not None or not stats or stats.tier == 'UNRANKED':
        return
    entry.initial_ladder_score = stats.ladder_score or 0
    entry.initial_wins = stats.wins or 0
    entry.initial_losses = stats.losses or 0


def _ban(entry, reason):
    if not entry.is_banned:
        entry.is_banned = True
        entry.banned_at = utcnow()
        entry.ban_reason = reason
        log.info('Reto-Q ban: %s (%s)', entry.user.riot_id, reason)


def check_weekly_limit(user):
    """Ban immediately when the current week goes over the quota."""
    entry = active_entry(user)
    if not entry or entry.is_banned:
        return
    season = entry.season
    start, end = week_bounds(season, current_week_index(season))
    played = count_games(user.id, start, end)
    if played > season.games_per_week:
        _ban(entry, f'Jugó de más ({played}/{season.games_per_week}) en la semana {current_week_index(season) + 1}')


def judge_due_weeks(sync_user):
    """Close every finished week: whoever did not play exactly N games is out.
    Players are re-synced first; if Riot cannot be reached the judgement waits."""
    season = open_season()
    if not season or season.status != 'active':
        return
    # Two hours of grace: a game started just before the deadline needs time to reach match-v5.
    due = current_week_index(season, utcnow() - timedelta(hours=2))
    while season.weeks_judged < due:
        alive = [e for e in season.entries if not e.is_banned]
        if not all(sync_user(e.user) for e in alive):
            log.warning('Reto-Q judgement postponed: could not sync every player')
            return
        week = season.weeks_judged
        start, end = week_bounds(season, week)
        for e in alive:
            if e.is_banned:  # may have been banned during the sync above
                continue
            played = count_games(e.user_id, start, end)
            if played != season.games_per_week:
                motive = 'Jugó de menos' if played < season.games_per_week else 'Jugó de más'
                _ban(e, f'{motive} ({played}/{season.games_per_week}) en la semana {week + 1}')
        season.weeks_judged = week + 1
        db.session.commit()
        _finish_if_decided(season)
        if season.status != 'active':
            return


def _finish_if_decided(season):
    alive = [e for e in season.entries if not e.is_banned]
    if len(alive) > 1:
        return
    season.status = 'finished'
    season.finished_at = utcnow()
    season.winner_user_id = alive[0].user_id if alive else None
    for e in season.entries:
        e.user.is_retoq = False
    db.session.commit()
    log.info('Reto-Q season %s finished. Winner: %s', season.id, alive[0].user.riot_id if alive else 'none')


# ---------------------------------------------------------------------------
# View model
# ---------------------------------------------------------------------------
def standings(season):
    rows = []
    week = current_week_index(season) if season.started_at else 0
    for e in season.entries.join(User).order_by(User.riot_name).all():
        stats = e.user.solo_stats
        cache = e.user.profile_cache.data if e.user.profile_cache else {}
        lp_gained = games = 0
        if stats and e.initial_ladder_score is not None:
            lp_gained = (stats.ladder_score or 0) - e.initial_ladder_score
            games = max(0, (stats.wins or 0) + (stats.losses or 0) - (e.initial_wins or 0) - (e.initial_losses or 0))
        weekly = 0
        if season.status == 'active':
            start, end = week_bounds(season, week)
            weekly = count_games(e.user_id, start, end)
        rows.append({
            'entry': e, 'user': e.user, 'icon': cache.get('icon'),
            'tier': stats.tier if stats else 'UNRANKED', 'rank': stats.rank if stats else '',
            'lp': stats.lp if stats else 0, 'lp_gained': lp_gained, 'games': games, 'weekly': weekly,
        })
    rows.sort(key=lambda r: (r['entry'].is_banned, -r['lp_gained'], r['games']))
    return rows
