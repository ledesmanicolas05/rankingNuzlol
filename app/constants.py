"""Static game data and scoring tables shared across the app."""

TIER_ORDER = {
    'UNRANKED': -1, 'IRON': 0, 'BRONZE': 1, 'SILVER': 2, 'GOLD': 3, 'PLATINUM': 4,
    'EMERALD': 5, 'DIAMOND': 6, 'MASTER': 7, 'GRANDMASTER': 8, 'CHALLENGER': 9,
}
DIVISION_ORDER = {'IV': 0, 'III': 1, 'II': 2, 'I': 3, '': 0}
APEX_TIERS = ('MASTER', 'GRANDMASTER', 'CHALLENGER')

NUZLOCKE_LANES = ('TOP', 'JUNGLE', 'MIDDLE', 'BOTTOM', 'SUPPORT')
NUZLOCKE_TEAM_SIZE = 6

OPGG_LANES = {'TOP': 'top', 'JUNGLE': 'jungle', 'MID': 'mid', 'MIDDLE': 'mid', 'BOTTOM': 'adc', 'SUPPORT': 'support'}


def tier_value(tier):
    return TIER_ORDER.get(str(tier or 'UNRANKED').upper(), -1)


def division_value(rank):
    return DIVISION_ORDER.get(str(rank or '').upper(), 0)


def ladder_score(tier, rank, lp):
    """Absolute ladder position: 400 per tier, 100 per division, plus LP (apex tiers share one ladder)."""
    tier = (tier or 'UNRANKED').upper()
    if tier == 'UNRANKED':
        return 0
    if tier in APEX_TIERS:
        return 2800 + (lp or 0)
    return tier_value(tier) * 400 + division_value(rank) * 100 + (lp or 0)


def ranking_score(tier, rank, lp):
    """Sort key for the SoloQ table (unranked players last)."""
    return tier_value(tier) * 4000 + division_value(rank) * 100 + (lp or 0)


# Champions offered by the division-up roulette, per lane (Data Dragon ids).
LANE_POOLS = {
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
