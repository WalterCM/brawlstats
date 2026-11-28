# Scraper de Meta (BrawlPlanet + Brawlify)

Scripts locales para extraer estadísticas competitivas de brawlers por mapa y generar los archivos JSON que alimentan la base de datos de **Brawl Stats**.

> **Nota:** Este módulo se ejecuta **únicamente en local** (no se despliega en Vercel). Los scripts escriben en `backend/apps/core/management/commands/` y luego `manage.py sync_meta_stats` carga los datos en la base de datos configurada en `backend/.env` (SQLite local o Supabase).

---

## Fuentes

1. **`scrape_brawlplanet.py`** (Principal): Extrae datos Ranked (`Diamond I+`) desde `pl-results.json.gz` usando `curl-cffi` (sin navegador).
2. **`scrape_brawlify.py`** (Opcional): Extrae datos de `1000+` trofeos desde Brawlify usando Playwright + Chromium.
3. **`merge_sources.py`**: Mantiene separados los registros Ranked (`Diamond I+`) de BrawlPlanet sin sobrescribirlos con `1000+` de Brawlify, y recalcula los promedios globales.

> `sync_meta_stats` aplica por defecto una retención de **30 días** (`--retention-days 30`) para no acumular snapshots históricos innecesarios en Supabase.

---

## Requisitos e Instalación

- Python 3.11+
- `curl-cffi` (para `scrape_brawlplanet.py`)
- Dependencias de `scraper/requirements.txt` y `playwright install chromium` (solo si usas `scrape_brawlify.py`)

```bash
cd scraper/
../backend/.venv/bin/pip install -r requirements.txt
```

---

## Uso

### Pipeline completo recomendado (desde la raíz del repo)

```bash
./update_meta.sh
```

### Ejecución manual paso a paso

```bash
# 1. Extraer BrawlPlanet (usar --dry-run para validar 1 solo mapa)
cd scraper/
../backend/.venv/bin/python scrape_brawlplanet.py

# 2. (Opcional) Extraer Brawlify y fusionar fuentes
../backend/.venv/bin/python scrape_brawlify.py
../backend/.venv/bin/python merge_sources.py

# 3. Sincronizar con Django (SQLite o Supabase según backend/.env)
cd ../backend/
.venv/bin/python manage.py sync_meta_stats
```

---

## Archivos generados

| Archivo | Descripción |
| :--- | :--- |
| `../backend/apps/core/management/commands/maps_tiered_stats.json` | Estadísticas por mapa y brawler |
| `../backend/apps/core/management/commands/brawlers_global_stats.json` | Promedio global por brawler |

---

## Troubleshooting

- **Brawler no encontrado en DB:** Ejecutar primero `manage.py seed_catalog` para actualizar el catálogo desde la API.
- **Mapa devuelve 404 en BrawlPlanet:** El slug del mapa cambió o rotó fuera del pool Ranked; actualizar `RANKED_MAP_POOL` en `scrape_brawlplanet.py`.
- **Tabla vacía (0 brawlers):** Esperar 30s y reintentar (rate-limiting suave).
- **Cloudflare / timeout en `scrape_brawlify.py`:** Ejecutar con `--no-headless` para depurar visualmente.
