from flask import Blueprint, render_template, jsonify, current_app, request, render_template_string, url_for, flash, redirect
from flask_login import current_user, login_required 
from werkzeug.security import generate_password_hash
from app import db
from app.models import ShopItem, User, NuzlockeRun, NuzlockeChampion, NuzlockeMatch, SoloMatch
from collections import Counter
from app.config import Config # <--- IMPORTANTE: ESTO FALTABA
from sqlalchemy import text
import random
import json

main_bp = Blueprint('main', __name__)

riot_service = None

def get_service():
    global riot_service
    if riot_service is None:
        from app.services.riot_api import RiotService
        riot_service = RiotService(app=current_app._get_current_object())
    return riot_service

# --- Helpers ---
def get_tier_value(tier):
    tiers = { "IRON": 0, "BRONZE": 1, "SILVER": 2, "GOLD": 3, "PLATINUM": 4, "EMERALD": 5, "DIAMOND": 6, "MASTER": 7, "GRANDMASTER": 8, "CHALLENGER": 9, "UNRANKED": -1 }
    return tiers.get(str(tier).upper(), -1)

def get_rank_value(rank):
    ranks = {"IV": 0, "III": 1, "II": 2, "I": 3, "": 0}
    return ranks.get(str(rank).upper(), 0)

@main_bp.route('/')
def home():
    if current_user.is_authenticated and current_user.is_retoq:
        # 1. Traemos los usuarios
        challengers = User.query.filter_by(is_retoq=True).all()
        
        service = get_service()
        
        # 2. Inyectamos iconos (Tu código de antes, mantenlo igual)
        for player in challengers:
            player.icon = "https://ddragon.leagueoflegends.com/cdn/15.24.1/img/profileicon/29.png"
            key = f"{player.riot_name}-{player.riot_tag}"
            if key in service.memory:
                player.icon = service.memory[key]['data'].get('icon', player.icon)

        # 3. LÓGICA DE ORDENAMIENTO (AQUÍ ESTÁ LA MAGIA)
        def sort_key(u):
            # A. Calcular PL Ganados (Actual - Inicial)
            # Usamos 'or 0' por si algún campo es None en la DB vieja
            lp_gained = (u.ladder_score or 0) - (u.initial_ladder_score or 0)
            
            # B. Calcular Partidas Jugadas en el Reto (Total Actuales - Total Iniciales)
            games_now = (u.solo_wins or 0) + (u.solo_losses or 0)
            games_init = (u.initial_wins or 0) + (u.initial_losses or 0)
            games_played = games_now - games_init
            
            # Devolvemos tupla:
            # -lp_gained (Negativo para que Python ordene de Mayor a Menor)
            # games_played (Positivo para que ordene de Menor a Mayor -> menos es mejor)
            return (-lp_gained, games_played)

        # Ordenamos la lista en su lugar antes de enviarla
        challengers.sort(key=sort_key)
        
        return render_template('retoq_home.html', challengers=challengers)
        
    return render_template('index.html')

@main_bp.route('/api/data')
def get_data():
    service = get_service()
    # Esta función ya trae los datos nuevos (equipo, mvp, etc.) porque la actualizamos en el paso 1
    return jsonify(service.get_ranking_data())

