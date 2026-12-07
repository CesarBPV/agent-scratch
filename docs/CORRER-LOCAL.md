# Correr todo en local

Guía para levantar el sistema de reclamos completo en tu máquina: el agente, la cola, el worker, el backoffice y la app
del cliente. Todo corre local con tu `az login`. Los recursos de Azure (Foundry, AI Search, Cosmos y App Insights) son
los del equipo.

## Qué se levanta

| # | Proceso | Comando | Puerto | Para qué |
|---|---------|---------|--------|----------|
| 1 | Cola (Azurite) | `npx azurite …` o `docker compose …` | 10001 | La cola de reclamos y la de evaluaciones |
| 2 | Agente | `uv run uvicorn …` | 8000 | Analiza reclamos, ejecuta devoluciones, responde al asistente |
| 3 | Worker | `uv run claims-worker` | — | Toma reclamos de la cola, reencola los atascados, corre y programa evaluaciones |
| 4 | Backoffice + app | `uv run claims-bff` | 8300 | La API de los dos frontends; sirve `web/dist` |
| 5 | Frontend en desarrollo (opcional) | `npm run dev` | 5173 | Recarga en caliente; reemplaza a `web/dist` mientras desarrollas |

```
App del cliente ─┐                          ┌─ Cosmos (team-06): reclamos, eventos, ledger, evaluaciones
Backoffice ──────┼─► :8300 ──► cola :10001 ──► worker ──► agente :8000 ──► Foundry · AI Search · MCP
                 └──────────────────────── App Insights (trazas, consumo)
```

## 1. Requisitos

| Herramienta | Versión | Verificar |
|-------------|---------|-----------|
| Python (vía uv) | 3.12 | `uv --version` (uv instala el Python que haga falta) |
| uv | 0.5 o más | `uv --version` |
| Node.js | 20 o más | `node -v` |
| Azure CLI | 2.60 o más | `az version` |
| Docker | opcional | Solo si prefieres Azurite en contenedor; si no, se usa `npx` |

Tu usuario de Azure debe tener acceso a los recursos del equipo (`rg-team-06`): leer y escribir en Cosmos, buscar en
AI Search, usar los deployments de Foundry y consultar App Insights.

## 2. Preparación (una sola vez)

### 2.1 Sesión de Azure

```bash
az login
az account show --query "{suscripcion:name, usuario:user.name}" -o table   # confirma la suscripción del curso
```

### 2.2 Dependencias

```bash
uv sync                       # dependencias de Python (crea .venv)
(cd web && npm install)       # dependencias del frontend
```

### 2.3 Archivo `.env`

```bash
cp .env.example .env          # si todavía no lo tienes
```

Completa los valores de tu ficha del equipo. Para los reclamos, estas variables son imprescindibles:

| Variable | Valor |
|----------|-------|
| `DOMAIN` | `fees` |
| `FOUNDRY_ENDPOINT`, `FOUNDRY_AUTH_PROVIDER=entra_id` | El Foundry del curso |
| `KNOWLEDGE_BASE=azure_search`, `SEARCH_ENDPOINT`, `SEARCH_INDEX` | El índice del equipo (`idx-team-06`) |
| `COSMOS_ENDPOINT`, `COSMOS_DATABASE`, `COSMOS_CONTAINER` | `workshop` / `team-06` |
| `MCP_URL`, `MCP_SCOPE` | El MCP compartido (para las devoluciones de los clientes que existen allí) |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | Opcional: sin ella el agente no envía trazas |

Y la sección de los servicios locales (ya está en `.env.example`):

```bash
OPS_AGENT_URL=http://127.0.0.1:8000
OPS_QUEUE_CONNECTION_STRING=UseDevelopmentStorage=true
OPS_APPINSIGHTS_RESOURCE_ID=<resource id de appi-team-06>
# opcional: el costo estimado por caso en los KPIs (US$ por millón de tokens del deployment)
# OPS_PRICE_INPUT_PER_MILLION=0.25
# OPS_PRICE_OUTPUT_PER_MILLION=2.0
```

