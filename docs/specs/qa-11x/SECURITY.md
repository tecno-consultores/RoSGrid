# Política de Seguridad en Entornos QA 11X (RoSGrid)

En **Tecno Consultores**, la seguridad de la infraestructura y del código de **RoSGrid** es la máxima prioridad. Este anexo normativo complementa a [`SECURITY.md`](../../../SECURITY.md) detallando las reglas de seguridad específicas para los orquestadores de pruebas QA en contenedores efímeros (**Regla Cero**).

---

## 🛡️ Versiones Soportadas

Las actualizaciones de seguridad de **RoSGrid** y sus entornos QA 11X se mantienen activas en la rama principal (`main`) y la línea vigente (`1.4.1`).

| Versión | Soportada |
| ------- | --------- |
| `main` (`1.4.x`) | ✅ Sí |
| `< 1.0` | ❌ No |

---

## 🔒 Mejores Prácticas y Hardening en QA 11X (Obligatorio)

Todo entorno de desarrollo y pruebas de RoSGrid debe acatar estas normas de seguridad:

### 1. Manejo Estricto de Secretos (`.env`)
* **Prohibición de Commits:** Jamás se debe hacer commit de un archivo `.env` o `.env.*` (ej. `.env.test`, `.env.local`). El archivo `.gitignore` raíz bloquea cualquier archivo de secretos reales.
* **Plantillas Seguras:** Utiliza siempre `.env.example` con marcadores ficticios (nunca valores reales).
* **Inyección en CI/CD:** En GitHub Actions (`.github/workflows/00-iac-audit.yml`, `01-backend-qa.yml`, `02-frontend-qa.yml`), los secretos de prueba se generan efímeramente en memoria y nunca se persisten secretos productivos en disco.

### 2. Aislamiento de Volúmenes de Docker (Bind Mounts)
Los orquestadores `fastapi/docker-compose.qa.yml`, `vue3/docker-compose.qa.yml` y `docker-compose.e2e.yml` usan volúmenes montados exclusivamente sobre el directorio de trabajo del proyecto (`./fastapi:/app`, `./vue3:/app`).
* **Ejecución No-Root (`QA_UID:QA_GID`):** Todos los servicios QA (`qa-backend`, `qa-vue3`, `ui-e2e`, `zap`) corren con el `UID:GID` del usuario anfitrión (`${QA_UID:-1000}:${QA_GID:-1000}`) y `no-new-privileges:true` + `cap_drop: [ALL]`, evitando creación de artefactos `root:root`.
* **Restricción de Montaje:** Está prohibido montar `/etc`, `/` o rutas sensibles del host dentro de contenedores QA.

### 3. Permisos Extendidos del Kernel (`--profile chaos`)
* En producción (`docker-compose.yml`, `docker-compose.prod.yml`, `docker-compose.prod.local.yml`) quedan estrictamente prohibidos `SYS_PTRACE`, `privileged: true` o montajes del socket Docker.
* Únicamente bajo el perfil aislado `--profile chaos` en `fastapi/docker-compose.qa.yml` se permite que `pumba` acceda al socket Docker `:ro` para inyectar latencia/jitter de red en contenedores de prueba efímeros.

### 4. Contención de Agentes de IA
* **Sandboxing:** Ningún agente de IA recibe credenciales reales de producción ni acceso al host. Toda verificación se ejecuta en contenedores efímeros `--network none` o redes internas de Docker Compose.
* **Aislamiento de Red (Mocking):** Las pruebas unitarias (`*.unit.py` y `*.unit.ts`) interceptan toda llamada de red externa con `pytest-mock` / `vi.mock`.

### 5. Auditoría de Infraestructura y Prevención de Fugas
* **Escaneo IaC Obligatorio:** Todo cambio en Dockerfiles, Compose o dependencias es auditado con **Trivy** mediante `./scripts/auditar-infra.sh` (`0` hallazgos `HIGH`/`CRITICAL`).
* **Barrera Pre-Commit (`lefthook.yml` y `scripts/instalar-hooks.sh`):** El hook `leaks-check` ejecuta `./scripts/verificar-secretos.sh` sobre los archivos en staging, bloqueando cualquier intento de commit con tokens o claves reales.

---

## 🐛 Alcance de las Vulnerabilidades a Reportar

1. **Fugas de Aislamiento (Container Escapes):** Fallos en los manifiestos QA o producción que permitan escapar del contenedor hacia el host.
2. **Evasión de Políticas (Bypasses):** Evasiones de cobertura mínima (`95%`), SAST (`Bandit`, `ESLint Security`), RLS en PostgreSQL 17 o Maker-Checker.
3. **Imágenes Base Comprometidas:** Vulnerabilidades críticas o compromiso en la cadena de suministro (`sinfallas/*`, `docs/sbom/rosgrid-sbom.cdx.json`).
4. **Inyección de Comandos en Scripts:** Fallos en `scripts/*.sh` o `.agents/scripts/*`.

---

## 📩 Cómo reportar una vulnerabilidad

Por favor, **NO** abras un *Issue* ni *Pull Request* público para reportar vulnerabilidades de seguridad. Envía el reporte a:
📧 **soporte@tecnoconsultores.net** (consulta también [`SECURITY.md`](../../../SECURITY.md) para el protocolo completo y SLA de 48 horas).
