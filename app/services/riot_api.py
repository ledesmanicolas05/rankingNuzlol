"""Thin, rate-limited client for the Riot API plus a cached Data Dragon catalogue.

Everything here is stateless with respect to the database; persistence lives in
app/services/sync.py.
"""
import json
import logging
import os
import threading
import time
from collections import OrderedDict, deque
from urllib.parse import quote

import requests
from flask import current_app

try:  # Linux: one budget shared by every process (gunicorn workers + the radar)
    import fcntl
except ImportError:  # Windows dev: per-process budget is enough
    fcntl = None

log = logging.getLogger(__name__)

FALLBACK_DDRAGON_VERSION = '15.24.1'
DDRAGON = 'https://ddragon.leagueoflegends.com'
HTTP_TIMEOUT = 10

QUEUE_SOLO = 420
QUEUE_FLEX = 440


class RiotAPIError(Exception):
    """Riot answered with an unexpected status or could not be reached."""


class RateLimiter:
    """Sliding-window limiter, kept under Riot's personal-key limits (20/1s, 100/2min).

    On Linux the hits live in a file under the instance folder, locked with flock, so the
    web workers and the background radar share one budget instead of each spending it."""

    def __init__(self, windows=((18, 1.0), (90, 120.0))):
        self.windows = [(limit, period, deque()) for limit, period in windows]
        self.lock = threading.Lock()

    def _shared_path(self):
        if fcntl is None:
            return None
        try:
            folder = current_app.instance_path
        except RuntimeError:  # outside an app context
            return None
        os.makedirs(folder, exist_ok=True)
        return os.path.join(folder, 'riot-rate.json')

    def _wait_for(self, hits_per_window, now):
        wait = 0.0
        for (limit, period, _), hits in zip(self.windows, hits_per_window):
            if len(hits) >= limit:
                wait = max(wait, period - (now - hits[0]))
        return wait

    def acquire(self):
        path = self._shared_path()
        while True:
            with self.lock:
                if path:
                    wait = self._acquire_shared(path)
                else:
                    now = time.monotonic()
                    for limit, period, hits in self.windows:
                        while hits and now - hits[0] >= period:
                            hits.popleft()
                    wait = self._wait_for([h for _, _, h in self.windows], now)
                    if wait <= 0:
                        for _, _, hits in self.windows:
                            hits.append(now)
                if wait <= 0:
                    return
            time.sleep(min(wait, 5.0))

    def _acquire_shared(self, path):
        longest = max(period for _, period, _ in self.windows)
        with open(path, 'a+') as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                fh.seek(0)
                try:
                    stamps = json.loads(fh.read() or '[]')
                except ValueError:
                    stamps = []
                now = time.time()
                stamps = [t for t in stamps if now - t < longest]
                per_window = [[t for t in stamps if now - t < period] for _, period, _ in self.windows]
                wait = self._wait_for(per_window, now)
                if wait <= 0:
                    stamps.append(now)
                    fh.seek(0)
                    fh.truncate()
                    fh.write(json.dumps(stamps))
                return wait
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)


