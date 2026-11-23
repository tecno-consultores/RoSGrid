# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
FROM sinfallas/base-python-uv:3.15

ARG BUILD_DATE="unknown"
LABEL org.opencontainers.image.title="RoSGrid Backend API & Workers" \
      org.opencontainers.image.description="Backend Multi-Tenant para Flotas MikroTik RouterOS v7+" \
      org.opencontainers.image.authors="Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)" \
      org.opencontainers.image.licenses="GPL-3.0-only" \
      org.opencontainers.image.created="${BUILD_DATE}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ROSGRID_IMAGE_PREBUILT=1 \
    PATH="/app/.venv/bin:${PATH}"

WORKDIR /app

# Crear usuario y grupo sin privilegios (Cumplimiento Trivy DS002) y actualizar paquetes base con parches CVE
USER root
RUN apt-get update && \
    apt-get upgrade -y --no-install-recommends && \
    rm -rf /var/lib/apt/lists/* && \
    if ! getent group 10001 >/dev/null; then groupadd -g 10001 rosgrid; fi && \
    if ! id -u 10001 >/dev/null 2>&1; then useradd -u 10001 -g 10001 -m -s /usr/sbin/nologin rosgrid; fi && \
    mkdir -p /var/lib/rosgrid/backups && \
    chown -R 10001:10001 /app /var/lib/rosgrid

# Copiar archivos de configuración y código fuente
COPY --chown=10001:10001 pyproject.toml uv.lock alembic.ini ./
COPY --chown=10001:10001 migrations ./migrations
COPY --chown=10001:10001 scripts ./scripts
COPY --chown=10001:10001 src ./src

# Sincronizar e instalar todas las dependencias de producción con uv respetando uv.lock
USER 10001:10001
RUN chmod +x /app/scripts/*.sh /app/scripts/*.py && \
    uv sync --frozen --no-dev --compile-bytecode

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD ["curl", "-fsS", "http://127.0.0.1:8000/health"]

ENTRYPOINT ["/usr/bin/env", "bash", "/app/scripts/entrypoint.sh"]