Para obtener el resource id de App Insights:

```bash
az monitor app-insights component show --app appi-team-06 -g rg-team-06 --query id -o tsv
```

> `.env` no se versiona. Nunca lo subas al repositorio.

### 2.4 Datos de la demo en Cosmos

```bash
uv run python dev/claims/scenarios.py --check     # las reglas resuelven 34 de los 35 casos; el otro depende del modelo
uv run python dev/claims/seed.py                  # carga 18 clientes y 38 comisiones ficticias en Cosmos
```

Debe terminar con `Ledger en workshop/team-06: 18 clientes, 38 comisiones.` El seed es idempotente y no toca las
conversaciones del chat.

### 2.5 Construir el frontend

```bash
(cd web && npm run build)     # genera web/dist, que sirve el backoffice en :8300
```

### 2.6 Verificar

```bash
uv run pytest -q              # 322 pruebas, sin llamar a Azure
(cd web && npm run typecheck)
```

## 3. Levantar (cada vez)

Una terminal por proceso, desde la raíz del repo y en este orden.

**Terminal 1: la cola**

```bash
npx azurite --silent --location .azurite --queuePort 10001 --blobPort 10000 --tablePort 10002
# o, con Docker:
docker compose -f devops/compose.claims.yaml up -d
```

**Terminal 2: el agente**

```bash
uv run uvicorn agent.infrastructure.bootstrap:create_app --factory --host 127.0.0.1 --port 8000
```

Tarda entre 30 y 60 segundos en arrancar: se conecta a Foundry, AI Search, el MCP y Cosmos. Está listo cuando aparece
`Application startup complete`. Para comprobarlo:

```bash
curl -s http://127.0.0.1:8000/version
# {"version":"local","domain":"fees","chat_model":"gpt-5-nano","claims_model":"gpt-5-mini"}
```

**Terminal 3: el worker**

```bash
uv run claims-worker                  # todo: reclamos, barrido, evaluaciones y programador
uv run claims-worker --no-scheduler   # sin evaluaciones programadas (las manuales sí corren)
uv run claims-worker --no-evals       # sin ninguna evaluación
```

Debe mostrar `reclamos: iniciado`, `barrido: iniciado`, `evaluaciones: iniciado` y `programador: iniciado`.

**Terminal 4: el backoffice y la app**

```bash
uv run claims-bff
```

Para comprobarlo:

```bash
curl -s http://127.0.0.1:8300/api/bo/agent     # "reachable": true
```

**Terminal 5 (opcional): el frontend en modo desarrollo**

```bash
cd web && npm run dev          # http://localhost:5173, con proxy de /api a :8300
```

## 4. Abrir

| Qué | URL |
|-----|-----|
| Inicio | http://127.0.0.1:8300 |
| App del cliente | http://127.0.0.1:8300/app |
| App del cliente como un cliente concreto | http://127.0.0.1:8300/app?cliente=CUS-2001 |
| Backoffice | http://127.0.0.1:8300/backoffice |
| Vista técnica | http://127.0.0.1:8300/backoffice/tecnico |
| Documentos | http://127.0.0.1:8300/backoffice/documentos |
| API del agente (Swagger) | http://127.0.0.1:8000/docs |

## 5. Recorrido de demo

1. **App del cliente:** entra como Rosa (`CUS-2001`). En **Comisiones**, reclama el *Retiro en cajero de otro banco* del
   12 de noviembre con el motivo "Me cobraron dos veces". En **Reclamos** verás el estado avanzar.
2. **Backoffice → Bandeja:** en unos 10 segundos el reclamo aparece en *Por revisar*, con la recomendación (devolver
   S/ 7.50, cobro duplicado), las fuentes y la carta en borrador. Apruébalo.
