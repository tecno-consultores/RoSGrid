# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

# --- Etapa 1: Compilación de la SPA Vue 3 + TypeScript ---
FROM sinfallas/base-node-ionic:26 AS builder

WORKDIR /app

ENV HOME=/tmp pnpm_config_store_dir=/tmp/.pnpm-store

COPY --chown=10001:10001 package.json pnpm-lock.yaml pnpm-workspace.yaml .npmrc ./
RUN pnpm install --frozen-lockfile

COPY --chown=10001:10001 . .
RUN pnpm run build

# --- Etapa 2: Servidor Nginx Endurecido (Non-Root) ---
FROM nginx:1.27-alpine

RUN apk upgrade --no-cache

ARG BUILD_DATE="unknown"
LABEL org.opencontainers.image.title="RoSGrid Frontend UI" \
      org.opencontainers.image.description="Consola WebFig Multi-Tenant y Wallboard NOC para MikroTik RouterOS v7+" \
      org.opencontainers.image.authors="Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)" \
      org.opencontainers.image.licenses="GPL-3.0-only" \
      org.opencontainers.image.created="${BUILD_DATE}"

COPY nginx/default.conf /etc/nginx/conf.d/default.conf
COPY nginx/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY --from=builder /app/dist /usr/share/nginx/html

# Ajustar permisos para ejecución sin root (Cumplimiento Trivy DS002 / contenido estático solo lectura)
RUN chmod -R a+rX /usr/share/nginx/html /etc/nginx/conf.d /etc/nginx/snippets && \
    mkdir -p /var/cache/nginx /var/log/nginx && \
    chown -R nginx:nginx /var/cache/nginx /var/log/nginx && \
    touch /var/run/nginx.pid && \
    chown -R nginx:nginx /var/run/nginx.pid

USER 101:101

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/"]

CMD ["nginx", "-g", "daemon off;"]
