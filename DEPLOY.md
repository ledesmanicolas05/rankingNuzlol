# Deploy: Oracle Cloud (Always Free) + Supabase

La app corre en una VM gratis de Oracle, que no se duerme. Ahí viven dos procesos:

- **nuzlol-web**: Flask + gunicorn detrás de Caddy, que pone HTTPS automático.
- **nuzlol-worker**: el radar. Cada minuto revisa quién está en partida, sincroniza las partidas con Riot y cierra las semanas del Reto-Q.

La base de datos es Postgres en Supabase (proyecto `ranking-nuzlol`, región São Paulo, plan gratis). El esquema ya está creado.

## 1. Datos de conexión de Supabase

1. Entra a https://supabase.com/dashboard → proyecto **ranking-nuzlol**.
2. **Project Settings → Database → Reset database password**. Elige una contraseña y guárdala.
3. Arriba toca **Connect** → pestaña **Connection string** → **Session pooler** (funciona con IPv4, que es lo que usa la VM de Oracle).
4. Copia la URL y reemplaza `[YOUR-PASSWORD]` por la contraseña del paso 2. Esa URL es tu `DATABASE_URL`.

## 2. Crear la VM en Oracle Cloud

1. Crea la cuenta en https://signup.cloud.oracle.com. Te piden una tarjeta solo para verificar: el plan Always Free no cobra.
   - Región de inicio: **Brazil East (São Paulo)**, para tener poca latencia con Supabase y con los servidores de Riot LAS. La región **no se puede cambiar después**.
2. **Compute → Instances → Create instance**:
   - Imagen: **Canonical Ubuntu 24.04**.
   - Shape: **Ampere A1 (VM.Standard.A1.Flex)** con 1 OCPU y 6 GB de RAM. Si dice *Out of capacity*, prueba otro "Availability domain" o usa **VM.Standard.E2.1.Micro** (AMD, también gratis y alcanza para la app).
   - **Add SSH keys → Generate a key pair for me** y descarga la clave privada (`.key`).
3. Cuando la instancia esté en *Running*, copia su **Public IP address**.
4. Abre los puertos web: en la instancia, **Subnet → Default Security List → Add Ingress Rules**:
   - Source CIDR `0.0.0.0/0`, protocolo TCP, puerto destino **80**.
   - Repite lo mismo para el puerto **443**.

## 3. Instalar la app (una sola vez)

Desde PowerShell en tu PC:

```powershell
ssh -i C:\ruta\a\tu-clave.key ubuntu@IP_PUBLICA
```

Ya dentro de la VM. Como el repositorio es **privado**, primero le das a la VM una clave de solo lectura (deploy key):

```bash
ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519
cat ~/.ssh/id_ed25519.pub
```

Copia la línea que se imprime. En GitHub entra al repo → **Settings → Deploy keys → Add deploy key**, pégala con el título `oracle-vm` y **no** marques "Allow write access". Después, en la VM:

```bash
ssh-keyscan github.com >> ~/.ssh/known_hosts
sudo mkdir -p /opt/nuzlol && sudo chown ubuntu /opt/nuzlol
git clone git@github.com:ledesmanicolas05/rankingNuzlol.git /opt/nuzlol
bash /opt/nuzlol/deploy/setup.sh
```

La primera vez el script se detiene y te pide editar el archivo `.env`:

```bash
nano /opt/nuzlol/.env
```

Completa `DATABASE_URL` (del paso 1) y `RIOT_API_KEY` (tu key personal). `SECRET_KEY` ya viene generada. Guarda con `Ctrl+O`, `Enter` y `Ctrl+X`, y vuelve a correr el script:

```bash
bash /opt/nuzlol/deploy/setup.sh
```

Al final imprime la URL pública, por ejemplo `https://129-151-10-20.sslip.io`. Ese es el link para compartir con tus amigos.

Si tienes un dominio propio, apúntalo a la IP de la VM y corre `DOMAIN=tudominio.com bash /opt/nuzlol/deploy/setup.sh`.

## 4. Actualizar después de cambios en GitHub

```bash
bash /opt/nuzlol/deploy/update.sh
```

## Comandos útiles (en la VM)

| Para qué | Comando |
|---|---|
| Ver logs web | `journalctl -u nuzlol-web -f` |
| Ver logs del radar | `journalctl -u nuzlol-worker -f` |
| Reiniciar | `sudo systemctl restart nuzlol-web nuzlol-worker` |
| Dar puntos de tienda | `cd /opt/nuzlol && FLASK_APP=run.py venv/bin/flask add-points "Nombre" TAG 500` |

## Límites a tener en cuenta

- **Oracle Always Free:** sin límite de tiempo y sin suspensión. Oracle puede reclamar instancias que pasen 7 días casi sin uso de CPU, red ni memoria, pero el radar corre cada minuto y lo evita. Tráfico de salida: 10 TB por mes.
- **Supabase Free:** 500 MB de base de datos, sobra para miles de partidas. Pausa el proyecto tras 7 días **sin ninguna actividad**, pero el radar consulta cada minuto, así que no pasa. No hay backups automáticos en el plan gratis.
- **Riot API (key personal):** 20 pedidos por segundo y 100 cada 2 minutos. La app se limita sola a 90 cada 2 minutos. Con unos 30 jugadores anda bien. Con muchos más, conviene subir `WORKER_INTERVAL_SECONDS` en `.env`.
