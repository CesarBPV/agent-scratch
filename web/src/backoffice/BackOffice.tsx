// El backoffice: la bandeja de reclamos que el agente ya analizó, el expediente con su recomendación, la vista técnica
// y el asistente de consulta (solo lectura).
import { useEffect, useMemo, useState } from "react";
import { Link, NavLink, Route, Routes, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError, type AgentStatus, type CaseEvent, type CaseView, type Claim, type ClaimStatus, type InboxRow, type Recommendation } from "../shared/api";
import { dateTime, day, money, percent, relative, usePolling } from "../shared/format";
import { Brand, IconBook, IconChart, IconChat, IconCheck, IconInbox, IconPulse, IconRefresh, IconSpark } from "../shared/icons";
import { AssistantPage, ChatPanel } from "./Assistant";
import { KnowledgePage } from "./Knowledge";
import { EVENT, FINDING, label, RECOMMENDATION, STATUS } from "./labels";
import { TechnicalPage, TracePage } from "./Technical";

const ANALYST_KEY = "banco-demo:analyst";

export default function BackOffice() {
  const inbox = usePolling(() => api.get<InboxRow[]>("/api/bo/claims?status=pending_review&status=escalated&status=failed"), 10_000);
  const agent = usePolling(() => api.get<AgentStatus>("/api/bo/agent"), 30_000);
  return (
    <div className="bo">
      <aside className="bo-side">
        <Brand subtitle="Backoffice · Reclamos" />
        <NavLink to="/backoffice" end className={({ isActive }) => `bo-nav ${isActive ? "active" : ""}`}>
          <IconInbox size={19} /> Bandeja
          {inbox.data && inbox.data.length > 0 && <span className="count">{inbox.data.length}</span>}
        </NavLink>
        <NavLink to="/backoffice/tecnico" className={({ isActive }) => `bo-nav ${isActive ? "active" : ""}`}>
          <IconPulse size={19} /> Técnico
        </NavLink>
        <NavLink to="/backoffice/documentos" className={({ isActive }) => `bo-nav ${isActive ? "active" : ""}`}>
          <IconBook size={19} /> Documentos
        </NavLink>
        <NavLink to="/backoffice/asistente" className={({ isActive }) => `bo-nav ${isActive ? "active" : ""}`}>
          <IconChat size={19} /> Asistente
        </NavLink>
        <div className="bo-side-foot">
          <div>
            <span className="dot-status" style={{ background: agent.data?.reachable ? "var(--good)" : "var(--critical)" }} />
            {agent.data?.reachable ? "Análisis en línea" : "Análisis sin respuesta"}
          </div>
          <div style={{ marginTop: 10 }}>
            <Link to="/app" style={{ color: "#fff" }}>Abrir la app del cliente →</Link>
          </div>
          <div style={{ marginTop: 8 }}><span className="demo-ribbon">Demo · datos ficticios</span></div>
        </div>
      </aside>
      <main className="bo-main">
        <Routes>
          <Route index element={<Inbox onChange={inbox.reload} />} />
          <Route path="casos/:claimId" element={<CasePage onChange={inbox.reload} />} />
          <Route path="tecnico/*" element={<TechnicalPage />} />
          <Route path="trazas/:claimId" element={<TracePage />} />
          <Route path="documentos" element={<KnowledgePage />} />
          <Route path="asistente" element={<AssistantPage />} />
        </Routes>
      </main>
    </div>
  );
}

export function useAnalyst(): [string, (name: string) => void] {
  const [name, setName] = useState(() => localStorage.getItem(ANALYST_KEY) ?? "Analista Demo");
  return [name, (value: string) => {
    localStorage.setItem(ANALYST_KEY, value);
    setName(value);
  }];
}

// --- bandeja ---------------------------------------------------------------------------------------------------------

const VIEWS: { key: string; label: string; statuses: ClaimStatus[] }[] = [
  { key: "review", label: "Por revisar", statuses: ["pending_review"] },
  { key: "escalated", label: "Escalados", statuses: ["escalated"] },
  { key: "progress", label: "En proceso", statuses: ["received", "analyzing", "failed", "approved"] },
  { key: "closed", label: "Cerrados", statuses: ["refunded", "rejected"] },
];

export function RecBadge({ value }: { value: Recommendation | null | undefined }) {
  if (!value) return <span className="rec none">Sin análisis</span>;
  return <span className={`rec ${value}`}>{RECOMMENDATION[value]}</span>;
}

