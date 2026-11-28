#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON_BIN="${PYTHON_BIN:-$SCRIPT_DIR/backend/.venv/bin/python}"

echo "============================================================"
echo "Starting Brawl Stats Meta Synchronization Pipeline"
echo "============================================================"

# Step 1: Run seed_catalog to update the list of brawlers and maps
echo -e "\n[Step 1] Seeding/updating catalog from official API..."
cd "$SCRIPT_DIR/backend"
"$PYTHON_BIN" manage.py seed_catalog

# Step 2: Run the scrapers and merge the results
echo -e "\n[Step 2.1] Scraping competitive stats from BrawlPlanet..."
cd "$SCRIPT_DIR/scraper"
"$PYTHON_BIN" scrape_brawlplanet.py

if [ "${INCLUDE_BRAWLIFY:-0}" = "1" ]; then
  echo -e "\n[Step 2.2] Scraping 1000+ stats from Brawlify..."
  "$PYTHON_BIN" scrape_brawlify.py
fi

echo -e "\n[Step 2.3] Merging stats..."
"$PYTHON_BIN" merge_sources.py

# Step 3: Sync the stats into the Django database
echo -e "\n[Step 3] Syncing meta stats to Django database..."
cd "$SCRIPT_DIR/backend"
"$PYTHON_BIN" manage.py sync_meta_stats

echo -e "\n============================================================"
echo "Pipeline Synchronization Completed Successfully!"
echo "============================================================"
