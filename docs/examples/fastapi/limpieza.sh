#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Plantilla de limpieza no-root para el ecosistema Backend FastAPI (equivalente por stack a scripts/limpieza.sh)

LC_ALL=C
set -euo pipefail

echo "Iniciando limpieza del entorno QA de FastAPI (Regla Cero / No-Root)..."

rm -f .coverage .coverage.* zap-report.html zap.yaml chaos-report.html profile.svg ./*.log
rm -rf .mypy_cache .pytest_cache .ruff_cache .tox .uv .venv venv dist htmlcov mutants .mutmut-cache target test/target prometheus_data

# Preservar GRAPH_REPORT.md, graph.json y graph.html en graphify-out/
rm -rf graphify-out/cache graphify-out/[0-9][0-9][0-9][0-9]-* 2>/dev/null || true
rm -f graphify-out/.graphify_* graphify-out/.cloud-cta-shown 2>/dev/null || true

find tests src -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
find tests src -type f -name "*.py[cod]" -delete 2>/dev/null || true

DOWN_FLAGS=(down --remove-orphans)
if [[ "${1:-}" == "--deep" || "${1:-}" == "--all" ]]; then
  DOWN_FLAGS+=(-v)
fi
docker compose -f docker-compose.qa.yml "${DOWN_FLAGS[@]}" 2>/dev/null || true
docker compose -f docker-compose.qa.yml --profile chaos "${DOWN_FLAGS[@]}" 2>/dev/null || true

echo "Limpieza de caché, reportes y contenedores del entorno FastAPI finalizada."
exit 0
