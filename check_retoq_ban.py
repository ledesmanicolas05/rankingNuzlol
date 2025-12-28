from app import db, create_app
from app.models import User

app = create_app()

def judgement_day():
    """
    EL JUICIO FINAL DEL RETO-Q
    --------------------------
    Recorre todos los usuarios activos del Reto-Q.
    - Si jugaron != 5 partidas (menos de 5 o más de 5): BAN.
    - Si jugaron exactamente 5: SOBREVIVEN y su contador vuelve a 0.
    """
    with app.app_context():
        print("⚖️  INICIANDO EL JUICIO FINAL DEL RETO-Q...")
        
        # 1. Buscamos solo a los que están en el reto y siguen vivos
        gladiadores = User.query.filter_by(is_retoq=True, retoq_banned=False).all()
        
        bajas = 0
        sobrevivientes = 0

        if not gladiadores:
            print("   No hay participantes activos en el Reto-Q para juzgar.")
            return

        for g in gladiadores:
            partidas = g.retoq_weekly_games
            print(f" -> Juzgando a {g.riot_name} (#{g.riot_tag})... Partidas: {partidas}")

            # LA REGLA DE ORO: Tienen que ser EXACTAMENTE 5
            if partidas == 5:
                # El jugador cumple y pasa a la siguiente semana
                print(f"    ✅ SALVADO. Cumplió la cuota exacta.")
                sobrevivientes += 1
            else:
                # El jugador falló (ya sea por jugar de menos o de más)
                g.retoq_banned = True
                motivo = "JUGÓ DE MENOS" if partidas < 5 else "JUGÓ DE MÁS"
                print(f"    ❌ BANEADO (Muerte Súbita): {motivo} ({partidas}/5)")
                bajas += 1
            
            # REINICIO SEMANAL
            # Independientemente de si vive o muere, reseteamos el contador para la próxima semana
            # (Si está baneado, el contador en 0 no importa porque is_retoq_banned es True)
            g.retoq_weekly_games = 0

        # Guardamos la sentencia en la base de datos
        db.session.commit()
        
        print("\n" + "="*40)
        print(f"💀 RESULTADOS DEL JUICIO:")
        print(f"   - Sobrevivientes: {sobrevivientes}")
        print(f"   - Eliminados hoy: {bajas}")
        print("="*40)

if __name__ == '__main__':
    judgement_day()