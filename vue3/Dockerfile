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

# --- Etapa 2: Servidor Nginx Endurecido (Non-Root sobre Alpine Oficial) ---
FROM alpine:3.23

RUN (addgroup -g 101 -S nginx || true) && \
    (adduser -S -D -H -u 101 -h /var/cache/nginx -s /sbin/nologin -G nginx nginx || true) && \
    apk update && \
    apk upgrade --no-cache && \
    apk add --no-cache nginx gettext-envsubst && \
    rm -f /etc/nginx/http.d/default.conf && \
    rm -rf /var/cache/apk/*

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

# Entrypoint compatible con rootfs read_only + tmpfs y ejecución non-root (101:101)
RUN printf '%s\n' \
        '#!/bin/sh' \
        'set -e' \
        'if [ "${1:-}" = "nginx" ]; then' \
        '    . /docker-entrypoint.d/15-rosgrid-csp.envsh' \
        '    envsubst '\''${ROSGRID_CSP_CONNECT_SRC} ${ROSGRID_NGINX_TRUSTED_PROXIES_BLOCK}'\'' < /etc/nginx/templates/default.conf.template > /etc/nginx/conf.d/default.conf' \
        'fi' \
        'exec "$@"' \
        > /usr/local/bin/docker-entrypoint.sh && \
    chmod +x /docker-entrypoint.d/15-rosgrid-csp.envsh /usr/local/bin/docker-entrypoint.sh && \
    chmod -R a+rX /usr/share/nginx/html /etc/nginx/templates /etc/nginx/snippets && \
    mkdir -p /etc/nginx/conf.d /var/cache/nginx /var/log/nginx /var/run /run/nginx /var/lib/nginx/tmp && \
    . /docker-entrypoint.d/15-rosgrid-csp.envsh && \
    envsubst '${ROSGRID_CSP_CONNECT_SRC} ${ROSGRID_NGINX_TRUSTED_PROXIES_BLOCK}' < /etc/nginx/templates/default.conf.template > /etc/nginx/conf.d/default.conf && \
    nginx -t && \
    rm -rf /tmp/nginx_*_temp /tmp/nginx.pid && \
    chown -R 101:101 /etc/nginx/conf.d /var/cache/nginx /var/log/nginx /var/run /run/nginx /var/lib/nginx /usr/share/nginx/html

USER 101:101

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/"]

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["nginx", "-g", "daemon off;"]
