import time

import pytest

from app import create_app, db
from app.config import Config
from app.services import throttle
from app.services.riot_api import ddragon, riot


class TestConfig(Config):
    TESTING = True
    SECRET_KEY = 'test'
    SQLALCHEMY_DATABASE_URI = 'sqlite://'
    SQLALCHEMY_ENGINE_OPTIONS = {}
    RIOT_API_KEY = 'test-key'
    WTF_CSRF_ENABLED = False


class FakeRiot:
    """In-memory stand-in for the Riot API."""

    def __init__(self):
        self.accounts = {}      # (name.lower(), tag.lower()) -> account
        self.matches = {}       # match_id -> match json
        self.by_puuid = {}      # (puuid, queue) -> [match ids], newest first
        self.leagues = {}       # puuid -> entries
        self.live = set()
        self.icons = {}         # puuid -> profileIconId (default 1)

    def account_by_riot_id(self, name, tag):
        return self.accounts.get((name.lower(), tag.lower()))

    def account_by_puuid(self, puuid):
        return next((a for a in self.accounts.values() if a.get('puuid') == puuid), None)

    def summoner_by_puuid(self, puuid):
        return {'profileIconId': self.icons.get(puuid, 1), 'summonerLevel': 100}

    def league_entries(self, puuid):
        return self.leagues.get(puuid, [])

    def top_masteries(self, puuid, count=3):
        return [{'championId': 266}]

    def is_in_game(self, puuid):
        return puuid in self.live

    def match_ids(self, puuid, queue=None, count=20, start_time=None, match_type=None):
        if queue is not None:
            return self.by_puuid.get((puuid, queue), [])[:count]
        # type=ranked: every ranked queue of this player, newest first
        ids = [m for (pu, q), ms in self.by_puuid.items() if pu == puuid and q in self.RANKED for m in ms]
        return sorted(ids, key=lambda m: self.matches[m]['info']['gameCreation'], reverse=True)[:count]

    RANKED = {420, 440, 700, 9999}  # 9999 stands in for Ranked 5s, whose real id is unpublished

    def match(self, match_id):
        return self.matches.get(match_id)

    # helpers -------------------------------------------------------------
    def add_account(self, name, tag):
        acc = {'puuid': f'puuid-{name}', 'gameName': name, 'tagLine': tag}
        self.accounts[(name.lower(), tag.lower())] = acc
        return acc

    def add_match(self, match_id, queue, created_ms, players, duration=1800):
        """players: list of (puuid, champion, win)."""
        parts = []
        for puuid, champ, win in players:
            parts.append({
                'puuid': puuid, 'championName': champ, 'win': win, 'kills': 5, 'deaths': 2, 'assists': 7,
                'totalMinionsKilled': 150, 'neutralMinionsKilled': 10, 'teamPosition': 'JUNGLE',
                'riotIdGameName': puuid, 'riotIdTagline': 'LAS',
            })
        self.matches[match_id] = {'info': {'gameCreation': created_ms, 'gameDuration': duration, 'queueId': queue,
                                           'mapId': 11, 'participants': parts, 'teams': [], 'gameMode': 'CLASSIC'}}
        for puuid, _, _ in players:
            self.by_puuid.setdefault((puuid, queue), []).insert(0, match_id)


@pytest.fixture
def fake_riot(monkeypatch):
    fake = FakeRiot()
    for name in ('account_by_riot_id', 'account_by_puuid', 'summoner_by_puuid', 'league_entries', 'top_masteries',
                 'is_in_game', 'match_ids', 'match'):
        monkeypatch.setattr(riot, name, getattr(fake, name))
    ddragon.champ_by_key = {'266': 'Aatrox'}
    ddragon.champ_ids = {'Aatrox', 'Ahri', 'Garen', 'Lux', 'Jinx', 'Thresh', 'Zed', 'Yasuo', 'Ekko', 'Vi'}
    ddragon._loaded_at = time.time()
    throttle.reset()
    return fake


@pytest.fixture
def app(fake_riot):
    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()
