import logging
import time

import click

from app import db

log = logging.getLogger('worker')

DEFAULT_SHOP_ITEMS = [
    # name, type, file in static/img/{bgs|borders}, price
    ("Kai'Sa", 'background', 'kaisa.jpg', 800),
    ('Viego', 'background', 'viego.jpg', 800),
    ('Marco Oro', 'border', 'gold.png', 500),
    ('Marco Diamante', 'border', 'diamond.png', 1200),
    # Animated, drawn in code ("fx:<key>", see templates/partials/cosmetics.html and style.css section 22)
    ('Polvo estelar', 'background', 'fx:stardust', 600),
    ('Brasas de Noxus', 'background', 'fx:embers', 900),
    ('Aurora de Freljord', 'background', 'fx:aurora', 1000),
    ('Núcleo Hextech', 'background', 'fx:hextech', 1200),
    ('Abismo', 'background', 'fx:abyss', 1400),
    ('Tormenta', 'background', 'fx:storm', 1600),
    ('Órbita', 'border', 'fx:orbit', 700),
    ('Escarcha', 'border', 'fx:frost', 900),
    ('Llamarada', 'border', 'fx:blaze', 1000),
    ('Voltaje', 'border', 'fx:volt', 1100),
    ('Anillo Hextech', 'border', 'fx:hexring', 1300),
    ('Corona Real', 'border', 'fx:royal', 1800),
]


def register_cli(app):
    @app.cli.command('worker')
    def worker():
        """Run the background radar forever (live checks, refreshes, Reto-Q)."""
        from app.services.sync import worker_cycle
        interval = app.config['WORKER_INTERVAL_SECONDS']
        log.info('Worker started (every %ss)', interval)
        while True:
            started = time.monotonic()
            try:
                worker_cycle()
            except Exception:
                log.exception('Worker cycle failed')
                db.session.rollback()
            finally:
                db.session.remove()
            time.sleep(max(5, interval - (time.monotonic() - started)))

    @app.cli.command('sync-once')
    def sync_once():
        """Run a single worker cycle (handy for testing)."""
        from app.services.sync import worker_cycle
        worker_cycle()
        click.echo('Done.')

    @app.cli.command('seed-shop')
    def seed_shop():
        """Create the default shop items (idempotent)."""
        from app.models import ShopItem
        created = 0
        for name, kind, image, price in DEFAULT_SHOP_ITEMS:
            if not ShopItem.query.filter_by(image_url=image).first():
                db.session.add(ShopItem(name=name, type=kind, image_url=image, price=price))
                created += 1
        db.session.commit()
        click.echo(f'{created} item(s) created.')

    @app.cli.command('add-points')
    @click.argument('riot_name')
    @click.argument('riot_tag')
    @click.argument('amount', type=int)
    def add_points(riot_name, riot_tag, amount):
        """Give (or take) shop points: flask add-points "Name" TAG 500"""
        from app.models import User
        user = User.query.filter(db.func.lower(User.riot_name) == riot_name.lower(),
                                 db.func.lower(User.riot_tag) == riot_tag.lower()).first()
        if not user:
            raise click.ClickException('User not found')
        user.points = max(0, (user.points or 0) + amount)
        db.session.commit()
        click.echo(f'{user.riot_id} now has {user.points} points.')
