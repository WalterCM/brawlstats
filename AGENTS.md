# AGENTS.md — Guía Operativa y Arquitectura para Agentes de IA

Este documento define el contexto técnico, la arquitectura, las convenciones y las reglas operativas para cualquier agente de IA que trabaje en **Brawl Stats** (`brawlstats`).

---

## 1. Identidad y Propósito del Sistema

- **Nombre del Proyecto:** **Brawl Stats** (`brawlstats`)
- **Propósito:** Asistente táctico de Draft para Brawl Stars (Ranked y Normal), registro de batallas y percepciones post-partida, análisis de tendencias/estadísticas por brawler/mapa/modo, y gestión de clubes con foro interno.
- **Principio de Datos:** Los datos de partidas, jugadores, brawlers, mapas y meta provienen de la API oficial de Brawl Stars (`api.brawlstars.com`), Brawlify (`brawlapi.com` / `brawlify.com`) y BrawlPlanet (`brawlplanet.com`). No inventar datos sintéticos en producción.

---

## 2. Estructura del Repositorio

```text
brawlstats/
├── .github/workflows/
│   ├── sync_matches.yml           # Cron cada 2h de adaptive_sync (GitHub Actions)
│   └── sync_meta.yml              # Cron lunes/jueves del pipeline de Metagame
├── api/
│   └── index.py                   # Entrypoint WSGI para Vercel (@vercel/python)
├── backend/                       # API REST Django 5 + Django REST Framework
│   ├── config/
│   │   ├── settings.py            # Configuración Django, Supabase Pooler, CORS, BRAWL_API_BASE_URL
│   │   ├── urls.py                # Enrutamiento /api/ y /admin/
│   │   └── wsgi.py                # WSGI application
│   ├── apps/
│   │   ├── core/                  # Player (user OneToOne), Brawler, Map, Token Auth, SiteAdmin, seed_catalog (api.brawlapi.com), sync_meta_stats (30d retention)
│   │   ├── brawlers/              # MetaBrawlerStats, MetaMatchup, MetaMapStats
│   │   ├── matches/               # Match, DraftEvent, SyncLog, adaptive_sync, ingest_club_matches
│   │   ├── drafting/              # Perception y motor de recomendación (DraftSuggestionView)
│   │   └── clubs/                 # Club, ClubMember, LinkRequest, ClubConfig, Seniority y Foro interno
│   ├── manage.py
│   ├── requirements.txt
│   ├── .env.example
│   └── db_backup.json             # Respaldo JSON de referencia (loaddata)
├── frontend/                      # SPA React 19 + Vite 8 + Vitest
│   ├── src/
│   │   ├── components/            # BattleLog, GlobalFilterBar, MapSelectorModal, etc.
│   │   ├── context/               # FilterContext
│   │   ├── services/api.js        # Cliente REST hacia /api con TokenAuthentication
│   │   ├── utils/                 # helpers, matchFilters
│   │   ├── test/                  # Suite Vitest + Testing Library
│   │   ├── ClubDashboard.jsx      # My Club (Stats + Roster & Admin + Forum)
│   │   ├── SiteAdminPanel.jsx     # Panel /site-admin para administradores del sitio
│   │   └── App.jsx                # Rutas y vistas principales
│   ├── package.json
│   └── vite.config.js             # Proxy local /api -> http://127.0.0.1:8000
├── scraper/                       # Scripts locales de scraping de meta (NO desplegar en Vercel)
│   ├── scrape_brawlplanet.py      # Scraper SSR con curl-cffi
│   ├── scrape_brawlify.py         # Scraper con Playwright
│   ├── merge_sources.py           # Fusión de fuentes hacia JSONs de Django
│   └── README.md
├── update_meta.sh                 # Pipeline local completo de actualización de meta
├── requirements.txt               # Dependencias raíz para Vercel (@vercel/python)
├── vercel.json                    # Builds y rutas de Vercel (Frontend + /api -> api/index.py)
├── architecture_proposal.md       # Diseño matemático y arquitectura del motor de draft
├── README.md                      # Documentación principal del proyecto
└── AGENTS.md                      # Este archivo
```

---

## 3. Stack Tecnológico y Decisiones de Despliegue

- **Frontend:** React 19 + Vite 8 + React Router 7 + Vitest. Compila a `frontend/dist` y se sirve en Vercel.
- **Backend:** Django 5 + DRF (`TokenAuthentication`), ejecutado en producción como función serverless WSGI en Vercel vía `api/index.py`.
- **Base de Datos:** PostgreSQL en **Supabase** usando el **Transaction Pooler (puerto `6543`)**. En serverless (`VERCEL=1`), `CONN_MAX_AGE` debe ser `0` y `DISABLE_SERVER_SIDE_CURSORS = True`. En desarrollo local usa `sqlite3` si no se define `DATABASE_URL`.
- **Brawl Stars API:** Las peticiones a Supercell usan `settings.BRAWL_API_BASE_URL` (por defecto `https://api.brawlstars.com/v1` en local). En Vercel se debe usar un proxy con IP fija autorizada en el portal de Supercell (ej. `https://bsproxy.royaleapi.dev/v1`), ya que las IPs serverless son dinámicas.
- **Timeouts Serverless:** Vercel Hobby tiene un límite estricto de 10s por petición. Evitar consultas N+1 (como en `DraftSuggestionView`) y no ejecutar scrapers pesados dentro de endpoints HTTP.
- **Scraper:** Corre exclusivamente en local mediante `scraper/` y `update_meta.sh`.

---

## 4. Comandos de Verificación y Flujo de Trabajo

Antes de dar por finalizada cualquier modificación de código:

1. **Backend (Django):**
   ```bash
   cd backend
   .venv/bin/python manage.py check
   .venv/bin/python manage.py test --noinput
   ```
2. **Frontend (Vite + Vitest):**
   ```bash
   cd frontend
   npm test
   npm run lint
   npm run build
   ```
3. **Entrypoint Vercel:**
   ```bash
   backend/.venv/bin/python -c "import api.index; print(api.index.app)"
   ```

---

## 5. Reglas Operativas para Agentes

### A. Control de Versiones (Git)
- **Sin commits ni push automáticos:** Nunca ejecutar `git commit`, `git push`, `git reset`, `git checkout`, `git merge` ni `git rebase` salvo petición explícita del usuario.
- **Solo lectura permitida:** `git status`, `git diff`, `git log` están permitidos para diagnóstico.

### B. Seguridad y Secretos
- **Nunca exponer credenciales:** Jamás leer ni imprimir el contenido de `backend/.env`, tokens (`BRAWL_STARS_API_KEY`, `SECRET_KEY`), contraseñas o cadenas `DATABASE_URL` reales.
- **Archivos protegidos:** No modificar ni eliminar `backend/db.sqlite3`, `backend/db_backup*.sqlite3` ni `backend/db_backup.json` salvo indicación explícita.

### C. Calidad y Alcance de Cambios
- **Ediciones quirúrgicas:** Realizar cambios mínimos y localizados; preservar comentarios y docstrings existentes.
- **Entorno limpio:** No dejar scripts temporales en la raíz ni en `backend/` o `frontend/`. Cualquier script temporal de prueba debe ir fuera o eliminarse al terminar.
- **Sincronización con la documentación:** Si agregas endpoints, modelos, variables de entorno o cambias flujos de despliegue, actualiza `README.md` y `.env.example`.