3. **App del cliente:** el reclamo dice *Resuelto: te devolvimos el monto* y muestra la carta.
4. **Simular reclamos** (en la bandeja) encola 8 casos de prueba de una vez, para ver la cola y los KPIs en movimiento.
5. **Técnico → Evaluaciones:** corre la evaluación offline (35 casos, unos 4 minutos) o la online (los reclamos ya
   revisados). También puedes programarlas a diario.
6. **Técnico → Análisis del agente:** abre cualquier análisis para ver sus pasos y los spans de App Insights (llegan con
   1 a 5 minutos de retraso).
7. **Documentos:** busca "transferencia interbancaria inmediata" con y sin la fecha *Vigente al 01/06/2024*. Con la
   fecha aparece el tarifario 2024 y sin ella el vigente.
8. **Asistente:** pregunta, por ejemplo, "¿Cuándo se exonera la membresía de una tarjeta Oro?".

## 6. Tareas frecuentes

**Empezar la demo desde cero** (borra reclamos, eventos y evaluaciones; el ledger se vuelve a cargar):

```bash
uv run python dev/claims/seed.py --reset-claims
```

**Restaurar el ledger antes de una evaluación offline.** Las devoluciones aprobadas en la demo marcan comisiones como
devueltas, y la evaluación offline lee ese mismo ledger. Una comisión ya devuelta aparecería como regresión. Para
restaurar el ledger sin borrar los reclamos:

```bash
uv run python dev/claims/seed.py
```

**Correr una evaluación desde la terminal:**

```bash
curl -s -X POST http://127.0.0.1:8300/api/bo/evals -H 'Content-Type: application/json' -d '{"kind":"offline"}'
curl -s http://127.0.0.1:8300/api/bo/evals | python3 -m json.tool | head -40
```

**Reclamar desde la terminal** (lo mismo que hace la app):

```bash
curl -s -X POST http://127.0.0.1:8300/api/app/claims -H 'Content-Type: application/json' \
  -d '{"customer_id":"CUS-2001","fee_id":"FEE-7002","reason":"Me cobraron dos veces el mismo retiro."}'
```

**Después de cambiar código:**

| Cambiaste | Reinicia |
|-----------|----------|
| `src/agent/**` (análisis, reglas, prompts) | El agente (terminal 2). Si tocaste `ops/`, también el worker y el backoffice |
| `src/agent/infrastructure/ops/**` | El worker y el backoffice (terminales 3 y 4) |
| `web/src/**` | Nada con `npm run dev`; si usas :8300, corre `npm run build` y recarga el navegador |
| `.env` | Todo lo que lea esa variable |

## 7. Apagar

`Ctrl+C` en cada terminal. Para matar todo de una vez:

```bash
kill $(lsof -ti tcp:8000,8300,10000,10001,10002 -sTCP:LISTEN) 2>/dev/null; pkill -f claims-worker
docker compose -f devops/compose.claims.yaml down     # si usaste Docker
```

Los datos de Azurite quedan en `.azurite/`. Borrar esa carpeta vacía las colas; los reclamos siguen en Cosmos.

## 8. Problemas comunes