# =========================================================
# PERFIL DE INVOCADOR
# =========================================================
@main_bp.route('/summoner/<name>/<tag>')
def summoner_profile(name, tag):
    service = get_service()
    key = f"{name}-{tag}"
    player_data = None
    puuid = None
    
    # Buscamos al usuario en la DB
    user_db = User.query.filter_by(riot_name=name, riot_tag=tag).first()

    # Intento de recuperar de memoria o inicializar
    if key in service.memory:
        player_data = service.memory[key]['data']
        puuid = service.memory[key]['puuid']
    else:
        if user_db:
            memoria = service._inicializar_o_recuperar(user_db)
            player_data = memoria['data']
            puuid = memoria['puuid']
    
    if not player_data: 
        return "Jugador no encontrado.", 404

    # Si faltan datos, intentamos actualizar
    if not player_data.get('matches'):
        try:
            nuevos_datos = service.update_summoner_profile(puuid)
            service.memory[key]['data'].update(nuevos_datos)
            player_data = service.memory[key]['data']
        except: pass

    is_owner = False
    if current_user.is_authenticated and user_db:
        is_owner = (current_user.id == user_db.id)

    # --- INICIALIZAR VARIABLES (Valores por defecto) ---
    # Esto es vital: Si es Reto-Q, se quedarán así (vacías)
    nuzlocke_data = None
    nuzlocke_matches = [] 
    is_game_over = False
    all_alive = False
    nuzlocke_mvp = None 
    nuzlocke_lane_img = "https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-clash/global/default/assets/images/position-selector/positions/icon-position-fill.png"
    
    solo_data = {
        'matches': [],
        'main_champ_img': "https://ddragon.leagueoflegends.com/cdn/15.24.1/img/profileicon/29.png",
        'main_champ_name': "---",
        'main_role_img': Config.LANE_ICONS['FILL'],
        'main_role_name': "FILL"
    }

    if user_db: 
        # Cosméticos
        player_data['profile_bg'] = user_db.profile_bg
        player_data['profile_border'] = user_db.profile_border

        # ==========================================
        # 1. LÓGICA SOLO/DUO (RANKEDS)
        # ==========================================
        # Se ejecuta para TODOS (Reto-Q y Normales)
        try:
            service.sync_solo_matches(user_db)
            db_solo_matches = user_db.solo_matches.order_by(SoloMatch.date.desc()).limit(10).all()
            lanes_played = []
            
            for m in db_solo_matches:
                extra = json.loads(m.match_data_json)
                solo_data['matches'].append({
                    'matchId': m.match_id,
                    'champion_name': m.champion_name,
                    'win': m.win,
                    'kda': m.kda,
                    'cs': extra.get('cs', 0),
                    'duration': extra.get('duration', '0m'),
                    'champion_img': extra.get('img', ''),
                    'result_text': "VICTORIA" if m.win else "DERROTA",
                    'mode': "Ranked Solo",
                    'inventory': []
                })
                lanes_played.append(m.lane)

            # Calcular Main Role
            if lanes_played:
                most_common_lane = Counter(lanes_played).most_common(1)[0][0]
                if most_common_lane == 'UTILITY': most_common_lane = 'SUPPORT'
                solo_data['main_role_name'] = most_common_lane
                solo_data['main_role_img'] = Config.LANE_ICONS.get(most_common_lane, Config.LANE_ICONS['FILL'])

            # Calcular Main Champ
            if player_data and player_data.get('top_champs'):
                top1 = player_data['top_champs'][0]
                solo_data['main_champ_name'] = top1['name']
                solo_data['main_champ_img'] = top1['img']
        except Exception as e:
            print(f"Error procesando SoloQ: {e}")

        # ==========================================
        # 2. LÓGICA NUZLOCKE (FILTRO RETO-Q)
        # ==========================================
        # AQUÍ ESTÁ EL CAMBIO CLAVE: Solo entra si NO es Reto-Q
        if not user_db.is_retoq:
            
            active_run = NuzlockeRun.query.filter_by(user_id=user_db.id, is_active=True).first()
            
            if active_run:
                champs = active_run.champions.order_by(NuzlockeChampion.position_slot).all()
                
                nuzlocke_data = {
                    'lane': active_run.lane,
                    'champions': champs,
                    'reward_division': active_run.reward_division,
                    'reward_tier': active_run.reward_tier
                }
                
                # --- Actualización de Rango Nuzlocke ---
                api_tier = player_data.get('flex_tier', 'UNRANKED')
                api_rank = player_data.get('flex_rank', '')
                api_lp = player_data.get('flex_lp', 0)

                curr_t_val = get_tier_value(api_tier)
                curr_r_val = get_rank_value(api_rank)
                saved_t_val = get_tier_value(active_run.current_tier)
                saved_r_val = get_rank_value(active_run.current_rank)

                if curr_t_val > saved_t_val:
                    active_run.reward_tier = True
                    active_run.current_tier = api_tier
                    active_run.current_rank = api_rank
                    active_run.current_lp = api_lp
                    db.session.commit()
                elif curr_t_val == saved_t_val and curr_r_val > saved_r_val:
                    active_run.reward_division = True
                    active_run.current_rank = api_rank
                    active_run.current_lp = api_lp
                    db.session.commit()
                elif curr_t_val == saved_t_val and curr_r_val == saved_r_val and api_lp != active_run.current_lp:
                    active_run.current_lp = api_lp
                    db.session.commit()

                # --- Historial y Estado de Campeones ---
                service.sync_nuzlocke_matches(active_run, puuid)
                all_db_matches = active_run.matches.filter_by(is_ignored=False).all()
                
                dead_names = set()
                win_counts = {}

                for i, m in enumerate(all_db_matches):
                    if i < 10:
                        extra = json.loads(m.match_data_json)
                        nuzlocke_matches.append({
                            'matchId': m.match_id,
                            'champion_name': m.champion_name,
                            'win': m.win,
                            'kda': m.kda,
                            'cs': extra.get('cs', 0),
                            'duration': extra.get('duration', '0m'),
                            'champion_img': extra.get('img', ''),
                            'result_text': "VICTORIA" if m.win else "DERROTA",
                            'date': m.date
                        })
                    
                    if not m.win: 
                        dead_names.add(m.champion_name.lower())
                    else:
                        c_name = m.champion_name
                        win_counts[c_name] = win_counts.get(c_name, 0) + 1

                # MVP y Lane Icon
                nuzlocke_lane_img = Config.LANE_ICONS.get(active_run.lane, Config.LANE_ICONS['FILL'])
                if win_counts:
                    best_champ = max(win_counts, key=win_counts.get)
                    count = win_counts[best_champ]
                    mvp_img = f"https://ddragon.leagueoflegends.com/cdn/{get_service().version}/img/champion/{best_champ}.png"
                    nuzlocke_mvp = { 'name': best_champ, 'wins': count, 'img': mvp_img }

                # Verificar Muertes
                dead_count = 0
                for champ in nuzlocke_data['champions']:
                    c_name = champ.champion_id.lower()
                    is_dead = False
                    if c_name in dead_names: is_dead = True
                    elif c_name == 'wukong' and 'monkeyking' in dead_names: is_dead = True
                    elif c_name == 'monkeyking' and 'wukong' in dead_names: is_dead = True
                    
                    if is_dead and champ.deaths_tolerated == 0:
                        champ.is_alive = False
                        dead_count += 1
                    else:
                        if not champ.is_alive: dead_count += 1
                
                if dead_count > 0: db.session.commit()
                if dead_count == 0 and len(champs) > 0: all_alive = True
                if len(champs) > 0 and dead_count == len(champs): is_game_over = True

    return render_template('summoner_profile.html', 
                           player=player_data, 
                           matches=player_data.get('matches', []),
                           nuzlocke=nuzlocke_data,
                           nuzlocke_matches=nuzlocke_matches,
                           is_game_over=is_game_over,
                           all_alive=all_alive,
                           nuzlocke_mvp=nuzlocke_mvp,
                           nuzlocke_lane_img=nuzlocke_lane_img,
                           solo_data=solo_data,
                           is_retoq=(user_db.is_retoq if user_db else False),
                           is_owner=is_owner)

