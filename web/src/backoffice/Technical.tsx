// La vista técnica: cómo se está comportando el agente. KPIs de operación (Cosmos), cada análisis con su consumo y su
// traza (Cosmos + App Insights), evaluaciones a pedido y programadas, y la telemetría agregada de App Insights.
import { useMemo, useState } from "react";
import { Link, NavLink, Route, Routes, useNavigate, useParams } from "react-router-dom";
import { ColumnChart, Tile, TimeChart } from "../charts/Charts";
import {
  api,
  ApiError,
  type AgentStatus,
  type AnalysisRow,
  type CaseEvent,
  type EvalResult,
  type EvalRun,
  type EvalSchedule,
  type Kpis,
  type Span,
  type Telemetry,
} from "../shared/api";
import { compact, dateTime, duration, money, number, percent, relative, shortDay, time, usePolling } from "../shared/format";
import { IconPlay, IconRefresh } from "../shared/icons";
import { RecBadge, useAnalyst } from "./BackOffice";
import { EVENT, FINDING, label, STATUS } from "./labels";

export function TechnicalPage() {
  const tabs = [
    { to: "/backoffice/tecnico", label: "KPIs", end: true },
    { to: "/backoffice/tecnico/analisis", label: "Análisis del agente" },
    { to: "/backoffice/tecnico/evaluaciones", label: "Evaluaciones" },
    { to: "/backoffice/tecnico/appinsights", label: "App Insights" },
  ];
  return (
    <>
      <div className="bo-head">
        <div>
          <h1>Vista técnica</h1>
          <p>Desempeño, consumo y calidad del agente de reclamos.</p>
        </div>
        <AgentInfo />
      </div>
      <nav className="tabs">
        {tabs.map((tab) => (
          <NavLink key={tab.to} to={tab.to} end={tab.end} className={({ isActive }) => (isActive ? "active" : "")}>{tab.label}</NavLink>
        ))}
      </nav>
      <Routes>
        <Route index element={<KpisTab />} />
        <Route path="analisis" element={<AnalysesTab />} />
        <Route path="evaluaciones" element={<EvalsTab />} />
        <Route path="evaluaciones/:runId" element={<EvalRunPage />} />
        <Route path="appinsights" element={<AppInsightsTab />} />
      </Routes>
    </>
  );
}

const SERIES = {
  received: { key: "received", label: "Recibidos", color: "var(--series-1)" },
  reviewed: { key: "reviewed", label: "Revisados", color: "var(--series-2)" },
  tokens: { key: "tokens", label: "Tokens", color: "var(--series-1)" },
  passRate: { key: "pass_rate", label: "Casos que pasan", color: "var(--series-1)" },
  agreement: { key: "analyst_agreement", label: "Acuerdo con el analista", color: "var(--series-1)" },
  inputTokens: { key: "input_tokens", label: "Entrada", color: "var(--series-1)" },
  outputTokens: { key: "output_tokens", label: "Salida", color: "var(--series-2)" },
  calls: { key: "calls", label: "Análisis", color: "var(--series-1)" },
};

// --- KPIs ------------------------------------------------------------------------------------------------------------

