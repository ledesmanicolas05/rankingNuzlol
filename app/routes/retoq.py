from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.models import utcnow
from app.services import retoq

retoq_bp = Blueprint('retoq', __name__, url_prefix='/retoq')


@retoq_bp.route('/')
def index():
    season = retoq.open_season() or retoq.latest_season()
    rows = retoq.standings(season) if season else []
    my_entry = retoq.entry_for(season, current_user) if current_user.is_authenticated else None
    week = days_left = None
    if season and season.status == 'active':
        week = retoq.current_week_index(season)
        _, week_end = retoq.week_bounds(season, week)
        days_left = max(0, (week_end - utcnow()).total_seconds() / 86400)
    return render_template('retoq_home.html', season=season, rows=rows, my_entry=my_entry,
                           week=week, days_left=days_left,
                           ready_count=sum(1 for r in rows if r['entry'].is_ready),
                           alive_count=sum(1 for r in rows if not r['entry'].is_banned))


def _do(action):
    ok, message = action()
    flash(message, 'success' if ok else 'error')
    return redirect(url_for('retoq.index'))


@retoq_bp.route('/join', methods=['POST'])
@login_required
def join():
    return _do(lambda: retoq.join(current_user))


@retoq_bp.route('/leave', methods=['POST'])
@login_required
def leave():
    return _do(lambda: retoq.leave(current_user))


@retoq_bp.route('/ready', methods=['POST'])
@login_required
def ready():
    return _do(lambda: retoq.set_ready(current_user, request.form.get('ready') == '1'))