class RiotClient:
    def __init__(self):
        self.session = requests.Session()
        self.limiter = RateLimiter()
        self._match_cache = OrderedDict()
        self._match_cache_lock = threading.Lock()
        self.match_cache_size = 300

    # --- low level -------------------------------------------------------
    def _get(self, url, params=None, allow_404=True):
        key = current_app.config.get('RIOT_API_KEY')
        if not key:
            raise RiotAPIError('RIOT_API_KEY is not configured')
        for attempt in range(3):
            self.limiter.acquire()
            try:
                r = self.session.get(url, params=params, headers={'X-Riot-Token': key}, timeout=HTTP_TIMEOUT)
            except requests.RequestException as exc:
                raise RiotAPIError(f'network error: {exc}') from exc
            if r.status_code == 200:
                return r.json()
            if r.status_code == 404 and allow_404:
                return None
            if r.status_code == 429 or r.status_code >= 500:
                retry_after = float(r.headers.get('Retry-After', 2 ** attempt))
                log.warning('Riot %s on %s, retrying in %.0fs', r.status_code, url, retry_after)
                time.sleep(min(retry_after, 30))
                continue
            raise RiotAPIError(f'HTTP {r.status_code} for {url}')
        raise RiotAPIError(f'gave up after retries: {url}')

    def _regional(self, path):
        return f"https://{current_app.config['REGION_ACCOUNT']}.api.riotgames.com{path}"

    def _platform(self, path):
        return f"https://{current_app.config['REGION_V4']}.api.riotgames.com{path}"

    # --- endpoints -------------------------------------------------------
    def account_by_riot_id(self, name, tag):
        return self._get(self._regional(
            f'/riot/account/v1/accounts/by-riot-id/{quote(name, safe="")}/{quote(tag, safe="")}'))

    def account_by_puuid(self, puuid):
        return self._get(self._regional(f'/riot/account/v1/accounts/by-puuid/{puuid}'))

    def summoner_by_puuid(self, puuid):
        return self._get(self._platform(f'/lol/summoner/v4/summoners/by-puuid/{puuid}'))

    def league_entries(self, puuid):
        return self._get(self._platform(f'/lol/league/v4/entries/by-puuid/{puuid}')) or []

    def top_masteries(self, puuid, count=3):
        return self._get(self._platform(
            f'/lol/champion-mastery/v4/champion-masteries/by-puuid/{puuid}/top'), params={'count': count}) or []

    def champion_mastery(self, puuid, champion_key):
        """Mastery on one champion (numeric key), or None if they never played it."""
        return self._get(self._platform(
            f'/lol/champion-mastery/v4/champion-masteries/by-puuid/{puuid}/by-champion/{int(champion_key)}'))

    def active_game(self, puuid):
        """The game in progress (loading screen onward), or None."""
        return self._get(self._platform(f'/lol/spectator/v5/active-games/by-summoner/{puuid}'))

    def is_in_game(self, puuid):
        return self._get(self._platform(f'/lol/spectator/v5/active-games/by-summoner/{puuid}')) is not None

    def match_ids(self, puuid, queue=None, count=20, start_time=None, match_type=None):
        """Recent match ids. Filter by `queue` id, or by `match_type` ('ranked', 'normal'...) when the
        queue id is unknown (Ranked 5s has no published id)."""
        params = {'start': 0, 'count': count}
        if queue is not None:
            params['queue'] = queue
        if match_type:
            params['type'] = match_type
        if start_time:
            params['startTime'] = int(start_time)  # epoch seconds
        return self._get(self._regional(f'/lol/match/v5/matches/by-puuid/{puuid}/ids'), params=params) or []

    def match(self, match_id):
        with self._match_cache_lock:
            if match_id in self._match_cache:
                self._match_cache.move_to_end(match_id)
                return self._match_cache[match_id]
        data = self._get(self._regional(f'/lol/match/v5/matches/{match_id}'))
        if data:
            with self._match_cache_lock:
                self._match_cache[match_id] = data
                while len(self._match_cache) > self.match_cache_size:
                    self._match_cache.popitem(last=False)
        return data


class DataDragon:
    """Champion/spell/rune catalogue, reloaded every few hours."""

    TTL = 6 * 3600

    def __init__(self):
        self.version = FALLBACK_DDRAGON_VERSION
        self.champ_by_key = {}   # "266" -> "Aatrox"
        self.champ_ids = set()   # {"Aatrox", ...}
        self.spell_map = {}
        self.rune_map = {}
        self._loaded_at = 0
        self._lock = threading.Lock()

    def ensure_loaded(self):
        if time.time() - self._loaded_at < self.TTL:
            return
        with self._lock:
            if time.time() - self._loaded_at < self.TTL:
                return
            try:
                get = lambda url: requests.get(url, timeout=HTTP_TIMEOUT).json()  # noqa: E731
                version = get(f'{DDRAGON}/api/versions.json')[0]
                champs = get(f'{DDRAGON}/cdn/{version}/data/en_US/champion.json')['data']
                spells = get(f'{DDRAGON}/cdn/{version}/data/en_US/summoner.json')['data']
                runes = get(f'{DDRAGON}/cdn/{version}/data/en_US/runesReforged.json')
                self.champ_by_key = {str(c['key']): c['id'] for c in champs.values()}
                self.champ_ids = {c['id'] for c in champs.values()}
                self.spell_map = {str(s['key']): name for name, s in spells.items()}
                self.rune_map = {str(r['id']): r['icon'] for tree in runes for slot in tree['slots'] for r in slot['runes']}
                self.version = version
                self._loaded_at = time.time()
            except Exception:  # keep serving with the previous catalogue
                log.exception('Could not load Data Dragon; retrying in 5 minutes')
                self._loaded_at = time.time() - self.TTL + 300

    def get_version(self):
        self.ensure_loaded()
        return self.version

    def is_champion(self, champ_id):
        self.ensure_loaded()
        # If Data Dragon is unreachable, do not block the user.
        return champ_id in self.champ_ids if self.champ_ids else bool(champ_id)

    def champion_img(self, champ_id):
        return f'{DDRAGON}/cdn/{self.get_version()}/img/champion/{champ_id}.png'

    def profile_icon(self, icon_id=29):
        return f'{DDRAGON}/cdn/{self.get_version()}/img/profileicon/{icon_id}.png'

    def item_img(self, item_id):
        return f'{DDRAGON}/cdn/{self.get_version()}/img/item/{item_id}.png'

    def spell_img(self, spell_key, fallback):
        return f'{DDRAGON}/cdn/{self.get_version()}/img/spell/{self.spell_map.get(str(spell_key), fallback)}.png'

    def rune_img(self, perk_id):
        icon = self.rune_map.get(str(perk_id))
        return f'{DDRAGON}/cdn/img/{icon}' if icon else ''


riot = RiotClient()
ddragon = DataDragon()