function KpisTab() {
  const { data, error } = usePolling(() => api.get<Kpis>("/api/bo/kpis"), 10_000);
  if (error && !data) return <div className="notice bad">{error}</div>;
  if (!data) return <div className="muted">Cargando…</div>;
  const { operations: ops, quality, efficiency } = data;
  return (
    <div className="grid" style={{ gap: 20 }}>
      <section>
        <h3 className="muted" style={{ margin: "0 0 10px", fontSize: 13, textTransform: "uppercase", letterSpacing: "0.05em" }}>Operación</h3>
        <div className="grid grid-4">
          <Tile label="Reclamos abiertos" value={number(ops.open)} note={`${ops.pending_review} por revisar · ${ops.escalated} escalados · ${ops.failed} fallidos`} />
          <Tile label="Recibidos en 24 h" value={number(ops.received_24h)} note={`En cola: ${data.queue.claims ?? "—"} · evaluaciones: ${data.queue.evals ?? "—"}`} />
          <Tile label="Cumplimiento del plazo" value={percent(ops.sla_compliance)} note={`${ops.overdue} vencidos · ${ops.due_in_3_business_days} vencen en 3 días hábiles`} />
          <Tile label="Devuelto a clientes" value={money(ops.refunded_amount)} note={`${ops.refunded_count} devoluciones`} />
          <Tile label="Hasta la recomendación" value={ops.avg_minutes_to_recommendation == null ? "—" : `${ops.avg_minutes_to_recommendation} min`} note="Promedio desde que se recibe" />
          <Tile label="Hasta la resolución" value={ops.avg_hours_to_resolution == null ? "—" : `${ops.avg_hours_to_resolution} h`} note="Promedio de los cerrados" />
          <Tile label="Cerrados" value={number(ops.closed)} note={`de ${ops.total} reclamos`} />
          <Tile label="Throughput" value={`${efficiency.analyzed_last_hour}/h`} note={`${efficiency.analyzed_24h} análisis en 24 h`} />
        </div>
      </section>
      <section>
        <h3 className="muted" style={{ margin: "0 0 10px", fontSize: 13, textTransform: "uppercase", letterSpacing: "0.05em" }}>Calidad</h3>
        <div className="grid grid-4">
          <Tile label="Acuerdo con el analista" value={percent(quality.analyst_agreement)} note={`${quality.reviewed} revisados`} />
          <Tile label="Monto editado" value={percent(quality.amount_edit_rate)} note="El analista cambió el monto propuesto" />
          <Tile label="Reglas = modelo" value={percent(quality.rules_llm_agreement)} note="Si no coinciden, se escala" />
          <Tile label="Escalamiento por IA" value={percent(quality.ai_escalation_rate)} note={`${quality.guardrail_blocks} por guardrail · confianza media ${percent(quality.avg_confidence)}`} />
        </div>
      </section>
      <section>
        <h3 className="muted" style={{ margin: "0 0 10px", fontSize: 13, textTransform: "uppercase", letterSpacing: "0.05em" }}>Consumo</h3>
        <div className="grid grid-4">
          <Tile label="Latencia p50 · p95" value={`${duration(efficiency.p50_analysis_ms)}`} note={`p95 ${duration(efficiency.p95_analysis_ms)}`} />
          <Tile label="Tokens por caso" value={efficiency.tokens_per_case == null ? "—" : compact(efficiency.tokens_per_case)} note={`${compact(efficiency.prompt_tokens)} entrada · ${compact(efficiency.completion_tokens)} salida`} />
          <Tile label="Costo estimado" value={efficiency.cost_total == null ? "—" : `US$ ${efficiency.cost_total.toFixed(4)}`} note={efficiency.cost_per_case == null ? "Configura OPS_PRICE_*_PER_MILLION" : `US$ ${efficiency.cost_per_case.toFixed(5)} por caso`} />
          <Tile label="Recomendaciones" value={number(efficiency.analyzed)} note={Object.entries(quality.recommendations).map(([key, value]) => `${value} ${key}`).join(" · ") || "—"} />
        </div>
      </section>
      <div className="grid grid-2">
        <TimeChart title="Reclamos por día" subtitle="Recibidos y revisados por un analista, últimos 14 días" rows={data.daily} xKey="day" xLabel={shortDay} series={[SERIES.received, SERIES.reviewed]} format={(value) => number(Math.round(value))} />
        <ColumnChart title="Tokens por día" subtitle="Entrada + salida de los análisis" rows={data.daily} xKey="day" xLabel={shortDay} series={[SERIES.tokens]} format={compact} />
      </div>
    </div>
  );
}

// --- análisis --------------------------------------------------------------------------------------------------------

