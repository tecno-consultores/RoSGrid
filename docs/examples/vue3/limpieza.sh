#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Plantilla de limpieza no-root para el ecosistema Frontend Vue 3 (equivalente por stack a scripts/limpieza.sh)

LC_ALL=C
set -euo pipefail

echo "Iniciando limpieza del entorno QA de Vue 3 (Regla Cero / No-Root)..."

rm -rf dist .vite coverage .stryker-tmp test-results playwright-report blob-report target test/target .lighthouseci lhci-reports .lhcache reports .eslintcache prometheus_data
rm -f ./*.tsbuildinfo ./*.html ./*.log

# Preservar GRAPH_REPORT.md, graph.json y graph.html en graphify-out/
rm -rf graphify-out/cache graphify-out/[0-9][0-9][0-9][0-9]-* 2>/dev/null || true
rm -f graphify-out/.graphify_* graphify-out/.cloud-cta-shown 2>/dev/null || true

DOWN_FLAGS=(down --remove-orphans)
if [[ "${1:-}" == "--deep" || "${1:-}" == "--all" ]]; then
  DOWN_FLAGS+=(-v)
fi
docker compose -f docker-compose.qa.yml "${DOWN_FLAGS[@]}" 2>/dev/null || true
docker compose -f docker-compose.qa.yml --profile observability "${DOWN_FLAGS[@]}" 2>/dev/null || true

echo "Limpieza de caché, reportes y contenedores del entorno Vue 3 finalizada."
exit 0