| Síntoma | Causa | Qué hacer |
|---------|-------|-----------|
| `Cannot connect to the Docker daemon` | Docker no está corriendo | Usa `npx azurite …` (terminal 1) |
| El worker repite `Connection refused … 10001` | La cola no está levantada | Levanta Azurite antes que el worker |
| La bandeja no recibe reclamos y el worker dice `agente HTTP 502` o `timeout` | El agente no arrancó o se cayó | Revisa la terminal 2; `curl :8000/version` |
| `DefaultAzureCredential failed` / `ClientAuthenticationError` | Sesión de Azure vencida | `az login` y reinicia los procesos |
| Cosmos `403 Forbidden` | Tu usuario no tiene rol de datos en Cosmos | Pide el rol al equipo de plataforma |
| `address already in use` | Quedó un proceso anterior | `lsof -ti tcp:8300 \| xargs kill` (o el puerto que sea) |
| Al arrancar el worker se corren dos evaluaciones | El programador no tiene una corrida de hoy y ya pasó la hora | Es esperado. Usa `--no-scheduler` o cambia la hora en *Técnico → Evaluaciones* |
| En *Técnico* aparece "App Insights todavía no tiene la traza" | La telemetría tarda de 1 a 5 minutos | Espera y pulsa *Consultar App Insights* |
| En *Técnico* aparece "Falta OPS_APPINSIGHTS_RESOURCE_ID" | Falta la variable | Paso 2.3 |
| La evaluación offline marca una regresión que no esperabas | Ese caso se aprobó y devolvió en la demo | `uv run python dev/claims/seed.py` y vuelve a correrla |
| Un reclamo queda en *Falló el análisis* | El agente falló 3 veces seguidas | Mira el error en el expediente; *Reintentar análisis* |
| :8300 muestra "Not Found" en la raíz | No existe `web/dist` | `(cd web && npm run build)` |

## 9. Variables de referencia

Todas tienen un valor por defecto. Solo hace falta definir las que cambies.

| Variable | Por defecto | Qué hace |
|----------|-------------|----------|
| `CLAIMS_ENABLED` | `true` | Expone los endpoints de reclamos en el agente |
| `CLAIMS_DEPLOYMENT` | `gpt-5-mini` | El modelo que analiza los reclamos |
| `CLAIMS_TOP_K` | `5` | Fragmentos de política que recibe el análisis |
| `OPS_AGENT_URL` | `http://127.0.0.1:8000` | Dónde está el agente (local o ACA) |
| `OPS_AGENT_SCOPE` | vacío | Scope de Entra para llamar al agente en ACA |
| `OPS_QUEUE_CONNECTION_STRING` | `UseDevelopmentStorage=true` | Azurite; con una Storage Account real, su connection string |
| `OPS_WORKER_CONCURRENCY` | `2` | Reclamos que se analizan a la vez |
| `OPS_VISIBILITY_TIMEOUT_S` | `300` | Tras este tiempo, un mensaje no confirmado reaparece en la cola |
| `OPS_MAX_DEQUEUE` | `3` | Intentos antes de descartar un mensaje |
| `OPS_SWEEP_INTERVAL_S` | `60` | Cada cuánto se buscan reclamos atascados |
| `OPS_STUCK_AFTER_S` | `600` | Cuánto tiempo sin avanzar hace que un reclamo se considere atascado |
| `OPS_EVAL_CONCURRENCY` | `2` | Casos de evaluación en paralelo |
| `OPS_SCHEDULER_INTERVAL_S` | `60` | Cada cuánto revisa el programador si toca una evaluación |
| `OPS_APPINSIGHTS_RESOURCE_ID` | vacío | Habilita las vistas de App Insights |
| `OPS_PRICE_INPUT_PER_MILLION` / `OPS_PRICE_OUTPUT_PER_MILLION` | `0` | Costo estimado en los KPIs; `0` lo oculta |
| `OPS_BFF_HOST` / `OPS_BFF_PORT` | `127.0.0.1` / `8300` | Dónde escucha el backoffice |

## 10. Siguiente paso: el agente en ACA

El worker y el backoffice ya llaman al agente por HTTP. Para usar el agente desplegado en vez del local, basta con
cambiar dos variables y omitir la terminal 2:

```bash
OPS_AGENT_URL=https://<container app del agente>
OPS_AGENT_SCOPE=api://<app del agente>/.default
```

Antes, la imagen desplegada necesita `CLAIMS_*` y `COSMOS_*` en Terraform y el rol de datos de Cosmos para la
identidad de la app. Detalles en [RECLAMOS.md](RECLAMOS.md) y [devops/DESPLIEGUE.md](../devops/DESPLIEGUE.md).