function AnalysesTab() {
  const navigate = useNavigate();
  const { data } = usePolling(() => api.get<AnalysisRow[]>("/api/bo/analyses?limit=100"), 8_000);
  return (
    <div className="card" style={{ padding: 0 }}>
      <div className="table-wrap">
        <table className="data">
          <thead>
            <tr>
              <th>Reclamo</th><th>Analizado</th><th>Final</th><th>Reglas</th><th>Modelo</th><th className="right">Confianza</th>
              <th className="right">Total</th><th className="right">LLM</th><th className="right">Tokens</th><th>Versión</th><th>Estado</th>
            </tr>
          </thead>
          <tbody>
            {data?.length === 0 && <tr><td colSpan={11} className="muted" style={{ textAlign: "center", padding: 30 }}>Aún no hay análisis.</td></tr>}
            {data?.map((row) => (
              <tr key={row.claim_id} className="clickable" onClick={() => navigate(`/backoffice/trazas/${row.claim_id}`)}>
                <td className="mono">{row.claim_id}</td>
                <td>{row.analyzed_at ? relative(row.analyzed_at) : "—"}</td>
                <td><RecBadge value={row.recommendation} />{row.blocked && <div className="small" style={{ color: "var(--critical-text)" }}>guardrail {row.blocked}</div>}</td>
                <td>{label({ approve: "Devolver", reject: "No procede", escalate: "Escalar" }, row.rules)}</td>
                <td>{row.llm ? label({ approve: "Devolver", reject: "No procede", escalate: "Escalar" }, row.llm) : <span className="muted">no se llamó</span>}{!row.agreement && <span className="small" style={{ color: "var(--warning-text)" }}> ≠</span>}</td>
                <td className="right num">{percent(row.confidence)}</td>
                <td className="right num">{duration(row.duration_ms)}</td>
                <td className="right num">{duration(row.llm_ms)}</td>
                <td className="right num">{number(row.prompt_tokens + row.completion_tokens)}</td>
                <td className="mono small">{row.agent_version}</td>
                <td><span className={`status ${row.status}`}>{STATUS[row.status]}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

interface TraceView {
  trace_id: string;
  events: CaseEvent[];
  spans: Span[];
  telemetry_error: string | null;
}

function dimensions(span: Span): Record<string, string> {
  if (!span.customDimensions) return {};
  if (typeof span.customDimensions === "string") {
    try {
      return JSON.parse(span.customDimensions);
    } catch {
      return {};
    }
  }
  return span.customDimensions;
}

export function TracePage() {
  const { claimId } = useParams();
  const { data, error, reload, loading } = usePolling(() => api.get<TraceView>(`/api/bo/claims/${claimId}/trace`), 60_000, [claimId], () => false);
  const [selected, setSelected] = useState<Span>();
  const spans = useMemo(() => (data?.spans ?? []).filter((span) => span.duration != null || span.itemType === "exception"), [data]);
  const start = spans.length ? Math.min(...spans.map((span) => new Date(span.timestamp).getTime())) : 0;
  const end = spans.length ? Math.max(...spans.map((span) => new Date(span.timestamp).getTime() + (span.duration ?? 0))) : 1;
  const total = Math.max(1, end - start);
  return (
    <>
      <div className="bo-head">
        <div>
          <p style={{ margin: 0 }}><Link to={`/backoffice/casos/${claimId}`} className="muted">← Expediente</Link> · <Link to="/backoffice/tecnico/analisis" className="muted">Análisis</Link></p>
          <h1 style={{ marginTop: 6 }}>Traza de <span className="mono">{claimId}</span></h1>
          <p className="mono">{data?.trace_id || "sin trace id"}</p>
        </div>
        <button className="btn btn-ghost btn-sm" onClick={reload} disabled={loading}><IconRefresh size={16} /> Consultar App Insights</button>
      </div>
      {error && <div className="notice bad">{error}</div>}
      <div className="grid grid-2" style={{ alignItems: "start" }}>
        <div className="card">
          <h2>Pasos del análisis</h2>
          <div className="timeline">
            {data?.events.map((event) => (
              <div key={event.id} className={`tl-item ev-${event.kind}`}>
                <div className="tl-meta">
                  <span className="tl-kind">{label(EVENT, event.kind)}</span>
                  <span>{time(event.at)}</span>
                  {event.duration_ms > 0 && <span>{duration(event.duration_ms)}</span>}
                </div>
                <div>{event.summary}</div>
                {Object.keys(event.data).length > 0 && (
                  <details className="raw">
                    <summary>datos</summary>
                    <pre className="code">{JSON.stringify(event.data, null, 2)}</pre>
                  </details>
                )}
              </div>
            ))}
          </div>
        </div>
        <div className="card">
          <h2>Spans en App Insights</h2>
          {data?.telemetry_error && <div className="notice warn">{data.telemetry_error}</div>}
          {spans.map((span) => {
            const offset = new Date(span.timestamp).getTime() - start;
            const failed = span.success === "False" || span.itemType === "exception";
            return (
              <div key={span.id + span.timestamp} className={`waterfall-row ${failed ? "fail" : ""}`} style={{ cursor: "pointer" }} onClick={() => setSelected(span)}>
                <span className="wf-name" title={span.name}>{span.itemType === "exception" ? `⚠ ${span.type}` : span.name}</span>
                <span className="wf-bar"><div style={{ left: `${(offset / total) * 100}%`, width: `${((span.duration ?? 0) / total) * 100}%` }} /></span>
                <span className="num small" style={{ textAlign: "right" }}>{duration(span.duration)}</span>
              </div>
            );
          })}
          {selected && (
            <>
              <h3 style={{ marginTop: 16 }}>{selected.name}</h3>
              <pre className="code">{JSON.stringify({ target: selected.target, resultCode: selected.resultCode, message: selected.message || selected.outerMessage, ...dimensions(selected) }, null, 2)}</pre>
            </>
          )}
        </div>
      </div>
    </>
  );
}

// --- evaluaciones ----------------------------------------------------------------------------------------------------

const RUN_STATUS: Record<string, string> = { queued: "En cola", running: "Corriendo", done: "Terminada", failed: "Falló" };

function EvalsTab() {
  const navigate = useNavigate();
  const [analyst] = useAnalyst();
  const runs = usePolling(() => api.get<EvalRun[]>("/api/bo/evals?limit=40"), 4_000);
  const [message, setMessage] = useState<string>();
  const start = async (kind: "offline" | "online") => {
    try {
      const run = await api.post<EvalRun>("/api/bo/evals", { kind, requested_by: analyst });
      setMessage(`Corrida ${run.id} encolada: el worker la toma en segundos.`);
      runs.reload();
    } catch (problem) {
      setMessage(problem instanceof Error ? problem.message : String(problem));
    }
  };
  const offline = (runs.data ?? []).filter((run) => run.kind === "offline" && run.status === "done").reverse();
  const online = (runs.data ?? []).filter((run) => run.kind === "online" && run.status === "done").reverse();
  const trend = (items: EvalRun[], key: string) => items.map((run) => ({ day: run.finished_at ?? run.created_at, [key]: run.metrics[key] ?? null }));
  return (
    <div className="grid" style={{ gap: 16 }}>
      <div className="grid grid-2" style={{ alignItems: "start" }}>
        <div className="card">
          <h2>Correr ahora</h2>
          <p className="small muted" style={{ marginTop: 0, lineHeight: 1.5 }}>
            <strong>Offline</strong>: los 35 casos etiquetados contra el agente (sin guardar reclamos). Mide exactitud de la recomendación, del monto y de los hallazgos.<br />
            <strong>Online</strong>: los reclamos revisados por analistas en la ventana. Mide el acuerdo con el analista y, con un juez, si la carta se apoya en la evidencia.
          </p>
          <div className="inline-actions">
            <button className="btn btn-primary btn-sm" onClick={() => start("offline")}><IconPlay size={14} /> Evaluación offline</button>
            <button className="btn btn-secondary btn-sm" onClick={() => start("online")}><IconPlay size={14} /> Evaluación online</button>
          </div>
          {message && <div className="notice info" style={{ marginTop: 12 }}>{message}</div>}
        </div>
        <ScheduleCard />
      </div>
      <div className="grid grid-2">
        <TimeChart title="Offline: casos que pasan" subtitle="Por corrida terminada" rows={trend(offline, "pass_rate")} xKey="day" xLabel={(value) => shortDay(value)} series={[SERIES.passRate]} format={(value) => percent(value)} maxValue={1} />
        <TimeChart title="Online: acuerdo con el analista" subtitle="Por corrida terminada" rows={trend(online, "analyst_agreement")} xKey="day" xLabel={(value) => shortDay(value)} series={[SERIES.agreement]} format={(value) => percent(value)} maxValue={1} />
      </div>
      <div className="card" style={{ padding: 0 }}>
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr><th>Corrida</th><th>Tipo</th><th>Origen</th><th>Estado</th><th>Progreso</th><th className="right">Pasa / acuerdo</th><th className="right">Recomendación</th><th className="right">Monto</th><th>Regresiones</th><th>Agente</th></tr>
            </thead>
            <tbody>
              {runs.data?.length === 0 && <tr><td colSpan={10} className="muted" style={{ textAlign: "center", padding: 30 }}>Aún no hay corridas.</td></tr>}
              {runs.data?.map((run) => (
                <tr key={run.id} className="clickable" onClick={() => navigate(`/backoffice/tecnico/evaluaciones/${run.id}`)}>
                  <td><div className="mono">{run.id}</div><div className="small muted">{dateTime(run.created_at)}</div></td>
                  <td>{run.kind === "offline" ? "Offline" : "Online"}</td>
                  <td>{run.trigger === "scheduled" ? "Programada" : `Manual · ${run.requested_by}`}</td>
                  <td><span className={`status ${run.status === "done" ? "refunded" : run.status === "failed" ? "failed" : "analyzing"}`}>{RUN_STATUS[run.status]}</span></td>
                  <td style={{ minWidth: 110 }}>
                    <div className="progress"><div style={{ width: `${run.total ? (run.done / run.total) * 100 : 0}%` }} /></div>
                    <div className="small muted num">{run.done}/{run.total || "?"}</div>
                  </td>
                  <td className="right num">{percent(run.kind === "offline" ? run.metrics.pass_rate : run.metrics.analyst_agreement)}</td>
                  <td className="right num">{run.kind === "offline" ? percent(run.metrics.recommendation_accuracy) : "—"}</td>
                  <td className="right num">{run.kind === "offline" ? percent(run.metrics.amount_accuracy) : percent(run.metrics.amount_edit_rate)}</td>
                  <td>{run.regressions.length ? <span className="ko">{run.regressions.length}</span> : <span className="muted">—</span>}</td>
                  <td className="mono small">{run.agent_version || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function ScheduleCard() {
  const { data, reload } = usePolling(() => api.get<EvalSchedule>("/api/bo/evals/schedule"), 60_000, [], () => false);
  const [draft, setDraft] = useState<EvalSchedule>();
  const [status, setStatus] = useState<string>();
  const value = draft ?? data;
  if (!value) return <div className="card muted">Cargando programación…</div>;
  const update = (patch: Partial<EvalSchedule>) => setDraft({ ...value, ...patch });
  const save = async () => {
    try {
      await api.put("/api/bo/evals/schedule", value);
      setStatus("Guardado. El worker la aplica en el próximo minuto.");
      setDraft(undefined);
      reload();
    } catch (problem) {
      setStatus(problem instanceof ApiError ? problem.detail : String(problem));
    }
  };
  return (
    <div className="card">
      <h2>Evaluaciones programadas</h2>
      <div className="grid grid-2" style={{ gap: 12 }}>
        <div>
          <label style={{ display: "flex", gap: 8, alignItems: "center", fontWeight: 600, fontSize: 14 }}>
            <input type="checkbox" checked={value.offline_enabled} onChange={(event) => update({ offline_enabled: event.target.checked })} /> Offline diaria
          </label>
          <label className="field" style={{ marginTop: 8 }}><span>Hora</span><input type="time" value={value.offline_time} onChange={(event) => update({ offline_time: event.target.value })} /></label>
          <div className="small muted">Última: {value.last_offline ?? "nunca"}</div>
        </div>
        <div>
          <label style={{ display: "flex", gap: 8, alignItems: "center", fontWeight: 600, fontSize: 14 }}>
            <input type="checkbox" checked={value.online_enabled} onChange={(event) => update({ online_enabled: event.target.checked })} /> Online diaria
          </label>
          <label className="field" style={{ marginTop: 8 }}><span>Hora</span><input type="time" value={value.online_time} onChange={(event) => update({ online_time: event.target.value })} /></label>
          <div className="small muted">Última: {value.last_online ?? "nunca"}</div>
        </div>
        <label className="field" style={{ marginTop: 0 }}><span>Ventana online (días)</span><input type="number" min={1} max={90} value={value.online_window_days} onChange={(event) => update({ online_window_days: Number(event.target.value) })} /></label>
        <label className="field" style={{ marginTop: 0 }}><span>Cartas a juzgar</span><input type="number" min={0} max={50} value={value.online_judge_sample} onChange={(event) => update({ online_judge_sample: Number(event.target.value) })} /></label>
      </div>
      <div className="inline-actions" style={{ marginTop: 14, alignItems: "center" }}>
        <button className="btn btn-primary btn-sm" disabled={!draft} onClick={save}>Guardar</button>
        {status && <span className="small muted">{status}</span>}
      </div>
    </div>
  );
}

const METRIC_LABELS: Record<string, [string, (value: number) => string]> = {
  pass_rate: ["Casos que pasan", (value) => percent(value)],
  recommendation_accuracy: ["Recomendación correcta", (value) => percent(value)],
  amount_accuracy: ["Monto correcto", (value) => percent(value)],
  findings_recall: ["Hallazgos encontrados", (value) => percent(value)],
  amount_mae: ["Error medio del monto", (value) => money(value)],
  rules_llm_agreement: ["Reglas = modelo", (value) => percent(value)],
  escalation_rate: ["Escalados", (value) => percent(value)],
  analyst_agreement: ["Acuerdo con el analista", (value) => percent(value)],
  override_rate: ["El analista cambió la decisión", (value) => percent(value)],
  amount_edit_rate: ["Monto editado", (value) => percent(value)],
  ai_escalation_rate: ["Escalados por la IA", (value) => percent(value)],
  avg_confidence: ["Confianza media", (value) => percent(value)],
  groundedness: ["Cartas fundamentadas (1-5)", (value) => value.toFixed(2)],
  judged: ["Cartas juzgadas", (value) => number(value)],
  avg_hours_to_review: ["Horas hasta la revisión", (value) => value.toFixed(1)],
  avg_latency_ms: ["Latencia media", (value) => duration(value)],
  p95_latency_ms: ["Latencia p95", (value) => duration(value)],
  tokens_per_case: ["Tokens por caso", (value) => number(Math.round(value))],
  cases: ["Casos", (value) => number(value)],
  errors: ["Errores", (value) => number(value)],
};

function EvalRunPage() {
  const { runId } = useParams();
  const { data } = usePolling(() => api.get<{ run: EvalRun; results: EvalResult[] }>(`/api/bo/evals/${runId}`), 3_000, [runId],
    (value) => !value || value.run.status === "queued" || value.run.status === "running");
  const [onlyFailed, setOnlyFailed] = useState(false);
  if (!data) return <div className="muted">Cargando…</div>;
  const { run, results } = data;
  const shown = onlyFailed ? results.filter((result) => !result.passed) : results;
  const metricKeys = Object.keys(run.metrics).filter((key) => METRIC_LABELS[key] && !["prompt_tokens", "completion_tokens"].includes(key));
  return (
    <div className="grid" style={{ gap: 16 }}>
      <div>
        <Link to="/backoffice/tecnico/evaluaciones" className="muted small">← Evaluaciones</Link>
        <h2 style={{ margin: "6px 0 2px" }}>
          <span className="mono">{run.id}</span> · {run.kind === "offline" ? "Offline" : "Online"} · {RUN_STATUS[run.status]}
        </h2>
        <div className="small muted">
          {run.trigger === "scheduled" ? "Programada" : `Manual (${run.requested_by})`} · {dateTime(run.started_at)} → {dateTime(run.finished_at)} · agente {run.agent_version || "—"} · {run.model || "—"}
        </div>
      </div>
      {run.status === "running" && (
        <div className="card"><div className="progress"><div style={{ width: `${run.total ? (run.done / run.total) * 100 : 0}%` }} /></div><div className="small muted" style={{ marginTop: 6 }}>{run.done} de {run.total} casos</div></div>
      )}
      {run.error && <div className="notice bad">{run.error}</div>}
      {run.regressions.length > 0 && (
        <div className="notice bad">Regresiones respecto a la corrida anterior (pasaban y ya no): {run.regressions.join(", ")}</div>
      )}
      <div className="grid grid-4">
        {metricKeys.map((key) => (
          <Tile key={key} label={METRIC_LABELS[key][0]} value={METRIC_LABELS[key][1](run.metrics[key])} />
        ))}
      </div>
      {Object.keys(run.breakdown).length > 0 && (
        <div className="card">
          <h2>Por grupo</h2>
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>Grupo</th><th className="right">Casos</th><th className="right">Pasan</th><th>Tasa</th></tr></thead>
              <tbody>
                {Object.entries(run.breakdown).map(([group, values]) => (
                  <tr key={group}>
                    <td>{group.replace("esperado:", "Esperado: ").replace("tag:", "Etiqueta: ").replace("decision:", "Decisión: ")}</td>
                    <td className="right num">{values.cases}</td>
                    <td className="right num">{values.passed}</td>
                    <td style={{ minWidth: 140 }}><div className="meter"><div style={{ width: `${values.cases ? (values.passed / values.cases) * 100 : 0}%` }} /></div></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      <div className="card" style={{ padding: 0 }}>
        <div className="card-head" style={{ padding: "14px 16px 0" }}>
          <h2>Casos</h2>
          <label className="small" style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <input type="checkbox" checked={onlyFailed} onChange={(event) => setOnlyFailed(event.target.checked)} /> Solo los que fallan
          </label>
        </div>
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr><th>Caso</th><th>Escenario</th><th>Esperado</th><th>Obtenido</th><th className="right">Monto esp. · obt.</th><th>Hallazgos</th>{run.kind === "online" && <th className="right">Juez</th>}<th className="right">Latencia</th><th>Resultado</th></tr>
            </thead>
            <tbody>
              {shown.map((result) => (
                <tr key={result.id} title={result.judge_reasoning || result.error}>
                  <td className="mono">{result.case_id}</td>
                  <td style={{ maxWidth: 260 }}>{result.scenario}</td>
                  <td><RecBadge value={result.expected_recommendation} /></td>
                  <td><RecBadge value={result.actual_recommendation} /></td>
                  <td className="right num">{money(result.expected_amount)} · <span className={result.amount_ok === false ? "ko" : ""}>{money(result.actual_amount)}</span></td>
                  <td className="small">
                    {result.actual_findings.map((kind) => label(FINDING, kind)).join(", ") || "—"}
                    {result.findings_ok === false && <div className="ko">faltan: {result.expected_findings.filter((kind) => !result.actual_findings.includes(kind)).map((kind) => label(FINDING, kind)).join(", ")}</div>}
                  </td>
                  {run.kind === "online" && <td className="right num">{result.groundedness ?? "—"}</td>}
                  <td className="right num">{duration(result.latency_ms)}</td>
                  <td>{result.error ? <span className="ko">Error</span> : result.passed ? <span className="ok">Pasa</span> : <span className="ko">Falla</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

// --- App Insights ----------------------------------------------------------------------------------------------------

function AppInsightsTab() {
  const [days, setDays] = useState(14);
  const { data, loading, reload } = usePolling(() => api.get<Telemetry>(`/api/bo/telemetry?days=${days}`), 120_000, [days]);
  const usage = data?.usage ?? [];
  const analyze = usage.filter((row) => row.span === "claim.analyze");
  const byDay = useMemo(() => {
    const map = new Map<string, { day: string; input_tokens: number; output_tokens: number }>();
    for (const row of usage) {
      const current = map.get(row.day) ?? { day: row.day, input_tokens: 0, output_tokens: 0 };
      current.input_tokens += row.input_tokens ?? 0;
      current.output_tokens += row.output_tokens ?? 0;
      map.set(row.day, current);
    }
    return [...map.values()].sort((a, b) => a.day.localeCompare(b.day));
  }, [usage]);
  const bySpan = useMemo(() => {
    const map = new Map<string, { span: string; calls: number; errors: number; tokens: number; p95: number }>();
    for (const row of usage) {
      const current = map.get(row.span) ?? { span: row.span, calls: 0, errors: 0, tokens: 0, p95: 0 };
      current.calls += row.calls;
      current.errors += row.errors;
      current.tokens += (row.input_tokens ?? 0) + (row.output_tokens ?? 0);
      current.p95 = Math.max(current.p95, row.p95_ms ?? 0);
      map.set(row.span, current);
    }
    return [...map.values()];
  }, [usage]);
  return (
    <div className="grid" style={{ gap: 16, opacity: loading && data ? 0.6 : 1, transition: "opacity 0.2s" }}>
      <div className="inline-actions" style={{ alignItems: "center" }}>
        {[1, 7, 14, 30].map((value) => (
          <button key={value} className={`btn btn-sm ${value === days ? "btn-primary" : "btn-secondary"}`} onClick={() => setDays(value)}>
            {value === 1 ? "Hoy" : `${value} días`}
          </button>
        ))}
        <button className="btn btn-ghost btn-sm" onClick={reload}><IconRefresh size={16} /> Actualizar</button>
        <span className="small muted">Los datos de App Insights llegan con 1 a 5 minutos de retraso.</span>
      </div>
      {data && !data.available && <div className="notice warn">App Insights no disponible: {data.error}</div>}
      {data?.available && (
        <>
          <div className="grid grid-4">
            <Tile label="Análisis de reclamos" value={number(analyze.reduce((sum, row) => sum + row.calls, 0))} note={`${analyze.reduce((sum, row) => sum + row.errors, 0)} con error`} />
            <Tile label="Turnos de chat" value={number(usage.filter((row) => row.span === "chat.turn").reduce((sum, row) => sum + row.calls, 0))} />
            <Tile label="Tokens" value={compact(byDay.reduce((sum, row) => sum + row.input_tokens + row.output_tokens, 0))} note="Entrada + salida, todos los spans" />
            <Tile label="Bloqueos de guardrail" value={number((data.guardrails ?? []).reduce((sum, row) => sum + row.blocked, 0))} note={`de ${number((data.guardrails ?? []).reduce((sum, row) => sum + row.checks, 0))} chequeos`} />
          </div>
          <div className="grid grid-2">
            <ColumnChart title="Tokens por día" subtitle="Según los spans del agente en App Insights" rows={byDay} xKey="day" xLabel={shortDay} series={[SERIES.inputTokens, SERIES.outputTokens]} format={compact} />
            <ColumnChart title="Análisis de reclamos por día" subtitle="Span claim.analyze" rows={analyze} xKey="day" xLabel={shortDay} series={[SERIES.calls]} format={(value) => number(Math.round(value))} />
          </div>
          <div className="grid grid-2" style={{ alignItems: "start" }}>
            <div className="card">
              <h2>Por span</h2>
              <table className="data">
                <thead><tr><th>Span</th><th className="right">Llamadas</th><th className="right">Errores</th><th className="right">Tokens</th><th className="right">p95 máx.</th></tr></thead>
                <tbody>
                  {bySpan.map((row) => (
                    <tr key={row.span}><td className="mono">{row.span}</td><td className="right num">{number(row.calls)}</td><td className="right num">{number(row.errors)}</td><td className="right num">{compact(row.tokens)}</td><td className="right num">{duration(row.p95)}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="card">
              <h2>Dependencias</h2>
              <table className="data">
                <thead><tr><th>Destino</th><th className="right">Llamadas</th><th className="right">Fallas</th><th className="right">p95</th></tr></thead>
                <tbody>
                  {(data.dependencies ?? []).map((row) => (
                    <tr key={row.target}><td className="mono small" style={{ wordBreak: "break-all" }}>{row.target || "—"}</td><td className="right num">{number(row.calls)}</td><td className="right num">{number(row.failures)}</td><td className="right num">{duration(row.p95_ms)}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
          <div className="card">
            <h2>Excepciones</h2>
            {(data.exceptions ?? []).length === 0 ? <div className="muted small">Sin excepciones en el periodo.</div> : (
              <table className="data">
                <thead><tr><th>Tipo</th><th>Mensaje</th><th className="right">Veces</th><th>Última</th></tr></thead>
                <tbody>
                  {(data.exceptions ?? []).map((row) => (
                    <tr key={row.exception_type + row.outer}><td className="mono small">{row.exception_type}</td><td className="small">{row.outer}</td><td className="right num">{row.occurrences}</td><td>{dateTime(row.last_seen)}</td></tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function AgentInfo() {
  const { data } = usePolling(() => api.get<AgentStatus>("/api/bo/agent"), 30_000);
  if (!data) return null;
  return (
    <div className="small muted" style={{ textAlign: "right", lineHeight: 1.5 }}>
      <span className={`status ${data.reachable ? "refunded" : "failed"}`}>{data.reachable ? "Agente en línea" : "Agente sin respuesta"}</span>
      <div className="mono">{data.reachable ? `${data.version} · ${data.claims_model} · ` : ""}{data.url}</div>
    </div>
  );
}