# =========================================================
# RUTAS DE ACCIÓN
# =========================================================

@main_bp.route('/nuzlocke/history/<int:page>')
@login_required
def load_more_history(page):
    per_page = 5
    offset = (page - 1) * per_page + 10
    
    active_run = NuzlockeRun.query.filter_by(user_id=current_user.id, is_active=True).first()
    if not active_run: return jsonify({'html': '', 'has_more': False})

    matches = active_run.matches.offset(offset).limit(per_page).all()
    if not matches: return jsonify({'html': '', 'has_more': False})

    rendered_html = ""
    for m in matches:
        extra = json.loads(m.match_data_json)
        match_dict = {
            'matchId': m.match_id,
            'champion_name': m.champion_name,
            'win': m.win,
            'kda': m.kda,
            'cs': extra.get('cs', 0),
            'duration': extra.get('duration', '0m'),
            'champion_img': extra.get('img', ''),
            'result_text': "VICTORIA" if m.win else "DERROTA"
        }
        rendered_html += render_template('partials/match_card.html', match=match_dict)
    
    return jsonify({'html': rendered_html, 'has_more': len(matches) == per_page})

@main_bp.route('/nuzlocke/roulette-data', methods=['GET'])
@login_required
def get_roulette_data():
    active_run = NuzlockeRun.query.filter_by(user_id=current_user.id, is_active=True).first()
    if not active_run or not active_run.reward_division:
        return jsonify({'success': False, 'message': 'No tienes tirada.'}), 400
    
    current_champs = [c.champion_id for c in active_run.champions]
    service = get_service()
    roulette_items = service.get_random_champs_for_roulette(active_run.lane, current_champs)
    winner_index = 40 
    winner_champ = roulette_items[winner_index] 
    return jsonify({'success': True, 'items': roulette_items, 'winner_index': winner_index, 'winner_data': winner_champ})

