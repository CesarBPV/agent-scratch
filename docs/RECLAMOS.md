# Copiloto de reclamos por comisiones (proyecto final)

El cliente reclama un cobro desde la app de **Banco Demo** (marca ficticia). Un agente analiza el reclamo y propone
una decisión. Para eso usa tres fuentes: el tarifario vigente a la fecha del cobro, la evidencia del core (ledger
sintético en Cosmos) y las políticas (RAG en AI Search). Un analista decide en el backoffice. Si aprueba, el agente
ejecuta la devolución y el cliente ve la carta en su app.

```
App del cliente ─┐                          ┌─ Cosmos (team-06): reclamos, eventos, ledger, evaluaciones
Backoffice ──────┼─► BFF :8300 ──► cola ──► worker ──► agente :8000 ──► Foundry · AI Search · MCP
                 │    (Azurite)              │  (análisis, devolución, asistente)
                 │                           ├─ barrido de atascados · evaluaciones · programador
                 └──────────────── App Insights (trazas, tokens, latencia)
```

## Qué decide quién

- **Reglas (deterministas):** calculan el monto a devolver con el tarifario (`infrastructure/tariff/fees.json`). Detectan cobros duplicados, exoneraciones, montos distintos al tarifario, servicios no solicitados, ITF y plazos.
- **Modelo:** contrasta el motivo del cliente con la evidencia y las políticas (búsqueda `as_of` = fecha del cobro), explica su razonamiento y redacta la carta. Nunca calcula el monto.
- **Conciliación:** si las reglas y el modelo no coinciden, el reclamo se escala. Si el guardrail de entrada marca el texto, también se escala, sin llamar al modelo. El guardrail de salida revisa la carta.
- **Analista:** aprueba (con el monto editable), rechaza o escala. Cada decisión queda registrada, con su acuerdo o desacuerdo con la IA.

## Correr todo local

Los pasos completos (requisitos, `.env`, seed, los cinco procesos, URLs, tareas frecuentes y problemas comunes) están en
[CORRER-LOCAL.md](CORRER-LOCAL.md).

## Recorrido de demo

1. `/app`: entra como un cliente (es una simulación, no hay contraseñas), abre **Comisiones**, reclama un cobro y sigue el estado en **Reclamos**.
2. `/backoffice`: el reclamo aparece en **Por revisar** con la recomendación, los hallazgos, las fuentes y la carta en borrador. Aprueba, rechaza o escala.
3. Vuelve a la app: el reclamo muestra la respuesta y, si procede, el abono.
4. **Simular reclamos** encola varios casos de prueba de golpe, para ver la cola, el throughput y los KPIs.
5. **Técnico → Evaluaciones**: corre una evaluación offline (35 casos etiquetados) u online (contra lo que decidieron los analistas) o prográmalas a diario.
6. **Técnico → Análisis** abre la traza de un análisis: los pasos del agente desde Cosmos (al instante) y los spans de App Insights (con 1 a 5 minutos de retraso).
7. **Asistente**: consultas sobre políticas y reclamos, en modo solo lectura.

## Datos

Todo es sintético: 18 clientes y 38 comisiones (`dev/claims/scenarios.py`). Los casos etiquetados están en
`evals/claims/fees.jsonl`; `uv run python dev/claims/scenarios.py --check` verifica que las reglas los resuelven. Cosmos
usa un único contenedor (`team-06`, pk `/userId`) y distingue los documentos por el campo `type`.

## Siguiente paso: el agente en ACA

El worker y el BFF ya llaman al agente por HTTP (`OPS_AGENT_URL`). Para usar el agente desplegado, apunta
`OPS_AGENT_URL` a la URL de la Container App y `OPS_AGENT_SCOPE` al scope de Entra. Antes, Terraform debe definir
`CLAIMS_ENABLED`, `COSMOS_*` y el rol de datos de Cosmos para la identidad de la app.