function Sla({ days }: { days: number | null }) {
  if (days == null) return <span className="muted">—</span>;
  const kind = days < 0 ? "late" : days <= 3 ? "soon" : "";
  return <span className={`sla ${kind}`}>{days < 0 ? `Vencido ${-days} d` : `${days} d háb.`}</span>;
}

function Inbox({ onChange }: { onChange: () => void }) {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const view = VIEWS.find((item) => item.key === params.get("vista")) ?? VIEWS[0];
  const all = usePolling(() => api.get<InboxRow[]>("/api/bo/claims?limit=300"), 5_000);
  const [burst, setBurst] = useState<string>();
  const counts = useMemo(
    () => Object.fromEntries(VIEWS.map((item) => [item.key, all.data?.filter((row) => item.statuses.includes(row.status)).length ?? 0])),
    [all.data],
  );
  const rows = (all.data ?? [])
    .filter((row) => view.statuses.includes(row.status))
    .sort((a, b) => (view.key === "closed" ? b.created_at.localeCompare(a.created_at) : (a.sla_business_days ?? 99) - (b.sla_business_days ?? 99) || a.created_at.localeCompare(b.created_at)));

  const runBurst = async () => {
    setBurst("Creando reclamos…");
    try {
      const result = await api.post<{ created: string[]; skipped: number }>("/api/bo/demo/burst", { count: 8 });
      setBurst(`${result.created.length} reclamos encolados${result.skipped ? ` (${result.skipped} comisiones ya tenían reclamo)` : ""}. Se analizan en unos segundos.`);
      all.reload();
      onChange();
    } catch (problem) {
      setBurst(problem instanceof Error ? problem.message : String(problem));
    }
  };

  return (
    <>
      <div className="bo-head">
        <div>
          <h1>Bandeja de reclamos</h1>
          <p>Cada reclamo llega con una recomendación y una carta en borrador; tú decides. Ordenados por vencimiento del plazo.</p>
        </div>
        <div className="inline-actions">
          <button className="btn btn-secondary btn-sm" onClick={runBurst} title="Encola reclamos de los casos de prueba">
            <IconSpark size={16} /> Simular reclamos
          </button>
          <button className="btn btn-ghost btn-sm" onClick={all.reload}><IconRefresh size={16} /> Actualizar</button>
        </div>
      </div>
      {burst && <div className="notice info" style={{ marginBottom: 14 }}>{burst}</div>}
      {all.error && <div className="notice bad" style={{ marginBottom: 14 }}>No se pudo cargar la bandeja: {all.error}</div>}
      <div className="card" style={{ padding: 0 }}>
        <div className="tabs" style={{ padding: "0 12px", marginBottom: 0 }}>
          {VIEWS.map((item) => (
            <button key={item.key} className={item.key === view.key ? "active" : ""} onClick={() => setParams({ vista: item.key })}>
              {item.label} <span className="count">{counts[item.key]}</span>
            </button>
          ))}
        </div>
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr>
                <th>Reclamo</th>
                <th>Cliente</th>
                <th>Cobro</th>
                <th className="right">Monto</th>
                <th>Recomendación</th>
                <th className="right">A devolver</th>
                <th>Confianza</th>
                <th>Estado</th>
                <th>Plazo</th>
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 && (
                <tr>
                  <td colSpan={9} className="muted" style={{ textAlign: "center", padding: 32 }}>
                    {all.data ? "Nada por aquí." : "Cargando…"}
                  </td>
                </tr>
              )}
              {rows.map((row) => (
                <tr key={row.id} className="clickable" onClick={() => navigate(`/backoffice/casos/${row.id}`)}>
                  <td>
                    <div className="mono">{row.id}</div>
                    <div className="muted small">{relative(row.created_at)} · {row.channel}</div>
                  </td>
                  <td>{row.customer_name}</td>
                  <td>
                    <div>{row.fee_description}</div>
                    <div className="muted small">{row.findings.map((kind) => label(FINDING, kind)).join(" · ")}</div>
                  </td>
                  <td className="right num">{money(row.fee_amount)}</td>
                  <td>
                    <RecBadge value={row.recommendation} />
                    {row.agreement === false && <div className="small" style={{ color: "var(--warning-text)", marginTop: 3 }}>Señales contradictorias</div>}
                    {row.blocked && <div className="small" style={{ color: "var(--critical-text)", marginTop: 3 }}>{row.blocked === "input" ? "Texto sospechoso" : "Carta retenida"}</div>}
                  </td>
                  <td className="right num">{row.refund_amount ? money(row.refund_amount) : "—"}</td>
                  <td style={{ minWidth: 90 }}>
                    {row.confidence != null ? (
                      <>
                        <div className="meter"><div style={{ width: `${row.confidence * 100}%` }} /></div>
                        <div className="small muted num" style={{ marginTop: 3 }}>{percent(row.confidence)}</div>
                      </>
                    ) : "—"}
                  </td>
                  <td>
                    <span className={`status ${row.status}`}>{STATUS[row.status]}</span>
                    {row.status === "failed" && <div className="small muted" title={row.last_error}>{row.attempts} intentos</div>}
                    {row.review_action && row.agreed_with_ai != null && (
                      <div className="small muted">{row.agreed_with_ai ? "Igual a la recomendación" : "Distinta a la recomendación"}</div>
                    )}
                  </td>
                  <td><Sla days={row.sla_business_days} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}

// --- expediente ------------------------------------------------------------------------------------------------------

function CasePage({ onChange }: { onChange: () => void }) {
  const { claimId } = useParams();
  const navigate = useNavigate();
  const { data, error, reload } = usePolling(() => api.get<CaseView>(`/api/bo/claims/${claimId}`), 4_000, [claimId],
    (value) => !!value && ["received", "analyzing", "approved"].includes(value.claim.status));
  const [chatOpen, setChatOpen] = useState(false);

  if (error && !data) return <div className="notice bad">{error}</div>;
  if (!data) return <div className="muted">Cargando…</div>;
  const { claim, customer, fee } = data;
  const decision = claim.decision;
  return (
    <>
      <div className="bo-head">
        <div>
          <p style={{ margin: 0 }}><Link to="/backoffice" className="muted">← Bandeja</Link></p>
          <h1 style={{ marginTop: 6 }}>
            <span className="mono" style={{ fontSize: 22 }}>{claim.id}</span>{" "}
            <span className={`status ${claim.status}`} style={{ fontSize: 14, verticalAlign: "middle", marginLeft: 8 }}>{STATUS[claim.status]}</span>
          </h1>
          <p>
            {claim.customer_name} · recibido {dateTime(claim.created_at)} por {claim.channel} · responder antes del {day(claim.due_on)}
            {data.sla_business_days != null && ` (${data.sla_business_days} días hábiles)`}
          </p>
        </div>
        <div className="inline-actions">
          <button className="btn btn-secondary btn-sm" onClick={() => setChatOpen(true)}><IconChat size={16} /> Preguntar al asistente</button>
          <button className="btn btn-ghost btn-sm" onClick={() => navigate(`/backoffice/trazas/${claim.id}`)}><IconChart size={16} /> Detalle técnico</button>
        </div>
      </div>

      <div className="case-grid">
        <div className="grid">
          <div className="card">
            <h2>Lo que pide el cliente</h2>
            <div className="quote">{claim.reason}</div>
            <div className="grid grid-3" style={{ marginTop: 14, gap: 10 }}>
              <div><div className="muted small">Cobro</div><strong>{claim.fee_description}</strong></div>
              <div><div className="muted small">Monto · fecha</div><strong className="num">{money(claim.fee_amount)}</strong> · {day(claim.fee_date)}</div>
              <div><div className="muted small">Producto</div><strong>{customer?.account_product}{customer?.card_product ? ` · ${customer.card_product}` : ""}</strong></div>
            </div>
          </div>

          {decision ? <DecisionCard claim={claim} /> : <PendingAnalysis claim={claim} onRetry={async () => { await api.post(`/api/bo/claims/${claim.id}/retry`); reload(); onChange(); }} />}

          <div className="card">
            <h2>Cobros del cliente</h2>
            <div className="table-wrap">
              <table className="data">
                <thead>
                  <tr><th>Cobro</th><th>Fecha</th><th>Concepto</th><th className="right">Monto</th><th>Operación</th><th>Estado</th></tr>
                </thead>
                <tbody>
                  {fee && (
                    <tr style={{ background: "var(--orange-100)" }}>
                      <td className="mono">{fee.id}</td><td>{day(fee.date)}</td><td>{fee.description}</td>
                      <td className="right num">{money(fee.amount)}</td><td className="mono">{fee.operation_id ?? "—"}</td><td>{fee.status === "refunded" ? "Devuelto" : "Cobrado"}</td>
                    </tr>
                  )}
                  {data.related_fees.map((item) => (
                    <tr key={item.id}>
                      <td className="mono">{item.id}</td><td>{day(item.date)}</td><td>{item.description}</td>
                      <td className="right num">{money(item.amount)}</td><td className="mono">{item.operation_id ?? "—"}</td><td>{item.status === "refunded" ? "Devuelto" : "Cobrado"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {customer && Object.keys(customer.monthly_avg_balance).length > 0 && (
              <p className="small muted" style={{ marginBottom: 0 }}>
                Saldo promedio: {Object.entries(customer.monthly_avg_balance).slice(-4).map(([month, value]) => `${month} ${money(value)}`).join(" · ")}
              </p>
            )}
          </div>

          <div className="card">
            <h2>Línea de tiempo</h2>
            <div className="timeline">
              {data.events.filter(isCaseEvent).map((event) => (
                <div key={event.id} className={`tl-item ev-${event.kind}`}>
                  <div className="tl-meta">
                    <span className="tl-kind">{label(EVENT, event.kind)}</span>
                    <span>{dateTime(event.at)}</span>
                  </div>
                  <div>{caseEventText(event)}</div>
                </div>
              ))}
            </div>
          </div>
        </div>

        <div className="sticky">
          <ReviewPanel view={data} onDone={() => { reload(); onChange(); }} />
        </div>
      </div>

      {chatOpen && (
        <>
          <div className="drawer-backdrop" onClick={() => setChatOpen(false)} />
          <div className="drawer">
            <div className="card-head">
              <h3>Asistente · {claim.id}</h3>
              <button className="btn btn-ghost btn-sm" onClick={() => setChatOpen(false)}>Cerrar</button>
            </div>
            <ChatPanel claimId={claim.id} />
          </div>
        </>
      )}
    </>
  );
}

function PendingAnalysis({ claim, onRetry }: { claim: Claim; onRetry: () => void }) {
  if (claim.status === "failed") {
    return (
      <div className="card">
        <h2>El análisis falló</h2>
        <div className="notice bad">{claim.attempts} intentos. Último error: {claim.last_error || "—"}</div>
        <button className="btn btn-primary btn-sm" style={{ marginTop: 12 }} onClick={onRetry}><IconRefresh size={16} /> Reintentar análisis</button>
      </div>
    );
  }
  return (
    <div className="card">
      <h2>Análisis del agente</h2>
      <div className="notice info pulse">Analizando el reclamo… esta vista se actualiza sola.</div>
    </div>
  );
}

function DecisionCard({ claim }: { claim: Claim }) {
  const decision = claim.decision!;
  return (
    <div className="card">
      <div className="card-head">
        <h2>Recomendación</h2>
        <span className="muted small">{dateTime(decision.analyzed_at)}</span>
      </div>
      <div className="ai-head">
        <RecBadge value={decision.recommendation} />
        {decision.recommendation === "approve" && <span className="ai-amount num">{money(decision.refund_amount)}</span>}
        <span className="muted small">confianza {percent(decision.confidence)}</span>
      </div>
      {decision.blocked && (
        <div className="notice bad" style={{ marginTop: 12 }}>
          {decision.blocked === "input" ? "El texto del reclamo intenta influir en la respuesta del banco" : "La carta en borrador no pasó el control de calidad"}: el caso va a un especialista.
        </div>
      )}
      {!decision.agreement && (
        <div className="notice warn" style={{ marginTop: 12 }}>
          El cálculo con el tarifario ({RECOMMENDATION[decision.rules_recommendation]}) y la lectura del caso ({label(RECOMMENDATION, decision.llm_recommendation)}) no coinciden: por eso se recomienda escalar.
        </div>
      )}
      <div className="compare">
        <div>Según el tarifario<strong>{RECOMMENDATION[decision.rules_recommendation]}</strong></div>
        <div>Lectura del caso<strong>{label(RECOMMENDATION, decision.llm_recommendation)}</strong></div>
        <div>Lo que dice el cliente<strong>{decision.reason_matches_evidence == null ? "—" : decision.reason_matches_evidence ? "Coincide con los cobros" : "No coincide con los cobros"}</strong></div>
      </div>
      <h3 style={{ marginTop: 16 }}>Por qué</h3>
      <p style={{ margin: 0, lineHeight: 1.55, fontSize: 14 }}>{decision.reasoning}</p>
      <h3 style={{ marginTop: 16 }}>Hallazgos</h3>
      {decision.findings.map((finding, index) => (
        <div key={index} className="finding">
          <span className="fk">{label(FINDING, finding.kind)}</span>
          <div style={{ flex: 1 }}>
            {finding.detail}
            {finding.source && <div className="src">{finding.source}</div>}
          </div>
          {finding.refundable_amount > 0 && <strong className="num">{money(finding.refundable_amount)}</strong>}
        </div>
      ))}
      {decision.citations.length > 0 && (
        <>
          <h3 style={{ marginTop: 16 }}>Fuentes</h3>
          {decision.citations.map((citation) => {
            const fragment = decision.context.find((item) => item.chunk_id === citation.chunk_id);
            return (
              <details key={citation.chunk_id} className="raw">
                <summary>{citation.source} · {citation.section}</summary>
                {fragment && <div className="quote small" style={{ marginTop: 8 }}>{fragment.content}</div>}
                <Link className="small" to={`/backoffice/documentos?doc=${encodeURIComponent(citation.source)}`}>Ver documento en la base →</Link>
              </details>
            );
          })}
        </>
      )}
    </div>
  );
}

function ReviewPanel({ view, onDone }: { view: CaseView; onDone: () => void }) {
  const { claim } = view;
  const decision = claim.decision;
  const [analyst, setAnalyst] = useAnalyst();
  const [amount, setAmount] = useState(decision?.refund_amount ?? 0);
  const [letter, setLetter] = useState(decision?.customer_letter ?? "");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<string>();
  const [error, setError] = useState<string>();
  const [result, setResult] = useState<string>();

  useEffect(() => {
    setAmount(decision?.refund_amount ?? 0);
    setLetter(decision?.customer_letter ?? "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [decision?.analyzed_at]);

  const reviewable = claim.status === "pending_review" || claim.status === "escalated";
  const act = async (action: Recommendation) => {
    setBusy(action);
    setError(undefined);
    try {
      const response = await api.post<{ claim: Claim; resolve_error: string | null }>(`/api/bo/claims/${claim.id}/review`, {
        analyst, action, refund_amount: action === "approve" ? amount : null, note, customer_letter: letter,
      });
      setResult(response.resolve_error ? `Aprobado, pero la devolución falló: ${response.resolve_error}` :
        action === "approve" ? "Devolución ejecutada y carta enviada." : action === "reject" ? "Rechazado: carta enviada al cliente." : "Escalado a un especialista.");
      onDone();
    } catch (problem) {
      setError(problem instanceof ApiError ? problem.detail : String(problem));
    } finally {
      setBusy(undefined);
    }
  };

  const retryRefund = async () => {
    setBusy("resolve");
    try {
      const response = await api.post<{ resolve_error: string | null }>(`/api/bo/claims/${claim.id}/resolve`);
      setResult(response.resolve_error ? `Sigue fallando: ${response.resolve_error}` : "Devolución ejecutada.");
      onDone();
    } finally {
      setBusy(undefined);
    }
  };

  if (claim.review) {
    const review = claim.review;
    return (
      <div className="card">
        <h2>Decisión del analista</h2>
        {result && <div className="notice good" style={{ marginBottom: 12 }}>{result}</div>}
        <div className="kv"><span>Analista</span><span>{review.analyst}</span></div>
        <div className="kv"><span>Decisión</span><span><RecBadge value={review.action} /></span></div>
        {review.action === "approve" && <div className="kv"><span>Monto</span><span className="num">{money(review.refund_amount)}</span></div>}
        <div className="kv"><span>Respecto a la recomendación</span><span>{review.agreed_with_ai == null ? "—" : review.agreed_with_ai ? "Igual" : "Distinta"}{review.amount_edited ? " · editó el monto" : ""}</span></div>
        <div className="kv"><span>Fecha</span><span>{dateTime(review.reviewed_at)}</span></div>
        {claim.resolution && <div className="kv"><span>Abono</span><span className="mono">{claim.resolution.refund_id}</span></div>}
        {review.note && <p className="small" style={{ marginTop: 10 }}>Nota: {review.note}</p>}
        {claim.status === "approved" && (
          <button className="btn btn-primary btn-sm btn-block" style={{ marginTop: 12 }} onClick={retryRefund} disabled={!!busy}>
            {busy ? <span className="spinner" /> : <><IconRefresh size={16} /> Reintentar devolución</>}
          </button>
        )}
        {review.customer_letter && (
          <>
            <h3 style={{ marginTop: 16 }}>Carta enviada</h3>
            <div className="quote small" style={{ whiteSpace: "pre-wrap" }}>{review.customer_letter}</div>
          </>
        )}
      </div>
    );
  }

  return (
    <div className="card">
      <h2>Tu decisión</h2>
      {!reviewable && <div className="notice info">Disponible cuando termine el análisis.</div>}
      {reviewable && decision && (
        <>
          <label className="field" style={{ marginTop: 0 }}>
            <span>Monto a devolver (máx. {money(claim.fee_amount)})</span>
            <input type="number" step="0.01" min={0} max={claim.fee_amount} value={amount} onChange={(event) => setAmount(Number(event.target.value))} />
          </label>
          <label className="field">
            <span>Carta al cliente (borrador, editable)</span>
            <textarea rows={9} value={letter} onChange={(event) => setLetter(event.target.value)} />
          </label>
          <label className="field">
            <span>Nota interna (opcional)</span>
            <input value={note} onChange={(event) => setNote(event.target.value)} />
          </label>
          <label className="field">
            <span>Analista</span>
            <input value={analyst} onChange={(event) => setAnalyst(event.target.value)} />
          </label>
          {error && <div className="error-box">{error}</div>}
          <div className="grid" style={{ gap: 8, marginTop: 16 }}>
            <button className="btn btn-approve btn-block" disabled={!!busy || amount <= 0} onClick={() => act("approve")}>
              {busy === "approve" ? <span className="spinner" /> : <><IconCheck size={18} /> Aprobar y devolver {money(amount)}</>}
            </button>
            <div className="grid grid-2" style={{ gap: 8 }}>
              <button className="btn btn-reject" disabled={!!busy} onClick={() => act("reject")}>{busy === "reject" ? <span className="spinner" /> : "Rechazar"}</button>
              <button className="btn btn-escalate" disabled={!!busy || claim.status === "escalated"} onClick={() => act("escalate")}>
                {busy === "escalate" ? <span className="spinner" /> : "Escalar"}
              </button>
            </div>
          </div>
          <p className="small muted" style={{ marginBottom: 0, lineHeight: 1.45 }}>
            Al aprobar, se abona el monto en la cuenta del cliente y la carta aparece en su app.
          </p>
        </>
      )}
    </div>
  );
}

// --- línea de tiempo del expediente: solo lo que importa al analista; los pasos internos están en Técnico -------------

const CASE_EVENTS = new Set(["submitted", "decision", "analysis_failed", "review", "refund", "letter", "guardrail"]);

function isCaseEvent(event: CaseEvent): boolean {
  if (event.kind === "guardrail") return event.data.blocked === true;
  return CASE_EVENTS.has(event.kind);
}

function caseEventText(event: CaseEvent): string {
  if (event.kind === "decision") {
    const recommendation = event.data.recommendation as Recommendation;
    const amount = Number(event.data.refund_amount ?? 0);
    return `${RECOMMENDATION[recommendation] ?? recommendation}${recommendation === "approve" ? ` ${money(amount)}` : ""}`
      + (event.data.agreement === false ? " · el tarifario y la lectura del caso no coinciden" : "");
  }
  if (event.kind === "guardrail") return "El texto del reclamo intenta influir en la respuesta: lo revisa un especialista";
  if (event.kind === "analysis_failed") return "No se pudo completar el análisis; se reintentará";
  if (event.kind === "review") {
    const verb = { approve: "aprobó la devolución de", reject: "rechazó el reclamo", escalate: "escaló el reclamo a un especialista" };
    const action = event.data.action as Recommendation;
    const agreed = event.data.agreed_with_ai;
    return `${event.data.analyst} ${verb[action] ?? action}${action === "approve" ? ` ${money(Number(event.data.refund_amount))}` : ""}`
      + (agreed == null ? "" : agreed ? " · igual a la recomendación" : " · distinta a la recomendación");
  }
  if (event.kind === "refund") return `Se abonaron ${money(Number(event.data.amount))} en la cuenta del cliente`;
  return event.summary;
}
