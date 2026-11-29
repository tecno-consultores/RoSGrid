# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

# --- Etapa 1: Compilación de la SPA Vue 3 + TypeScript ---
FROM sinfallas/base-node-ionic:26 AS builder

WORKDIR /app

ARG VITE_API_BASE_URL=""
ENV HOME=/tmp \
    pnpm_config_store_dir=/tmp/.pnpm-store \
    VITE_API_BASE_URL=${VITE_API_BASE_URL}

COPY --chown=10001:10001 package.json pnpm-lock.yaml pnpm-workspace.yaml .npmrc ./
RUN pnpm install --frozen-lockfile

COPY --chown=10001:10001 . .
RUN pnpm run build

# --- Etapa 2: Servidor Nginx Endurecido (Non-Root) ---
FROM nginx:1.27-alpine

RUN apk upgrade --no-cache

ARG BUILD_DATE="unknown"
ARG VITE_API_BASE_URL=""
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}

LABEL org.opencontainers.image.title="RoSGrid Frontend UI" \
      org.opencontainers.image.description="Consola WebFig Multi-Tenant y Wallboard NOC para MikroTik RouterOS v7+" \
      org.opencontainers.image.authors="Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)" \
      org.opencontainers.image.licenses="GPL-3.0-only" \
      org.opencontainers.image.created="${BUILD_DATE}"

COPY nginx/nginx.conf /etc/nginx/nginx.conf
COPY nginx/templates/default.conf.template /etc/nginx/templates/default.conf.template
COPY nginx/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY nginx/15-rosgrid-csp.envsh /docker-entrypoint.d/15-rosgrid-csp.envsh
COPY --from=builder /app/dist /usr/share/nginx/html

# Ajustar permisos para ejecución sin root (101:101, envsubst en runtime con read_only+tmpfs) y validar nginx -t en build
RUN chmod +x /docker-entrypoint.d/15-rosgrid-csp.envsh && \
    chmod -R a+rX /usr/share/nginx/html /etc/nginx/templates /etc/nginx/snippets && \
    mkdir -p /etc/nginx/conf.d /var/cache/nginx /var/log/nginx /var/run && \
    chown -R 101:101 /etc/nginx/conf.d /var/cache/nginx /var/log/nginx /var/run && \
    . /docker-entrypoint.d/15-rosgrid-csp.envsh && \
    envsubst '${ROSGRID_CSP_CONNECT_SRC}' < /etc/nginx/templates/default.conf.template > /etc/nginx/conf.d/default.conf && \
    chown 101:101 /etc/nginx/conf.d/default.conf && \
    nginx -t

USER 101:101

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/"]

CMD ["nginx", "-g", "daemon off;"]
