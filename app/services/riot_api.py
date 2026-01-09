import requests
import threading
import time
import json
from datetime import datetime, timedelta
from collections import Counter
from flask import current_app
from app.config import Config
from app import db
from app.models import User, NuzlockeMatch # Importamos el nuevo modelo
from app.models import User, NuzlockeMatch, SoloMatch, NuzlockeRun, NuzlockeChampion

class RiotService:
    def __init__(self, app=None):
        self.headers = {"X-Riot-Token": Config.RIOT_API_KEY}
        
        self.memory = {} 
        self.match_cache = {} 
        self.lock = threading.Lock()
        self.is_updating = False
        self.last_radar_run = 0
        self.app = app
        
        self.version = "15.24.1"
        self.champ_map = {}
        self.spell_map = {}
        self.rune_map = {}
        self._cargar_ddragon()

        # =================================================================
        # POOLS DE CAMPEONES POR LÍNEA
        # =================================================================
        self.lane_pools = {
            'JUNGLE': [
                'Aatrox', 'Amumu', 'Belveth', 'Briar', 'Diana', 'DrMundo', 'Ekko', 'Elise', 
                'Evelynn', 'Fiddlesticks', 'Graves', 'Hecarim', 'Ivern', 'JarvanIV', 'Jax', 
                'Karthus', 'Kayn', 'Khazix', 'Kindred', 'LeeSin', 'Lillia', 'MasterYi', 
                'Malphite', 'Naafiri', 'Nidalee', 'Nocturne', 'Nunu', 'Pantheon', 'Poppy', 
                'Qiyana', 'Rammus', 'RekSai', 'Rengar', 'Sejuani', 'Shaco', 'Shyvana', 
                'Skarner', 'Sylas', 'Talon', 'Trundle', 'Udyr', 'Vi', 'Viego', 'Volibear', 
                'Warwick', 'MonkeyKing', 'XinZhao', 'Zac', 'Zed', 'Nautilus', 'Zaahen'
            ],
            'TOP': [
                'Ambessa', 'Darius', 'Olaf', 'Singed', 'Warwick', 'Shen', 'Kayle', 
                'Garen', 'Akali', 'Mordekaiser', 'Ornn', 'Teemo', 'Tryndamere', 
                'Yorick', 'DrMundo', 'Sett', 'Camille', 'Pantheon', 'Zac', 'Chogath', 
                'Malphite', 'Sion', 'Nasus', 'Volibear', 'Illaoi', 'Urgot', 'TahmKench', 
                'Renekton', 'Kled', 'Jax', 'Poppy', 'Aatrox', 'Gragas', 'Rumble', 
                'Kennen', 'Riven', 'Fiora', 'Gnar', 'Jayce', 'Quinn', 'Vayne', 
                'Vladimir', 'Gangplank', 'Yasuo', 'Yone', 'Irelia', 'KSante',
                'Gwen', 'Heimerdinger', 'Trundle', 'Maokai', 'Aurora'
            ],
            'MIDDLE': [
                'Malphite', 'Swain', 'Naafiri', 'Velkoz', 'Talon', 
                'Quinn', 'Sion', 'Vex', 'Kayle', 'Kassadin', 
                'Anivia', 'Diana', 'Ahri', 'Pantheon', 'Galio', 
                'Gragas', 'TwistedFate', 'Kennen', 'Rumble', 'Heimerdinger', 
                'Zoe', 'Tryndamere', 'Cassiopeia', 'Akshan', 'Fizz', 
                'AurelionSol', 'Annie', 'Veigar', 'Lissandra', 'Malzahar', 
                'Vladimir', 'Brand', 'Ziggs', 'Irelia', 'Ekko', 
                'Qiyana', 'Draven', 'Renekton', 'Tristana', 'Taliyah', 
                'Chogath', 'Lux', 'Yasuo', 'Jayce', 'KogMaw', 
                'Leblanc', 'Hwei', 'Corki', 'Yone', 'Zed', 
                'Smolder', 'Azir', 'Ryze', 'Orianna', 'Syndra', 
                'Katarina', 'Akali', 'Lucian'
            ],
            'BOTTOM': [
                'Swain', 'Lux', 'Yasuo', 'KogMaw', 'Nilah', 
                'MissFortune', 'Vayne', 'Tristana', 'Ziggs', 'Jinx', 
                'Ashe', 'Twitch', 'Draven', 'Aphelios', 'Smolder', 
                'Samira', 'Xayah', 'Lucian', 'Sivir', 'Jhin', 
                'Kaisa', 'Zeri', 'Caitlyn', 'Ezreal', 
                'Mel', 'Corki', 'Kalista', 'Yunara', 'Varus'
            ],
            'SUPPORT': [
                'Elise', 'Taric', 'Janna', 'Amumu', 'Maokai', 
                'Zilean', 'Nami', 'Sona', 'Milio', 'Poppy', 
                'Soraka', 'Leona', 'Braum', 'Karma', 'Bard', 
                'Zyra', 'Velkoz', 'Fiddlesticks', 'Thresh', 'Shaco', 
                'Seraphine', 'Blitzcrank', 'Brand', 'Teemo', 'Lulu', 
                'Pyke', 'Morgana', 'Rakan', 'Senna', 'Sylas', 
                'Swain', 'Rell', 'Pantheon', 'Nautilus', 'Leblanc', 
                'Renata', 'Alistar', 'TahmKench', 'Neeko', 'Xerath', 
                'Zoe', 'Lux', 'Yuumi', 'Mel', 'Ashe'
            ],
        }

    def _cargar_ddragon(self):
        try:
            self.version = requests.get("https://ddragon.leagueoflegends.com/api/versions.json").json()[0]
            data = requests.get(f"https://ddragon.leagueoflegends.com/cdn/{self.version}/data/en_US/champion.json").json()['data']
            for name, d in data.items():
                self.champ_map[str(d['key'])] = d['id']
            
            s_data = requests.get(f"https://ddragon.leagueoflegends.com/cdn/{self.version}/data/en_US/summoner.json").json()['data']
            for s_name, s_info in s_data.items():
                self.spell_map[str(s_info['key'])] = s_name

            r_data = requests.get(f"https://ddragon.leagueoflegends.com/cdn/{self.version}/data/en_US/runesReforged.json").json()
            for tree in r_data:
                for slot in tree['slots']:
                    for rune in slot['runes']:
                        self.rune_map[str(rune['id'])] = rune['icon']
        except Exception as e:
            print(f"Error cargando DDragon: {e}")

    # --- GESTOR DE PARTIDAS ---
    def _get_match_raw(self, match_id):
        if match_id in self.match_cache: return self.match_cache[match_id]
        try:
            url = f"https://{Config.REGION_ACCOUNT}.api.riotgames.com/lol/match/v5/matches/{match_id}"
            r = requests.get(url, headers=self.headers)
            if r.status_code == 200:
                data = r.json()
                self.match_cache[match_id] = data 
                return data
        except Exception as e: print(f"Error bajando partida {match_id}: {e}")
        return None

    def update_summoner_profile(self, puuid):
        # Definimos el icono por defecto por si falla la llamada
        default_icon = f"https://ddragon.leagueoflegends.com/cdn/{self.version}/img/profileicon/29.png"

        # 1. Inicializamos el objeto con todos los campos necesarios
        player_data = {
            "tier": "UNRANKED", "rank": "", "lp": 0,             # Datos para SoloQ
            "flex_tier": "UNRANKED", "flex_rank": "", "flex_lp": 0, # Datos para Nuzlol (Flex)
            "wins": 0, "losses": 0, "winrate": 0,
            "top_champs": [], "matches": [],
            "icon": default_icon, "level": 1,
            "main_lane": Config.LANE_ICONS['FILL']
        }

        # --- BLOQUE 1: HISTORIAL DE PARTIDAS ---
        matches_data = []
        positions = []
        try:
            # Buscamos la última partida para determinar la posición (Queue 420 = SoloQ)
            ids_url = f"https://{Config.REGION_ACCOUNT}.api.riotgames.com/lol/match/v5/matches/by-puuid/{puuid}/ids?start=0&count=1&queue=420"
            match_ids = requests.get(ids_url, headers=self.headers).json()

            for m_id in match_ids:
                data = self._get_match_raw(m_id)
                if data:
                    info = data['info']
                    p = next((x for x in info['participants'] if x['puuid'] == puuid), None)
                    if p:
                        # Guardamos la posición para calcular la 'main_lane'
                        if p.get('teamPosition') and p.get('teamPosition') != 'Invalid':
                            positions.append(p['teamPosition'])

                        matches_data.append({
                            'matchId': m_id,
                            'champion_name': p['championName'],
                            'champion_img': f"https://ddragon.leagueoflegends.com/cdn/{self.version}/img/champion/{p['championName']}.png",
                            'win': p['win'],
                            'result_text': "VICTORIA" if p['win'] else "DERROTA",
                            'kda': f"{p['kills']}/{p['deaths']}/{p['assists']}",
                            'cs': p['totalMinionsKilled'] + p['neutralMinionsKilled'],
                            'duration': f"{info['gameDuration'] // 60}m {info['gameDuration'] % 60}s",
                            'mode': "Ranked Solo",
                            'inventory': [p.get(f'item{i}', 0) for i in range(7)]
                        })
            player_data['matches'] = matches_data
        except: pass

        # Calculamos el icono de línea basado en las posiciones encontradas
        if positions:
            most = Counter(positions).most_common(1)[0][0]
            player_data['main_lane'] = Config.LANE_ICONS.get(most, Config.LANE_ICONS['FILL'])

        # --- BLOQUE 2: DATOS DE LIGA (SOLOQ Y FLEX) ---
        try:
            # Una sola petición para ambas colas
            r = requests.get(f"https://{Config.REGION_V4}.api.riotgames.com/lol/league/v4/entries/by-puuid/{puuid}", headers=self.headers)
            if r.status_code == 200:
                entries = r.json()

                # Procesar SoloQ
                solo = next((i for i in entries if i["queueType"] == "RANKED_SOLO_5x5"), None)
                if solo:
                    player_data.update({
                        'tier': solo['tier'], 'rank': solo['rank'], 'lp': solo['leaguePoints'],
                        'wins': solo['wins'], 'losses': solo['losses'],
                        'winrate': round((solo['wins']/(solo['wins']+solo['losses']))*100, 1)
                    })

                    # ==============================================================================
                    # ACTUALIZACIÓN BASE DE DATOS (NUEVA ESTRUCTURA)
                    # ==============================================================================
                    user_db = User.query.filter_by(riot_puuid=puuid).first()
                    if user_db:
                        # 1. Asegurar que existe la tabla de Stats
                        if not user_db.solo_stats:
                            from app.models import SoloStats
                            user_db.solo_stats = SoloStats(user_id=user_db.id)
                            db.session.add(user_db.solo_stats)
                        
                        # 2. Guardamos datos en la nueva tabla
                        stats = user_db.solo_stats
                        stats.tier = solo['tier']
                        stats.rank = solo['rank']
                        stats.lp = solo['leaguePoints']
                        stats.wins = solo['wins']
                        stats.losses = solo['losses']
                        stats.last_update = datetime.utcnow()

                        # 3. Calculamos Score Absoluto
                        tiers = {'IRON': 0, 'BRONZE': 400, 'SILVER': 800, 'GOLD': 1200, 
                                 'PLATINUM': 1600, 'EMERALD': 2000, 'DIAMOND': 2400, 
                                 'MASTER': 2800, 'GRANDMASTER': 2800, 'CHALLENGER': 2800}
                        ranks = {'IV': 0, 'III': 100, 'II': 200, 'I': 300}

                        base = tiers.get(stats.tier, 0)
                        sub = ranks.get(stats.rank, 0)

                        if stats.tier in ['MASTER', 'GRANDMASTER', 'CHALLENGER']:
                            nuevo_score = base + stats.lp
                        else:
                            nuevo_score = base + sub + stats.lp
                        
                        stats.ladder_score = nuevo_score

                        # 4. LÓGICA RETO-Q (Referenciando la nueva tabla de stats)
                        if user_db.is_retoq and user_db.retoq_data:
                            r_data = user_db.retoq_data
                            
                            # Inicialización
                            if r_data.initial_ladder_score == 0 and r_data.initial_wins == 0:
                                r_data.initial_ladder_score = nuevo_score
                                r_data.initial_wins = stats.wins
                                r_data.initial_losses = stats.losses
                                print(f"🏁 Reto-Q iniciado para {user_db.riot_name}")

                            # Recalibración (Si era unranked y clasificó)
                            elif r_data.initial_ladder_score == 0 and stats.tier != 'UNRANKED':
                                r_data.initial_ladder_score = nuevo_score
                                r_data.initial_wins = stats.wins
                                r_data.initial_losses = stats.losses
                                print(f"⚖️ Recalibrando inicio de {user_db.riot_name}")

                        db.session.commit()
                # ==============================================================================

                # Procesar Flex (Para el Nuzlol)
                flex = next((i for i in entries if i["queueType"] == "RANKED_FLEX_SR"), None)
                if flex:
                    player_data.update({
                        'flex_tier': flex['tier'],
                        'flex_rank': flex['rank'],
                        'flex_lp': flex['leaguePoints']
                    })
        except Exception as e:
            print(f"Error actualizando liga: {e}")
            pass

        # --- BLOQUE 3: MEJORES CAMPEONES (MAESTRÍA) ---
        try:
            r = requests.get(f"https://{Config.REGION_V4}.api.riotgames.com/lol/champion-mastery/v4/champion-masteries/by-puuid/{puuid}/top?count=3", headers=self.headers)
            if r.status_code == 200:
                for c in r.json():
                    cid = str(c['championId'])
                    if cid in self.champ_map:
                        name = self.champ_map[cid]
                        player_data['top_champs'].append({
                            'name': name, 
                            'img': f"https://ddragon.leagueoflegends.com/cdn/{self.version}/img/champion/{name}.png"
                        })
        except: pass

        # --- BLOQUE 4: DATOS DE INVOCADOR (ICONO Y NIVEL) ---
        try:
            r_s = requests.get(f"https://{Config.REGION_V4}.api.riotgames.com/lol/summoner/v4/summoners/by-puuid/{puuid}", headers=self.headers)
            if r_s.status_code == 200:
                s_data = r_s.json()
                player_data['icon'] = f"https://ddragon.leagueoflegends.com/cdn/{self.version}/img/profileicon/{s_data['profileIconId']}.png"
                player_data['level'] = s_data['summonerLevel']
        except: pass

        return player_data

    def get_match_detail(self, match_id):
        data = self._get_match_raw(match_id)
        if not data: return None
        try:
            info = data['info']
            blue_team = []
            red_team = []
            damages = [p['totalDamageDealtToChampions'] for p in info['participants']]
            max_damage = max(damages) if damages else 1
            
            for p in info['participants']:
                s1 = self.spell_map.get(str(p['summoner1Id']), "SummonerFlash")
                s2 = self.spell_map.get(str(p['summoner2Id']), "SummonerIgnite")
                perk = p['perks']['styles'][0]['selections'][0]['perk']
                rune = self.rune_map.get(str(perk), "")

                player_obj = {
                    'name': p['riotIdGameName'], 'tag': p['riotIdTagline'],
                    'champ': p['championName'],
                    'champ_img': f"https://ddragon.leagueoflegends.com/cdn/{self.version}/img/champion/{p['championName']}.png",
                    'spell1_url': f"https://ddragon.leagueoflegends.com/cdn/{self.version}/img/spell/{s1}.png",
                    'spell2_url': f"https://ddragon.leagueoflegends.com/cdn/{self.version}/img/spell/{s2}.png",
                    'rune_url': f"https://ddragon.leagueoflegends.com/cdn/img/{rune}",
                    'kda': f"{p['kills']}/{p['deaths']}/{p['assists']}",
                    'kda_ratio': round((p['kills'] + p['assists']) / max(1, p['deaths']), 2),
                    'gold': f"{p['goldEarned']:,}".replace(",", "."),
                    'cs': p['totalMinionsKilled'] + p['neutralMinionsKilled'],
                    'damage': f"{p['totalDamageDealtToChampions']:,}".replace(",", "."),
                    'damage_pct': int((p['totalDamageDealtToChampions'] / max_damage) * 100),
                    'vision': p['visionScore'],
                    'level': p['champLevel'],
                    'inventory': [p.get(f'item{i}', 0) for i in range(7)],
                    'puuid': p['puuid']
                }
                if p['teamId'] == 100: blue_team.append(player_obj)
                else: red_team.append(player_obj)
                    
            return {
                'gameMode': info['gameMode'],
                'duration': f"{info['gameDuration']//60}m {info['gameDuration']%60}s",
                'blue': blue_team, 'red': red_team, 'win': info['teams'][0]['win']
            }
        except Exception as e:
            print(f"Error detalle: {e}")
            return None

    def _inicializar_o_recuperar(self, user_db):
        key = f"{user_db.riot_name}-{user_db.riot_tag}"
        default_icon = "https://ddragon.leagueoflegends.com/cdn/14.23.1/img/profileicon/29.png"
        if key not in self.memory:
            self.memory[key] = {
                "puuid": user_db.riot_puuid,
                "data": { 
                     "nombre_corto": user_db.riot_name, "tag": user_db.riot_tag, "is_live": False, 
                     "tier": "UNRANKED", "rank": "", "lp": 0, "wins":0, "losses":0, 
                     "top_champs":[], "main_lane": Config.LANE_ICONS['FILL'], "matches": [],
                     "icon": default_icon, "level": 1
                },
                "last_full_update": 0, "was_live": False
            }
            if not user_db.riot_puuid:
                puuid, icon = self._get_puuid_icon(user_db.riot_name, user_db.riot_tag)
                if puuid:
                    self.memory[key]["puuid"] = puuid
                    self.memory[key]["data"]["icon"] = icon
                    user_db.riot_puuid = puuid
                    db.session.commit()
        return self.memory[key]

    def _worker_inteligente(self):
        print("📡 [RADAR] Iniciando escaneo...")
        with self.app.app_context():
            try:
                usuarios_db = User.query.all()
                for user in usuarios_db:
                    jugador = self._inicializar_o_recuperar(user)
                    if not jugador["puuid"]: continue
                    is_live_now = self._check_is_live(jugador["puuid"])
                    jugador["data"]["is_live"] = is_live_now
                    hace_cuanto = time.time() - jugador["last_full_update"]
                    if (jugador["was_live"] and not is_live_now) or (hace_cuanto > 1800):
                        print(f"   ⚡ Radar actualizando a: {user.riot_name}")
                        active_run = NuzlockeRun.query.filter_by(user_id=user.id, is_active=True).first()
                        if active_run:
                            self.sync_nuzlocke_matches(active_run, jugador["puuid"])
                        nuevos_datos = self.update_summoner_profile(jugador["puuid"])
                        jugador["data"].update(nuevos_datos)
                        jugador["last_full_update"] = time.time()
                        time.sleep(1.0)
                    jugador["was_live"] = is_live_now
                self.is_updating = False
            except: self.is_updating = False

    def _calcular_puntaje(self, item):
        player = item['data']
        tiers = {"CHALLENGER":9,"GRANDMASTER":8,"MASTER":7,"DIAMOND":6,"EMERALD":5,"PLATINUM":4,"GOLD":3,"SILVER":2,"BRONZE":1,"IRON":0,"UNRANKED":-1}
        tier_val = tiers.get(player.get('tier', 'UNRANKED').split(' ')[0], -1)
        rank_val = {"I":3,"II":2,"III":1,"IV":0,"":0}.get(player.get('rank', ''), 0)
        return (tier_val * 4000) + (rank_val * 100) + player.get('lp', 0)

    def get_data_actualizada(self):
        if not self.is_updating and (time.time() - self.last_radar_run > 60):
            self.is_updating = True
            self.last_radar_run = time.time()
            threading.Thread(target=self._worker_inteligente).start()
        lista = []
        with self.lock:
            for k, v in self.memory.items(): lista.append(v['data'])
        lista.sort(key=lambda x: self._calcular_puntaje({'data': x}), reverse=True)
        return lista

    def _get_puuid_icon(self, name, tag):
        try:
            url = f"https://{Config.REGION_ACCOUNT}.api.riotgames.com/riot/account/v1/accounts/by-riot-id/{name}/{tag}"
            r = requests.get(url, headers=self.headers)
            if r.status_code != 200: return None, None
            data = r.json()
            return data['puuid'], f"https://ddragon.leagueoflegends.com/cdn/{self.version}/img/profileicon/29.png"
        except: return None, None

    def _check_is_live(self, puuid):
        try:
            url = f"https://{Config.REGION_V4}.api.riotgames.com/lol/spectator/v5/active-games/by-summoner/{puuid}"
            return (requests.get(url, headers=self.headers).status_code == 200)
        except: return False

    # =================================================================
    # NUEVA FUNCIÓN: SINCRONIZADOR CON BASE DE DATOS (AHORRA API)
    # =================================================================
    def sync_nuzlocke_matches(self, run, puuid):
        """
        Sincronización Multijugador:
        Al procesar las partidas de un jugador, revisa si los otros 9 participantes
        también son usuarios de la app con Nuzlockes activos.
        """
        ahora = datetime.utcnow()
        # Control de tiempo para no saturar la API
        if run.last_update and (ahora - run.last_update) < timedelta(minutes=2):
            return
        
        print(f"🌍 [RIOT API] Escaneando partidas de {run.user_id} para el grupo...")
        
        try:
            # Buscamos partidas de Flex (queue 440)
            url = f"https://{Config.REGION_ACCOUNT}.api.riotgames.com/lol/match/v5/matches/by-puuid/{puuid}/ids?start=0&count=20&queue=440"
            ids = requests.get(url, headers=self.headers).json()
            
            for m_id in ids:
                match_data = self._get_match_raw(m_id)
                if not match_data: continue
                info = match_data['info']

                # --- EL CAMBIO ESTÁ AQUÍ: BARRIDO DE LOS 10 PARTICIPANTES ---
                for participant in info['participants']:
                    p_puuid = participant['puuid']

                    # 1. Intentamos buscar por PUUID
                    target_user = User.query.filter_by(riot_puuid=p_puuid).first()

                    # 2. Si NO lo encontramos por PUUID, lo buscamos por Nombre y Tag
                    if not target_user:
                        p_name = participant.get('riotIdGameName')
                        p_tag = participant.get('riotIdTagline')

                        if p_name and p_tag:
                            target_user = User.query.filter(
                                User.riot_name.ilike(p_name), 
                                User.riot_tag.ilike(p_tag)
                            ).first()

                            # Si ahora sí lo encontramos, le guardamos el PUUID para la próxima
                            if target_user:
                                target_user.riot_puuid = p_puuid
                                db.session.commit()

                    # 3. Una vez que ya agotamos las búsquedas de usuario, vemos si tiene una Run
                    if target_user:
                        # IMPORTANTE: Revisa si tu modelo es NuzlockeRun o NuzlockerRun 
                        # (en tus fotos anteriores aparecía con "r")
                        target_run = NuzlockeRun.query.filter_by(user_id=target_user.id, is_active=True).first()

                        if target_run:
                            # 1. ¿Ya existe?
                            exists = NuzlockeMatch.query.filter_by(run_id=target_run.id, match_id=m_id).first()
                            if exists: continue
                
                            # 2. Margen de tiempo: Le restamos 5 minutos (300,000 ms) al inicio 
                            # por si crearon el nuzlocke mientras cargaba la partida.
                            start_time_with_buffer = (target_run.start_date.timestamp() * 1000) - 300000
                            if info.get('gameCreation', 0) < start_time_with_buffer:
                                continue

                            # 4. ¿La partida ocurrió después de que este usuario empezó su Nuzlocke?
                            if info.get('gameCreation', 0) < (target_run.start_date.timestamp() * 1000):
                                continue

                            # 5. ¿El campeón que usó está en SU nómina de Nuzlocke?
                            p_champ = participant['championName'].lower()
                            # Normalización para Wukong / MonkeyKing
                            p_champ_norm = 'monkeyking' if p_champ == 'wukong' else p_champ
                            
                            # Sacamos la lista de campeones del Nuzlocke de ESTE usuario
                            target_champs = [c.champion_id.lower() for c in target_run.champions]
                            # Normalizamos también la lista del equipo
                            target_champs_norm = ['monkeyking' if c == 'wukong' else c for c in target_champs]

                            if p_champ_norm in target_champs_norm:

                                should_ignore = target_run.is_paused
                                # 6. ¡GUARDAMOS LA PARTIDA PARA ESTE USUARIO!
                                new_match = NuzlockeMatch(
                                    run_id=target_run.id,
                                    match_id=m_id,
                                    champion_name=participant['championName'],
                                    win=participant['win'],
                                    kda=f"{participant['kills']}/{participant['deaths']}/{participant['assists']}",
                                    date=info['gameCreation'],
                                    is_ignored=should_ignore,
                                    match_data_json=json.dumps({
                                        'cs': participant['totalMinionsKilled'] + participant['neutralMinionsKilled'],
                                        'duration': f"{info['gameDuration']//60}m {info['gameDuration']%60}s",
                                        'img': f"https://ddragon.leagueoflegends.com/cdn/{self.version}/img/champion/{participant['championName']}.png"
                                    })
                                )
                                db.session.add(new_match)
                                print(f"✨ Partida {m_id} anotada a {target_user.riot_name} ({participant['championName']})")

                                if participant['win']:
                                    kills = participant['kills']
                                    deaths = participant['deaths']
                                    assists = participant['assists']
                                    
                                    # Determinamos la lógica según el rol del Nuzlocke
                                    if run.lane.upper() == 'SUPPORT':
                                        puntos_partida = (kills * 10) - (deaths * 7) + (assists * 10)
                                    else:
                                        puntos_partida = (kills * 10) - (deaths * 10) + (assists * 5)
                                    
                                    # Aseguramos que no gane puntos negativos si le fue muy mal
                                    puntos_ganados = max(0, puntos_partida)
                                    
                                    # Buscamos al dueño del Nuzlocke para sumarle los puntos
                                    owner = User.query.get(run.user_id)
                                    if owner:
                                        owner.points += puntos_ganados
                                        print(f"💰 {owner.riot_name} ganó {puntos_ganados} puntos!")

            # Marcamos la última actualización del Nuzlocke que disparó la búsqueda
            run.last_update = ahora
            db.session.commit()

        except Exception as e:
            db.session.rollback()
            print(f"❌ Error en sincronización multijugador: {e}")

    def get_random_champs_for_roulette(self, lane, exclude_ids):
        import random
        pool_names = self.lane_pools.get(lane, [])
        if not pool_names:
            pool_names = list(self.champ_map.values())

        roulette_list = []
        for name in pool_names:
            if name not in exclude_ids:
                roulette_list.append({
                    'id': name,
                    'img': f"https://ddragon.leagueoflegends.com/cdn/{self.version}/img/champion/{name}.png"
                })
        
        random.shuffle(roulette_list)
        if not roulette_list: return []
        final_list = roulette_list * (50 // len(roulette_list) + 1)
        return final_list[:50]
    

    # =================================================================
    # SINCRONIZADOR SOLOQ (QUEUE 420) + LÓGICA RETO-Q (POR TIEMPO)
    # =================================================================
    def sync_solo_matches(self, user):
        # 1. GARANTIZAR QUE EXISTAN LAS TABLAS (Lazy Creation)
        if not user.solo_stats:
            from app.models import SoloStats
            user.solo_stats = SoloStats(user_id=user.id)
            db.session.add(user.solo_stats)
            db.session.commit() 

        if user.is_retoq and not user.retoq_data:
            from app.models import RetoQ
            user.retoq_data = RetoQ(user_id=user.id)
            db.session.add(user.retoq_data)
            db.session.commit()

        # 2. LÓGICA DE FECHAS Y RESET SEMANAL
        ahora = datetime.utcnow()
        stats = user.solo_stats
        
        # --- DEFINICIÓN DE TIEMPOS ---
        # Fecha de Inicio del Torneo: 8 de Enero de 2026 (Jueves)
        INICIO_RETO = datetime(2026, 1, 8)
        
        # Lógica de Reset Semanal (Jueves)
        if user.is_retoq and user.retoq_data:
            r_data = user.retoq_data
            
            # Calculamos cuál fue el último Jueves pasado
            # weekday(): 0=Lun, 1=Mar, 2=Mie, 3=Jue, 4=Vie...
            dias_desde_jueves = (ahora.weekday() - 3) % 7
            ultimo_jueves = ahora - timedelta(days=dias_desde_jueves)
            ultimo_jueves = ultimo_jueves.replace(hour=0, minute=0, second=0, microsecond=0)
            
            # Si el último chequeo fue ANTES del último jueves, toca resetear semana
            # (Y si el último jueves es posterior o igual al inicio del reto)
            if (not r_data.last_week_check or r_data.last_week_check < ultimo_jueves) and ultimo_jueves >= INICIO_RETO:
                print(f"🔄 [RETO-Q] ¡Nueva Semana para {user.riot_name}! Reseteando contador.")
                r_data.weekly_games = 0
                r_data.last_week_check = ahora
                db.session.commit()

        # Cache de 2 minutos para no saturar la API
        if stats.last_update and (ahora - stats.last_update) < timedelta(minutes=2):
            return

        print(f"🌍 [RIOT API] Buscando SoloQ para {user.riot_name}...")
        
        try:
            url = f"https://{Config.REGION_ACCOUNT}.api.riotgames.com/lol/match/v5/matches/by-puuid/{user.riot_puuid}/ids?start=0&count=10&queue=420"
            ids = requests.get(url, headers=self.headers).json()
            
            nuevas = 0
            if isinstance(ids, list):
                for m_id in ids:
                    if SoloMatch.query.filter_by(match_id=m_id).first(): continue

                    match_data = self._get_match_raw(m_id)
                    if not match_data: continue
                    info = match_data['info']
                    
                    # FECHA DE LA PARTIDA (En milisegundos -> datetime)
                    fecha_partida = datetime.fromtimestamp(info['gameCreation'] / 1000)

                    me = next((p for p in info['participants'] if p['puuid'] == user.riot_puuid), None)
                    if me:
                        # --- LÓGICA RETO-Q ---
                        # Solo cuenta si: 
                        # 1. Es participante activo (no baneado)
                        # 2. La partida fue DESPUÉS del inicio del reto (8/1/26)
                        if user.is_retoq and user.retoq_data and not user.retoq_data.is_banned:
                            
                            if fecha_partida >= INICIO_RETO:
                                duration = info['gameDuration']
                                is_remake = duration < 240 
                                
                                if not is_remake:
                                    user.retoq_data.weekly_games += 1
                                    print(f"💀 [RETO-Q] {user.riot_name} partida #{user.retoq_data.weekly_games} (Fecha: {fecha_partida})")
                                    
                                    if user.retoq_data.weekly_games > 5:
                                        user.retoq_data.is_banned = True
                                        print(f"❌ [BAN] {user.riot_name} ELIMINADO.")
                            else:
                                print(f"ℹ️ Partida ignorada por ser antes del inicio del reto ({fecha_partida})")
                        
                        # --- GUARDAR PARTIDA (Esto siempre se guarda para el historial) ---
                        new_match = SoloMatch(
                            user_id=user.id,
                            match_id=m_id,
                            champion_name=me['championName'],
                            win=me['win'],
                            kda=f"{me['kills']}/{me['deaths']}/{me['assists']}",
                            lane=me.get('teamPosition', 'FILL'),
                            date=info['gameCreation'],
                            match_data_json=json.dumps({
                                'cs': me['totalMinionsKilled'] + me['neutralMinionsKilled'],
                                'duration': f"{info['gameDuration']//60}m {info['gameDuration']%60}s",
                                'img': f"https://ddragon.leagueoflegends.com/cdn/{self.version}/img/champion/{me['championName']}.png"
                            })
                        )
                        db.session.add(new_match)
                        nuevas += 1
                
                # Limpieza de historial antiguo (>20 partidas)
                all_matches = SoloMatch.query.filter_by(user_id=user.id).order_by(SoloMatch.date.desc()).all()
                if len(all_matches) > 20:
                    for old_match in all_matches[20:]:
                        db.session.delete(old_match)
                
                stats.last_update = ahora
                db.session.commit()
                print(f"✅ Sincronizado. {nuevas} nuevas.")
            else:
                print(f"⚠️ Error API: {ids}")

        except Exception as e:
            print(f"❌ Error: {e}")
            db.session.rollback()


    def get_ranking_data(self):
        data = self.get_data_actualizada()  
        
        filtered_data = [] 

        OPGG_MAP = {
            'TOP': 'top', 'JUNGLE': 'jungle', 'MID': 'mid', 
            'MIDDLE': 'mid', 'BOTTOM': 'adc', 'SUPPORT': 'support'
        }
    
        for player in data:
            # Buscamos al usuario en DB
            user_db = User.query.filter_by(riot_name=player['nombre_corto'], riot_tag=player['tag']).first()
            
            # FILTRO RETO-Q
            if user_db and user_db.is_retoq:
                continue 

            # Estructura base
            nuz_stats = {
                'active': False, 'wins': 0, 'status': 'Inactivo', 
                'mvp_img': None, 'mvp_name': '---', 
                'lane_img': None, 'lane_name': 'jungle', 'team': []
            }
    
            if user_db:
                run = NuzlockeRun.query.filter_by(user_id=user_db.id).order_by(NuzlockeRun.id.desc()).first()
                if run:
                    nuz_stats['active'] = True
                    nuz_stats['status'] = 'VIVO' if run.is_active else 'MUERTO'
                    nuz_stats['lane_img'] = Config.LANE_ICONS.get(run.lane, Config.LANE_ICONS['FILL'])
                    
                    current_lane = run.lane.upper() if run.lane else 'JUNGLE'
                    nuz_stats['lane_name'] = OPGG_MAP.get(current_lane, 'jungle')
    
                    for champ in run.champions.order_by(NuzlockeChampion.position_slot):
                        raw_name = champ.champion_id.lower().replace("'", "").replace(" ", "").replace(".", "")
                        if raw_name == 'monkeyking': raw_name = 'wukong'
    
                        img = f"https://ddragon.leagueoflegends.com/cdn/{self.version}/img/champion/{champ.champion_id}.png"
                        
                        nuz_stats['team'].append({
                            'name': champ.champion_id, 
                            'img': img, 
                            'is_alive': champ.is_alive,
                            'opgg_url': f"https://www.op.gg/champions/{raw_name}/build/{nuz_stats['lane_name']}"
                        })
    
                    wins = NuzlockeMatch.query.filter_by(run_id=run.id, win=True, is_ignored=False).count()
                    nuz_stats['wins'] = wins
    
                    from sqlalchemy import func
                    mvp_query = db.session.query(NuzlockeMatch.champion_name, func.count(NuzlockeMatch.id))\
                        .filter_by(run_id=run.id, win=True)\
                        .group_by(NuzlockeMatch.champion_name)\
                        .order_by(func.count(NuzlockeMatch.id).desc()).first()
                    
                    if mvp_query:
                        nuz_stats['mvp_name'] = mvp_query[0]
                        nuz_stats['mvp_img'] = f"https://ddragon.leagueoflegends.com/cdn/{self.version}/img/champion/{mvp_query[0]}.png"
                    else:
                        nuz_stats['mvp_img'] = f"https://ddragon.leagueoflegends.com/cdn/{self.version}/img/profileicon/29.png"
    
            player['nuzlocke'] = nuz_stats
            filtered_data.append(player)
            
        return filtered_data
    
    def update_league_data(self, puuid):
        """Nueva función para traer solo datos de liga actualizados"""
        try:
            r = requests.get(f"https://{Config.REGION_V4}.api.riotgames.com/lol/league/v4/entries/by-puuid/{puuid}", headers=self.headers)
            if r.status_code == 200:
                datos = r.json()
                # Buscamos en Flex primero
                rank = next((i for i in datos if i["queueType"] == "RANKED_FLEX_SR"), None)
                
                if rank:
                    return {
                        'tier': rank['tier'], 'rank': rank['rank'],
                        'lp': rank['leaguePoints']
                    }
        except: pass
        return {}