@main_bp.route('/nuzlocke/confirm-roulette', methods=['POST'])
@login_required
def confirm_roulette():
    try:
        data = request.get_json()
        champ_id = data.get('champion_id')
        active_run = NuzlockeRun.query.filter_by(user_id=current_user.id, is_active=True).first()
        if not active_run or not active_run.reward_division: return jsonify({'success': False}), 400
        count = NuzlockeChampion.query.filter_by(run_id=active_run.id).count()
        new_champ = NuzlockeChampion(run_id=active_run.id, champion_id=champ_id, champion_name=champ_id, position_slot=count + 1, is_alive=True, deaths_tolerated=0)
        active_run.reward_division = False
        db.session.add(new_champ); db.session.commit()
        return jsonify({'success': True})
    except Exception as e: return jsonify({'success': False, 'message': str(e)}), 500

@main_bp.route('/nuzlocke/lose-roulette', methods=['POST'])
@login_required
def lose_roulette():
    active_run = NuzlockeRun.query.filter_by(user_id=current_user.id, is_active=True).first()
    if active_run: active_run.reward_division = False; db.session.commit()
    return jsonify({'success': True})

@main_bp.route('/nuzlocke/recruit-manual', methods=['POST'])
@login_required
def recruit_manual():
    try:
        data = request.get_json()
        champ_id = data.get('champion_id')
        active_run = NuzlockeRun.query.filter_by(user_id=current_user.id, is_active=True).first()
        if not active_run or not active_run.reward_tier: return jsonify({'success': False}), 400
        exists = NuzlockeChampion.query.filter_by(run_id=active_run.id, champion_id=champ_id).first()
        if exists: return jsonify({'success': False, 'message': 'Repetido'}), 400
        count = NuzlockeChampion.query.filter_by(run_id=active_run.id).count()
        new_champ = NuzlockeChampion(run_id=active_run.id, champion_id=champ_id, champion_name=champ_id, position_slot=count + 1, is_alive=True, deaths_tolerated=0)
        active_run.reward_tier = False
        db.session.add(new_champ); db.session.commit()
        return jsonify({'success': True})
    except Exception as e: return jsonify({'success': False, 'message': str(e)}), 500

@main_bp.route('/nuzlocke/revive', methods=['POST'])
@login_required
def revive_champion():
    try:
        data = request.get_json()
        champ_name = data.get('champion_id')
        active_run = NuzlockeRun.query.filter_by(user_id=current_user.id, is_active=True).first()
        if not active_run or not active_run.reward_tier: return jsonify({'success': False}), 400
        target_champ = NuzlockeChampion.query.filter_by(run_id=active_run.id, champion_id=champ_name).first()
        if target_champ:
            active_run.reward_tier = False
            target_champ.deaths_tolerated += 1
            target_champ.is_alive = True
            db.session.commit()
            return jsonify({'success': True})
        return jsonify({'success': False}), 404
    except: return jsonify({'success': False}), 500

@main_bp.route('/nuzlocke/start', methods=['POST'])
@login_required
def start_nuzlocke():
    try:
        data = request.get_json()
        lane = data.get('lane')
        service = get_service()
        user_mem = service._inicializar_o_recuperar(current_user)
        champion_ids = data.get('champions')
        if not lane or not champion_ids or len(champion_ids) != 6: return jsonify({'success': False}), 400
        service = get_service()
        user_mem = service._inicializar_o_recuperar(current_user)
        new_run = NuzlockeRun(
                    user_id=current_user.id, 
                    lane=lane, 
                    current_tier=user_mem['data'].get('flex_tier', 'UNRANKED'), 
                    current_rank=user_mem['data'].get('flex_rank', ''), 
                    current_lp=user_mem['data'].get('flex_lp', 0), 
                    reward_division=False, 
                    reward_tier=False
                )
        db.session.add(new_run)
        db.session.commit()
        for i, cid in enumerate(champion_ids):
            db.session.add(NuzlockeChampion(run_id=new_run.id, champion_id=cid, champion_name=cid, position_slot=i+1, is_alive=True, deaths_tolerated=0))
        db.session.commit()
        return jsonify({'success': True})
    except: return jsonify({'success': False}), 500

