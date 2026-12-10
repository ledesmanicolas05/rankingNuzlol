# rankingNuzlol

Ranking de League of Legends para un grupo de amigos (LAS): ranking SoloQ/Flex, desafío **Nuzlocke** en Flex y el **Reto-Q** (exactamente 5 rankeds por semana o quedas afuera).

## Desarrollo local

```bash
python -m venv venv
venv/Scripts/pip install -r requirements.txt -r requirements-dev.txt   # Windows
cp .env.example .env        # pon RIOT_API_KEY; sin DATABASE_URL usa SQLite
flask --app run.py db upgrade
flask --app run.py seed-shop
flask --app run.py run       # web
flask --app run.py worker    # radar (otra terminal)
pytest                       # tests
```

## Estructura

- `app/services/riot_api.py`: cliente de Riot con límite de pedidos y catálogo de Data Dragon.
- `app/services/sync.py`: sincroniza perfiles y partidas (SoloQ y Nuzlocke) y guarda todo en la base.
- `app/services/retoq.py`: temporadas del Reto-Q (lobby con confirmación, juicio semanal).
- `app/cli.py`: `flask worker`, `seed-shop`, `add-points`.
- `migrations/`: migraciones de Alembic.

Deploy: ver [DEPLOY.md](DEPLOY.md).
