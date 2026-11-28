# Brawl Stats — Draft Assistant, Match Logger & Club Dashboard

Plataforma full-stack para el análisis competitivo de **Brawl Stars**: asistente de draft en tiempo real basado en suavizado bayesiano, registro automático de partidas y percepciones, estadísticas por brawler/mapa/modo y gestión de clubes con foro interno.

---

## Arquitectura y Stack

* **Frontend:** React 19 + Vite 8 + React Router 7 + Vitest ([`frontend/`](./frontend/README.md))
* **Backend:** Django 5 + Django REST Framework (`TokenAuthentication`) ([`backend/`](./backend/config/settings.py))
* **Despliegue:** **Vercel** (Frontend estático + Backend Django WSGI serverless vía [`api/index.py`](./api/index.py) y [`vercel.json`](./vercel.json))
* **Base de Datos:** **Supabase PostgreSQL** (Transaction Pooler puerto `6543` en producción; SQLite en desarrollo local)
* **Scraper de Meta (Local):** Scripts en [`scraper/`](./scraper/README.md) usando `curl-cffi` (BrawlPlanet) y Playwright (Brawlify)

Para el detalle del modelo matemático del motor de recomendaciones, consulta [`architecture_proposal.md`](./architecture_proposal.md).

---

## Módulos del Backend (`backend/apps/`)

| App | Responsabilidad |
| :--- | :--- |
| `core` | `Player` (vinculado a `User`), `Brawler`, `Map`, Token Auth, `SiteAdminOverviewView`, `seed_catalog` (`api.brawlapi.com`), `sync_meta_stats` |
| `brawlers` | Estadísticas globales y por mapa (`MetaBrawlerStats`, `MetaMapStats`, `MetaMatchup`) |
| `matches` | Historial (`Match`), `DraftEvent`, `SyncLog` (detección de huecos), `adaptive_sync`, `ingest_club_matches` |
| `drafting` | Percepciones subjetivas (`Perception`) y motor de sugerencias (`DraftSuggestionView`) |
| `clubs` | Clubes (`Club`, `ClubMember`, `LinkRequest`, `ClubConfig`), ranking de seniority y foro interno |

---

## Ejecución en Local

### 1. Backend (Django)

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # Configura SECRET_KEY, BRAWL_STARS_API_KEY y opcionalmente DATABASE_URL
python manage.py migrate
python manage.py runserver
```

Si deseas cargar el respaldo de datos inicial en local o en Supabase:
```bash
python manage.py loaddata db_backup.json
```

### 2. Frontend (Vite)

```bash
cd frontend
npm install
npm run dev
```

Vite expone el cliente en `http://localhost:5173` y redirige `/api/*` hacia `http://127.0.0.1:8000` (ver [`frontend/vite.config.js`](./frontend/vite.config.js)).

---

## Despliegue en Producción (Vercel + Supabase)

### Variables de Entorno en Vercel

| Variable | Descripción |
| :--- | :--- |
| `DATABASE_URL` | Cadena de conexión al **Transaction Pooler** de Supabase (puerto `6543`) |
| `SECRET_KEY` | Clave secreta de Django para producción |
| `DEBUG` | `False` |
| `ALLOWED_HOSTS` | `.vercel.app` (o tu dominio personalizado) |
| `BRAWL_STARS_API_KEY` | Token de `developer.brawlstars.com` con la IP del proxy autorizada |
| `BRAWL_API_BASE_URL` | URL del proxy con IP fija (ej. `https://bsproxy.royaleapi.dev/v1`), ya que Vercel usa IPs dinámicas |
| `CORS_ALLOWED_ORIGINS` | Orígenes extra permitidos en producción separados por coma (además de `*.vercel.app`) |
| `GITHUB_ACTIONS_TOKEN` | *(Opcional)* Fine-grained PAT (`Actions: Read & Write`) para disparar el sync del meta desde `/site-admin` |

> **Nota sobre Supabase:** El plan gratuito pausa la base de datos tras 7 días de inactividad total. Los workflows en GitHub Actions la mantienen activa automáticamente.

---

## Automatización (GitHub Actions) y Panel Admin

* **Panel Site Admin (`/site-admin`):** Disponible para usuarios `staff`/`superuser` con métricas globales, creación de clubes, visor de `SyncLog` (con alertas `⚠️ GAP`) y botón para disparar la actualización del metagame.
* **`.github/workflows/sync_matches.yml`:** Ejecuta `adaptive_sync` cada 2 horas (`0 */2 * * *`) para miembros activos del club y cuentas web.
* **`.github/workflows/sync_meta.yml`:** Ejecuta `seed_catalog` + `scrape_brawlplanet.py` + `merge_sources.py` + `sync_meta_stats` (con retención de 30 días) los lunes y jueves.

---

## Actualización del Meta (Scraper Local)

El pipeline de scraping corre localmente (no en Vercel) y sincroniza brawlers, mapas y win/pick rates hacia la base de datos configurada en `backend/.env`:

```bash
./update_meta.sh
```
