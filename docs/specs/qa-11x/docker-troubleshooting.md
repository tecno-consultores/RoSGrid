# Solución de Problemas de Docker en RoSGrid (Troubleshooting)

Este documento centraliza los fallos más comunes al operar los orquestadores Docker de **RoSGrid** (`docker-compose.yml`, `docker-compose.e2e.yml`, `fastapi/docker-compose.qa.yml` y `vue3/docker-compose.qa.yml`).

---

## 1. Disco Lleno o Redes Bridge Agotadas

**Síntoma:**
Errores como `no space left on device` o `could not find an available, non-overlapping IPv4 address pool`.

**¿Por qué sucede?**
Imágenes huérfanas, redes de pruebas previas sin limpiar o cachés acumulados en volúmenes (`uv-cache`, `pnpm-store`, `rosgrid_uv_cache_dev`, `rosgrid_pnpm_store_dev`).

**Solución (sin `sudo`):**
```bash
./scripts/limpieza.sh
# Si necesitas apagar también volúmenes de pruebas y el stack local:
./scripts/limpieza.sh --deep
```

---

## 2. Permisos Denegados en Archivos Generados

**Síntoma:**
`Permission denied` al manipular artefactos o cachés tras ejecutar un contenedor.

**¿Por qué sucede?**
Contenedores que escribieron archivos como UID `0` en volúmenes montados o inicialización de caché.

**Solución:**
Ejecuta `./scripts/limpieza.sh`, que normaliza automáticamente la propiedad en `fastapi/`, `vue3/`, `scripts/` y `.agents/` al `$(id -u):$(id -g)` actual mediante un contenedor efímero `alpine:3.21`.

---

## 3. Conflicto de Puertos (`8085`, `8080`, `9090`, `5514`)

**Síntoma:**
`Bind for ... failed: port is already allocated` al iniciar `rosgrid-ui` (`8085:8080`), Prometheus QA (`9090`) o Syslog UDP (`5514`).

**Solución:**
Identifica el contenedor en conflicto y detén el stack QA previo antes de relanzar:
```bash
docker ps
./scripts/limpieza.sh
```

---

## 4. Salida Abrupta: "Exit Code 137" (OOM Killer)

**Síntoma:**
Un contenedor de Playwright, Karate o Pytest termina con `Exit Code 137`.

**¿Por qué sucede?**
Se excedió el `mem_limit` del contenedor o la memoria RAM disponible del host.

**Solución:**
* En Karate UI (`docker-compose.e2e.yml`), la ejecución ya está fijada a `parallel(1)` en `SequentialUiTest.java`.
* En Playwright (`vue3/playwright.config.ts`), reduce concurrencia con `--workers=1` si ejecutas en máquinas con poca RAM.
* Asegúrate de que `shm_size: 1gb` esté activo en `ui-e2e` / `chrome-sidecar`.

---

## 5. Errores de Permisos en Profilers (`SYS_PTRACE`)

**Síntoma:**
`py-spy` falla con errores de `ptrace(PTRACE_ATTACH)` o permisos denegados al perfilar `fastapi_api`.

**Solución:**
En `fastapi/docker-compose.qa.yml` (exclusivamente en QA), si vas a perfilar con `py-spy`, añade temporalmente `cap_add: [SYS_PTRACE]` en el servicio `api` QA sin trasladarlo jamás a `docker-compose.yml` ni `docker-compose.prod.yml`.

---

## 6. OWASP ZAP (`qa-dast`) falla al escribir `zap-report.html`

**Síntoma:**
`Permission Denied` al escribir el reporte DAST en `/zap/wrk/`.

**Solución:**
`fastapi/docker-compose.qa.yml` ejecuta `zap` con `user: "${QA_UID:-1000}:${QA_GID:-1000}"` y `HOME: /tmp` manteniendo `no-new-privileges:true` y `cap_drop: [ALL]`. Ejecuta `cd fastapi && make qa-dast` (que propaga `QA_UID`/`QA_GID` del host); si quedaron residuos previos, corre `./scripts/limpieza.sh`.

---

## 7. Pumba falla indicando "Cannot connect to the Docker daemon"

**Síntoma:**
Al lanzar `make qa-chaos` en `fastapi/`, el servicio `pumba` no alcanza el demonio Docker.

**Solución:**
Verifica que tu usuario pertenezca al grupo `docker` y que `/var/run/docker.sock` exista en el host Linux (o habilita la integración Docker socket si usas un entorno raíz/rootless).

---

## 8. Fallos de Dependencias en `vue3/` (`Zero-Trust .npmrc`)

**Síntoma:**
Error al instalar o ejecutar un paquete binario (`esbuild`, `playwright`) por bloqueo de scripts post-install.

**¿Por qué sucede?**
`vue3/.npmrc` configura `ignore-scripts=true` por seguridad de cadena de suministro.

**Solución:**
Usa la imagen base oficial `sinfallas/base-node-ionic:26` y `mcr.microsoft.com/playwright:v1.43.0-jammy` con `pnpm install --frozen-lockfile`; los binarios oficiales de QA ya vienen resueltos en el ecosistema aprobado y auditados con `pnpm audit --prod`.
