#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""Smoke Test de Arranque Estricto de Producción (--no-dev).

Verifica que el Backend de RoSGrid pueda inicializarse y resolver todas sus
importaciones y endpoints de salud en un entorno limpio de producción sin
dependencias de desarrollo instaladas.
"""

import asyncio
import importlib
import importlib.util
import os
import pkgutil
import sys
from pathlib import Path

# Asegurar acceso al entorno virtual /app/.venv si existe
py_ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
venv_site = Path(f"/app/.venv/lib/{py_ver}/site-packages")
if not venv_site.exists():
    candidates = sorted(Path("/app/.venv/lib").glob("python*/site-packages"))
    if candidates:
        venv_site = candidates[-1]
if venv_site.exists() and str(venv_site) not in sys.path:
    sys.path.insert(0, str(venv_site))


def verificar_ausencia_paquetes_dev() -> None:
    """Verifica que paquetes exclusivos de desarrollo no estén instalados en el entorno productivo."""
    dev_packages = [
        "pytest",
        "pytest_asyncio",
        "pytest_cov",
        "pytest_mock",
        "hypothesis",
        "freezegun",
        "radon",
        "ruff",
        "mypy",
        "bandit",
        "mutmut",
        "locust",
        "schemathesis",
        "pip_audit",
        "tox",
    ]
    detectados = [pkg for pkg in dev_packages if importlib.util.find_spec(pkg) is not None]
    if detectados:
        print(
            f"❌ Paquetes de desarrollo detectados en entorno productivo (--no-dev violado): {detectados}",
            file=sys.stderr,
        )
        sys.exit(1)
    print("✔ Verificado: Ningún paquete de desarrollo instalado en el entorno.")


def verificar_importaciones_productivas() -> None:
    """Importa recursivamente todos los submódulos de src/ para detectar ModuleNotFoundError."""
    src_dir = Path("/app/src")
    if not src_dir.exists():
        src_dir = Path(__file__).resolve().parent.parent / "src"

    assert src_dir.exists(), f"No se encontró el directorio src en {src_dir}"

    modulos_importados = 0
    # Añadir directorio raíz al path si es necesario
    app_root = str(src_dir.parent)
    if app_root not in sys.path:
        sys.path.insert(0, app_root)

    for _, module_name, _is_pkg in pkgutil.walk_packages([str(src_dir)], prefix="src."):
        try:
            importlib.import_module(module_name)
            modulos_importados += 1
        except Exception as exc:
            print(f"❌ Error al importar módulo de producción '{module_name}': {exc}", file=sys.stderr)
            sys.exit(1)

    print(f"✔ Verificado: {modulos_importados} módulos de producción importados sin errores.")


async def verificar_instancia_produccion() -> None:
    """Instancia la aplicación FastAPI en modo producción y prueba el endpoint /health."""
    os.environ["ROSGRID_ENV"] = "production"

    from fastapi import Response

    from src.core.config import settings
    from src.main import create_app, health_check

    prev_env = settings.ROSGRID_ENV
    settings.ROSGRID_ENV = "production"
    try:
        app = create_app()
    finally:
        settings.ROSGRID_ENV = prev_env

    # Verificar ocultamiento estricto de documentación en producción (Hardening Trivy / Swagger)
    assert app.docs_url is None, "docs_url debe ser None en producción"
    assert app.redoc_url is None, "redoc_url debe ser None en producción"
    assert app.openapi_url is None, "openapi_url debe ser None en producción"
    print("✔ Verificado: Swagger (/docs), ReDoc (/redoc) y OpenAPI (/openapi.json) desactivados en producción.")

    # Ejecutar health_check in-process
    response = Response()
    res = await health_check(response)
    assert res.get("status") == "healthy", (
        f"El estado de health_check debe ser 'healthy', obtenido: {res.get('status')!r}"
    )
    assert res["service"] == "rosgrid-api", "El servicio reportado debe ser 'rosgrid-api'"
    print(f"✔ Verificado: Health check in-process ejecutado exitosamente -> {res}")


def main() -> None:
    print("==============================================================================")
    print("  🔍 Smoke Test de Arranque Estricto de Producción (--no-dev) — RoSGrid      ")
    print("==============================================================================")
    verificar_ausencia_paquetes_dev()
    verificar_importaciones_productivas()
    asyncio.run(verificar_instancia_produccion())
    print("==============================================================================")
    print("  🎉 ¡Certificación de Arranque de Producción superada exitosamente!         ")
    print("==============================================================================")


if __name__ == "__main__":
    main()