@main_bp.route('/nuzlocke/reset', methods=['POST'])
@login_required
def reset_nuzlocke():
    try:
        active_run = NuzlockeRun.query.filter_by(user_id=current_user.id, is_active=True).first()
        if active_run: active_run.is_active = False; db.session.commit()
        return jsonify({'success': True})
    except: return jsonify({'success': False}), 500

@main_bp.route('/match/<match_id>')
def match_detail(match_id):
    service = get_service()
    match_data = service.get_match_detail(match_id)
    return render_template('match_detail.html', match=match_data) if match_data else ("Error", 404)

@main_bp.context_processor
def inject_user_data():
    if current_user.is_authenticated:
        try: return dict(my_icon=get_service()._inicializar_o_recuperar(current_user)['data'].get('icon'))
        except: pass
    return dict(my_icon=None)

# =========================================================
# RUTAS DE DEBUG
# =========================================================

@main_bp.route('/cheat/division')
@login_required
def cheat_division():
    active_run = NuzlockeRun.query.filter_by(user_id=current_user.id, is_active=True).first()
    if active_run: active_run.reward_division = True; db.session.commit(); return "<h1>OK Division</h1>"
    return "No Nuzlocke"

@main_bp.route('/cheat/tier')
@login_required
def cheat_tier():
    active_run = NuzlockeRun.query.filter_by(user_id=current_user.id, is_active=True).first()
    if active_run: active_run.reward_tier = True; db.session.commit(); return "<h1>OK Tier</h1>"
    return "No Nuzlocke"

@main_bp.route('/cheat/lose')
@login_required
def cheat_lose():
    active_run = NuzlockeRun.query.filter_by(user_id=current_user.id, is_active=True).first()
    if active_run:
        for c in active_run.champions: c.is_alive=False; c.deaths_tolerated=0
        db.session.commit()
        return "<h1>Lost</h1>"
    return "No Nuzlocke"

@main_bp.route('/cheat/fill-history')
@login_required
def cheat_fill_history():
    import time, random, json
    active_run = NuzlockeRun.query.filter_by(user_id=current_user.id, is_active=True).first()
    if not active_run: return "<h1>Error: Crea Nuzlocke primero</h1>"
    mis_champs = [c.champion_id for c in active_run.champions]
    if not mis_champs: mis_champs = ['Garen', 'Lux']
    for i in range(20):
        champ = random.choice(mis_champs)
        match = NuzlockeMatch(
            run_id=active_run.id,
            match_id=f"SIM_{random.randint(100,999)}_{i}",
            champion_name=champ,
            win=random.choice([True, False]),
            kda="5/5/5",
            date=int((time.time() - i*3600)*1000),
            match_data_json=json.dumps({'cs': 150, 'duration': '20m', 'img': f"https://ddragon.leagueoflegends.com/cdn/15.24.1/img/champion/{champ}.png"})
        )
        db.session.add(match)
    db.session.commit()
    return "<h1>Historial Simulado. <a href='/'>Volver</a></h1>"
# =========================================================
# RUTA DE BÚSQUEDA (AUTOCOMPLETE)
# =========================================================
@main_bp.route('/search')
def search_users():
    query = request.args.get('q', '').strip()
    
    # Solo buscamos si escribió al menos 3 letras
    if not query or len(query) < 3:
        return jsonify([])
    
    # Buscamos en DB (ilike es insensible a mayúsculas/minúsculas)
    # Buscamos nombres que EMPIECEN por lo que escribió el usuario
    users = User.query.filter(User.riot_name.ilike(f"{query}%")).limit(5).all()
    
    results = []
    service = get_service()
    
    for u in users:
        # Intentamos sacar el icono de la memoria caché, si no, default
        icon = "https://ddragon.leagueoflegends.com/cdn/15.24.1/img/profileicon/29.png"
        key = f"{u.riot_name}-{u.riot_tag}"
        
        if key in service.memory:
            icon = service.memory[key]['data'].get('icon', icon)
            
        results.append({
            'name': u.riot_name,
            'tag': u.riot_tag,
            'icon': icon,
            # Generamos la URL del perfil automáticamente
            'url': url_for('main.summoner_profile', name=u.riot_name, tag=u.riot_tag)
        })
    
    return jsonify(results)  # Asegúrate de tener esta importación arriba

@main_bp.route('/settings/change-password', methods=['POST'])
@login_required
def change_password():
    from werkzeug.security import generate_password_hash
    new_password = request.form.get('new_password')
    confirm_password = request.form.get('confirm_password')

    if not new_password or new_password != confirm_password:
        # Aquí podrías usar flash() para avisar del error
        return redirect(url_for('main.settings'))

    current_user.password_hash = generate_password_hash(new_password)
    db.session.commit()
    return redirect(url_for('main.settings'))

@main_bp.route('/settings/delete-nuzlocke', methods=['POST'])
@login_required
def delete_nuzlocke_action():
    active_run = NuzlockeRun.query.filter_by(user_id=current_user.id, is_active=True).first()
    if active_run:
        active_run.is_active = False
        db.session.commit()
    return redirect(url_for('main.settings'))

@main_bp.route('/nuzlocke/toggle-pause', methods=['POST'])
@login_required
def toggle_pause():
    active_run = NuzlockeRun.query.filter_by(user_id=current_user.id, is_active=True).first()
    if active_run:
        active_run.is_paused = not active_run.is_paused
        db.session.commit()
        flash("Estado de pausa actualizado.")
    return redirect(url_for('main.settings'))

@main_bp.route('/settings')
@login_required
def settings():
    # Buscamos el nuzlocke activo para pasarle el objeto completo al HTML
    active_run = NuzlockeRun.query.filter_by(user_id=current_user.id, is_active=True).first()
    return render_template('settings.html', active_run=active_run, player=current_user)

@main_bp.route('/api/user/update-cosmetics', methods=['POST'])
@login_required # Asegúrate de que el usuario esté logueado
def update_cosmetics():
    data = request.get_json()
    user = User.query.get(current_user.id)
    
    if user:
        user.profile_bg = data.get('bg', 'default.png')
        user.profile_border = data.get('border', 'none')
        db.session.commit()
        return jsonify({'success': True})
    
    return jsonify({'success': False}), 404

# main.py

# main.py

@main_bp.route('/shop')
@login_required
def shop():
    items = ShopItem.query.all()
    # Obtenemos IDs de ítems que el usuario ya compró para deshabilitar botones
    owned_ids = [item.id for item in current_user.owned_items]
    return render_template('shop.html', items=items, owned_ids=owned_ids)

@main_bp.route('/shop/buy/<int:item_id>', methods=['POST'])
@login_required # Importante: solo usuarios logueados pueden comprar
def buy_item(item_id):
    # 1. Buscamos el ítem o devolvemos 404 si no existe
    item = ShopItem.query.get_or_404(item_id)
    
    # 2. Verificamos si ya es dueño (SQLAlchemy revisa la tabla user_items automáticamente)
    if item in current_user.owned_items:
        return jsonify({'success': False, 'message': 'Ya posees este artículo.'})
    
    # 3. Verificamos si tiene puntos suficientes
    if current_user.points < item.price:
        return jsonify({'success': False, 'message': f'Te faltan {item.price - current_user.points} puntos.'})
    
    # 4. Procesamos la transacción
    try:
        # Restamos los puntos
        current_user.points -= item.price
        
        # Agregamos a la colección (Esto llena la tabla user_items que viste en Railway)
        current_user.owned_items.append(item)
        
        # Guardamos todo en un solo commit para seguridad
        db.session.commit()
        
        return jsonify({
            'success': True, 
            'message': f'¡Excelente! Has adquirido: {item.name}',
            'new_points': current_user.points
        })
    except Exception as e:
        db.session.rollback() # Si algo falla, cancelamos los cambios
        print(f"Error en compra: {e}")
        return jsonify({'success': False, 'message': 'Error interno en la tienda.'})