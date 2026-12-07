// La app del cliente de Banco Demo (ficticio), en un marco de teléfono. El "inicio de sesión" solo elige un cliente
// sintético: no pide ni guarda credenciales.
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, NavLink, Navigate, Route, Routes, useNavigate, useParams } from "react-router-dom";
import { api, ApiError, type CustomerCard, type CustomerClaim, type Fee, type Movement } from "../shared/api";
import { dateTime, day, money, usePolling } from "../shared/format";
import {
  BrandMark,
  IconBack,
  IconBell,
  IconCard,
  IconCheck,
  IconChevron,
  IconClaim,
  IconHome,
  IconLogout,
  IconPercent,
  IconPhone,
  IconQr,
  IconReceipt,
  IconShield,
  IconTransfer,
} from "../shared/icons";

const STORAGE_KEY = "banco-demo:customer";

interface Session {
  customer: CustomerCard;
  logout: () => void;
}

const SessionContext = createContext<Session | null>(null);
const useSession = () => useContext(SessionContext)!;

export default function MobileApp() {
  const [customerId, setCustomerId] = useState(() => {
    // ?cliente=CUS-2001 entra directo como ese cliente (útil para la demo)
    const fromUrl = new URLSearchParams(window.location.search).get("cliente");
    if (fromUrl) localStorage.setItem(STORAGE_KEY, fromUrl);
    return fromUrl ?? localStorage.getItem(STORAGE_KEY);
  });
  const [customer, setCustomer] = useState<CustomerCard>();
  const [toast, setToast] = useState<string>();

  useEffect(() => {
    if (!customerId) return setCustomer(undefined);
    api
      .get<CustomerCard>(`/api/app/customers/${customerId}`)
      .then(setCustomer)
      .catch(() => {
        localStorage.removeItem(STORAGE_KEY);
        setCustomerId(null);
      });
  }, [customerId]);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(undefined), 3200);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const login = (id: string) => {
    localStorage.setItem(STORAGE_KEY, id);
    setCustomerId(id);
  };
  const session = useMemo<Session | null>(
    () =>
      customer
        ? {
            customer,
            logout: () => {
              localStorage.removeItem(STORAGE_KEY);
              setCustomerId(null);
            },
          }
        : null,
    [customer],
  );

  return (
    <div className="phone-stage">
      <div className="phone-side">
        <Link to="/">← Demo</Link>
        <span className="demo-ribbon">Demo · datos ficticios</span>
      </div>
      <div className="phone">
        <div className="phone-screen">
          <div className="phone-notch" />
          {!customerId ? (
            <Login onPick={login} />
          ) : !session ? (
            <div className="screen" style={{ display: "grid", placeItems: "center" }}>
              <span className="spinner" style={{ color: "var(--navy-700)" }} />
            </div>
          ) : (
            <SessionContext.Provider value={session}>
              <ToastContext.Provider value={setToast}>
                <Routes>
                  <Route index element={<Home />} />
                  <Route path="movimientos" element={<Movements />} />
                  <Route path="comisiones" element={<Fees />} />
                  <Route path="reclamar/:feeId" element={<NewClaim />} />
                  <Route path="reclamos" element={<Claims />} />
                  <Route path="reclamos/:claimId" element={<ClaimDetail />} />
                  <Route path="*" element={<Navigate to="/app" replace />} />
                </Routes>
              </ToastContext.Provider>
              {toast && <div className="toast">{toast}</div>}
            </SessionContext.Provider>
          )}
        </div>
      </div>
    </div>
  );
}

const ToastContext = createContext<(message: string) => void>(() => {});

function StatusBar({ light }: { light?: boolean }) {
  const [now, setNow] = useState(new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 30_000);
    return () => window.clearInterval(timer);
  }, []);
  return (
    <div className={`status-bar ${light ? "light" : ""}`}>
      <span>{now.toLocaleTimeString("es-PE", { hour: "2-digit", minute: "2-digit", hour12: false })}</span>
      <span style={{ letterSpacing: 2 }}>●●● ▮</span>
    </div>
  );
}

function TabBar() {
  const tabs = [
    { to: "/app", label: "Inicio", icon: <IconHome />, end: true },
    { to: "/app/movimientos", label: "Movimientos", icon: <IconReceipt /> },
    { to: "/app/comisiones", label: "Comisiones", icon: <IconPercent /> },
    { to: "/app/reclamos", label: "Reclamos", icon: <IconClaim /> },
  ];
  return (
    <nav className="tabbar">
      {tabs.map((tab) => (
        <NavLink key={tab.to} to={tab.to} end={tab.end} className={({ isActive }) => (isActive ? "active" : "")}>
          {tab.icon}
          {tab.label}
        </NavLink>
      ))}
    </nav>
  );
}

function Header({ title, sub, back, tall, right }: { title: string; sub?: string; back?: string; tall?: boolean; right?: ReactNode }) {
  const navigate = useNavigate();
  return (
    <header className={`m-header ${tall ? "tall" : ""}`}>
      {back && (
        <button className="m-back" onClick={() => navigate(back)} style={{ marginBottom: 12 }}>
          <IconBack size={20} /> Volver
        </button>
      )}
      <div className="m-header-row">
        <div>
          <h1>{title}</h1>
          {sub && <div className="sub">{sub}</div>}
        </div>
        {right}
      </div>
    </header>
  );
}

function initials(name: string) {
  const parts = name.split(" ");
  return `${parts[0][0]}${parts[parts.length > 2 ? 2 : parts.length - 1]?.[0] ?? ""}`;
}

// --- inicio de sesión simulado ---------------------------------------------------------------------------------------

function Login({ onPick }: { onPick: (id: string) => void }) {
  const { data, error } = usePolling(() => api.get<CustomerCard[]>("/api/app/customers"), 60_000);
  return (
    <>
      <div className="status-bar" style={{ background: "var(--navy-700)" }}>
        <span />
      </div>
      <div className="screen">
        <div className="login-hero">
          <span className="brand">
            <BrandMark />
            <span className="brand-name">Banco Demo</span>
          </span>
          <h1>Hola, ¿quién eres hoy?</h1>
          <p>Es una demo: elige un cliente ficticio para entrar. No hay contraseñas ni datos reales.</p>
        </div>
        <div className="m-body" style={{ marginTop: -48 }}>
          <div className="list">
            {error && <div className="error-box" style={{ margin: 12 }}>No pudimos cargar los clientes. Inténtalo en unos segundos.</div>}
            {!data && !error && <div className="empty"><span className="spinner" /></div>}
            {data?.map((customer) => (
              <button key={customer.id} className="customer-pick" onClick={() => onPick(customer.id)}>
                <span className="avatar">{initials(customer.full_name)}</span>
                <span style={{ flex: 1, minWidth: 0 }}>
                  <strong style={{ fontSize: 14 }}>{customer.full_name}</strong>
                  <span className="li-sub" style={{ display: "block", fontSize: 12, color: "var(--ink-3)" }}>
                    {customer.account_product}
                    {customer.card_product ? ` · Tarjeta ${customer.card_product}` : ""}
                  </span>
                </span>
                <IconChevron size={18} style={{ color: "var(--ink-3)" }} />
              </button>
            ))}
          </div>
          <p className="muted small" style={{ textAlign: "center", marginTop: 16, display: "flex", gap: 6, justifyContent: "center" }}>
            <IconShield size={16} /> Banco Demo es una marca ficticia para un proyecto de curso.
          </p>
        </div>
      </div>
    </>
  );
}

// --- inicio ----------------------------------------------------------------------------------------------------------

function Home() {
  const { customer, logout } = useSession();
  const navigate = useNavigate();
  const toast = useContext(ToastContext);
  const movements = usePolling(() => api.get<Movement[]>(`/api/app/customers/${customer.id}/movements`), 30_000, [customer.id]);
  const claims = usePolling(() => api.get<CustomerClaim[]>(`/api/app/customers/${customer.id}/claims`), 15_000, [customer.id]);
  const open = claims.data?.filter((claim) => !claim.final).length ?? 0;
  const soon = () => toast("Esta opción no forma parte de la demo");
  return (
    <>
      <StatusBar />
      <div className="screen">
        <Header
          tall
          title={`Hola, ${customer.first_name}`}
          sub="¿Qué quieres hacer hoy?"
          right={
            <div style={{ display: "flex", gap: 8 }}>
              <button className="m-iconbtn" aria-label="Notificaciones" onClick={() => navigate("/app/reclamos")}>
                <IconBell size={20} />
              </button>
              <button className="m-iconbtn" aria-label="Salir" onClick={logout}>
                <IconLogout size={20} />
              </button>
            </div>
          }
        />
        <div className="m-body m-overlap">
          <div className="m-card account-card">
            <div className="row">
              <div>
                <div className="label">{customer.account_product}</div>
                <div className="number">Soles · {customer.account_masked}</div>
              </div>
              <span className="chip">Principal</span>
            </div>
            <div className="balance num">{money(customer.available_balance)}</div>
            <div className="balance-label">Saldo disponible</div>
          </div>

          <div className="quick-grid">
            <button className="quick disabled" onClick={soon}>
              <span className="q-icon"><IconTransfer /></span>Transferir
            </button>
            <button className="quick disabled" onClick={soon}>
              <span className="q-icon"><IconPhone /></span>Pagar servicios
            </button>
            <button className="quick disabled" onClick={soon}>
              <span className="q-icon"><IconQr /></span>Pagar con QR
            </button>
            <button className="quick" onClick={() => navigate("/app/comisiones")}>
              <span className="q-icon"><IconPercent /></span>Mis comisiones
            </button>
          </div>

          <button className="promo btn-block" style={{ border: 0, textAlign: "left" }} onClick={() => navigate("/app/comisiones")}>
            <IconClaim size={30} />
            <span style={{ flex: 1 }}>
              <strong>¿Un cobro que no reconoces?</strong>
              <span>Reclámalo desde aquí y te respondemos en menos de 15 días hábiles.</span>
            </span>
            <IconChevron />
          </button>

          {open > 0 && (
            <button className="m-card btn-block" style={{ marginTop: 14, border: 0, display: "flex", gap: 12, alignItems: "center", textAlign: "left" }}
              onClick={() => navigate("/app/reclamos")}>
              <span className="li-icon" style={{ width: 38, height: 38, borderRadius: 12, background: "var(--orange-100)", color: "var(--orange-600)", display: "grid", placeItems: "center" }}>
                <IconClaim size={20} />
              </span>
              <span style={{ flex: 1, fontSize: 14 }}>
                <strong>{open === 1 ? "Tienes 1 reclamo en curso" : `Tienes ${open} reclamos en curso`}</strong>
                <span className="muted small" style={{ display: "block" }}>Revisa su estado</span>
              </span>
              <IconChevron size={18} />
            </button>
          )}

          {customer.card_product && (
            <>
              <div className="m-section-title">Mis tarjetas</div>
              <div className="m-card" style={{ display: "flex", gap: 14, alignItems: "center" }}>
                <div style={{ width: 54, height: 36, borderRadius: 7, background: "linear-gradient(130deg, var(--navy-600), var(--navy-900))", position: "relative" }}>
                  <span style={{ position: "absolute", right: 6, bottom: 5, width: 12, height: 12, borderRadius: "50%", background: "var(--orange-500)" }} />
                </div>
                <div style={{ flex: 1 }}>
                  <strong style={{ fontSize: 14 }}>Tarjeta de crédito {customer.card_product}</strong>
                  <div className="muted small">{customer.card_masked}</div>
                </div>
                <IconCard style={{ color: "var(--ink-3)" }} />
              </div>
            </>
          )}

          <div className="m-section-title">
            Últimos movimientos <Link to="/app/movimientos">Ver todos</Link>
          </div>
          <MovementList items={movements.data?.slice(0, 5)} />
        </div>
      </div>
      <TabBar />
    </>
  );
}

function MovementList({ items }: { items?: Movement[] }) {
  const navigate = useNavigate();
  if (!items) return <div className="list"><div className="empty"><span className="spinner" /></div></div>;
  if (items.length === 0) return <div className="list"><div className="empty">Sin movimientos</div></div>;
  return (
    <div className="list">
      {items.map((item) => {
        const Tag = item.kind === "fee" ? "button" : "div";
        return (
          <Tag key={item.id} className="list-item" onClick={item.kind === "fee" ? () => navigate("/app/comisiones") : undefined}>
            <span className={`li-icon ${item.kind === "fee" ? "fee" : ""}`}>
              {item.kind === "fee" ? <IconPercent size={19} /> : <IconTransfer size={19} />}
            </span>
            <span className="li-main">
              <div className="li-title">{item.description}</div>
              <div className="li-sub">{day(item.date)}</div>
            </span>
            <span className={`li-amount num ${item.amount >= 0 ? "pos" : "neg"}`}>
              {item.amount >= 0 ? "+" : "−"} {money(Math.abs(item.amount))}
            </span>
          </Tag>
        );
      })}
    </div>
  );
}

function Movements() {
  const { customer } = useSession();
  const { data } = usePolling(() => api.get<Movement[]>(`/api/app/customers/${customer.id}/movements`), 30_000, [customer.id]);
  const months = useMemo(() => groupByMonth(data ?? [], (item) => item.date), [data]);
  return (
    <>
      <StatusBar />
      <div className="screen">
        <Header title="Movimientos" sub={`${customer.account_product} · ${customer.account_masked}`} />
        <div className="m-body">
          {!data && <MovementList />}
          {months.map(([month, items]) => (
            <div key={month}>
              <div className="month-label">{month}</div>
              <MovementList items={items} />
            </div>
          ))}
        </div>
      </div>
      <TabBar />
    </>
  );
}

function groupByMonth<T>(items: T[], date: (item: T) => string): [string, T[]][] {
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const label = new Date(`${date(item)}T12:00:00`).toLocaleDateString("es-PE", { month: "long", year: "numeric" });
    groups.set(label, [...(groups.get(label) ?? []), item]);
  }
  return [...groups.entries()];
}

// --- comisiones y reclamo --------------------------------------------------------------------------------------------

function Fees() {
  const { customer } = useSession();
  const navigate = useNavigate();
  const { data, error } = usePolling(() => api.get<Fee[]>(`/api/app/customers/${customer.id}/fees`), 15_000, [customer.id]);
  const sorted = useMemo(() => [...(data ?? [])].sort((a, b) => b.date.localeCompare(a.date)), [data]);
  const total = sorted.filter((fee) => fee.status === "charged").reduce((sum, fee) => sum + fee.amount, 0);
  return (
    <>
      <StatusBar />
      <div className="screen">
        <Header title="Mis comisiones" sub="Toca un cobro para ver el detalle o reclamarlo" />
        <div className="m-body">
          <div className="m-card" style={{ marginTop: 16, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <div>
              <div className="muted small">Comisiones e impuestos de los últimos 12 meses</div>
              <div style={{ fontSize: 24, fontWeight: 800, color: "var(--navy-800)" }} className="num">{money(total)}</div>
            </div>
            <span className="chip orange">{sorted.length} cobros</span>
          </div>
          {error && <div className="error-box">{error}</div>}
          <div className="m-section-title">Cobros</div>
          <div className="list">
            {!data && <div className="empty"><span className="spinner" /></div>}
            {sorted.map((fee) => (
              <button key={fee.id} className="list-item" onClick={() => (fee.claim ? navigate(`/app/reclamos/${fee.claim.id}`) : navigate(`/app/reclamar/${fee.id}`))}>
                <span className="li-icon fee"><IconPercent size={19} /></span>
                <span className="li-main">
                  <div className="li-title">{fee.description}</div>
                  <div className="li-sub">
                    {day(fee.date)}
                    {fee.status === "refunded" && <span className="chip good" style={{ marginLeft: 6 }}>Devuelto</span>}
                    {fee.status !== "refunded" && fee.claim && <span className="chip orange" style={{ marginLeft: 6 }}>{fee.claim.status_label}</span>}
                  </div>
                </span>
                <span className="li-amount num">{money(fee.amount)}</span>
              </button>
            ))}
          </div>
        </div>
      </div>
      <TabBar />
    </>
  );
}

const QUICK_REASONS = [
  "Me cobraron dos veces por la misma operación.",
  "No solicité este servicio.",
  "Mi cuenta debería estar exonerada de esta comisión.",
  "El monto es mayor al que indica el tarifario.",
  "No reconozco este cobro.",
];

function NewClaim() {
  const { feeId } = useParams();
  const { customer } = useSession();
  const navigate = useNavigate();
  const { data: fees } = usePolling(() => api.get<Fee[]>(`/api/app/customers/${customer.id}/fees`), 60_000, [customer.id], () => false);
  const fee = fees?.find((item) => item.id === feeId);
  const [reason, setReason] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string>();
  const [created, setCreated] = useState<CustomerClaim>();

  const submit = async () => {
    setSending(true);
    setError(undefined);
    try {
      setCreated(await api.post<CustomerClaim>("/api/app/claims", { customer_id: customer.id, fee_id: feeId, reason, channel: "app" }));
    } catch (problem) {
      setError(problem instanceof ApiError ? problem.detail : "No pudimos registrar tu reclamo. Inténtalo de nuevo.");
    } finally {
      setSending(false);
    }
  };

  if (created) {
    return (
      <>
        <StatusBar light />
        <div className="screen" style={{ background: "var(--surface)" }}>
          <div className="success-hero">
            <div className="big-check"><IconCheck size={40} /></div>
            <h2>Registramos tu reclamo</h2>
            <p>Lo estamos evaluando. Te avisaremos por aquí cuando tengamos una respuesta.</p>
          </div>
          <div className="m-body">
            <div className="m-card" style={{ marginTop: 12 }}>
              <div className="kv"><span>N.° de reclamo</span><span className="mono">{created.id}</span></div>
              <div className="kv"><span>Cobro</span><span>{created.fee_description}</span></div>
              <div className="kv"><span>Monto</span><span className="num">{money(created.fee_amount)}</span></div>
              <div className="kv"><span>Respuesta a más tardar</span><span>{day(created.due_on)}</span></div>
            </div>
            <button className="btn btn-primary btn-block" style={{ marginTop: 20 }} onClick={() => navigate(`/app/reclamos/${created.id}`)}>
              Ver estado del reclamo
            </button>
            <button className="btn btn-ghost btn-block" style={{ marginTop: 6 }} onClick={() => navigate("/app")}>
              Ir al inicio
            </button>
          </div>
        </div>
      </>
    );
  }

  return (
    <>
      <StatusBar />
      <div className="screen">
        <Header title="Reclamar un cobro" back="/app/comisiones" />
        <div className="m-body">
          <div className="m-card" style={{ marginTop: 16 }}>
            {!fee ? (
              <div className="empty"><span className="spinner" /></div>
            ) : (
              <>
                <div className="muted small">Cobro que reclamas</div>
                <div style={{ display: "flex", justifyContent: "space-between", gap: 12, marginTop: 4 }}>
                  <strong style={{ fontSize: 15 }}>{fee.description}</strong>
                  <strong className="num" style={{ fontSize: 15 }}>{money(fee.amount)}</strong>
                </div>
                <div className="muted small" style={{ marginTop: 4 }}>
                  {day(fee.date)} · {fee.channel || "—"}
                </div>
              </>
            )}
          </div>
          {fee?.status === "refunded" && <div className="notice good" style={{ marginTop: 12 }}>Este cobro ya fue devuelto.</div>}
          <label className="field">
            <span>Cuéntanos qué pasó</span>
            <textarea rows={4} maxLength={1000} value={reason} placeholder="Por ejemplo: me cobraron dos veces el mismo retiro." onChange={(event) => setReason(event.target.value)} />
          </label>
          <div className="reason-chips">
            {QUICK_REASONS.map((item) => (
              <button key={item} type="button" onClick={() => setReason(item)}>{item}</button>
            ))}
          </div>
          <p className="muted small" style={{ lineHeight: 1.5, marginTop: 16 }}>
            Evaluaremos tu reclamo con el tarifario vigente a la fecha del cobro. El plazo de respuesta es de 15 días hábiles.
          </p>
          {error && <div className="error-box">{error}</div>}
          <button className="btn btn-primary btn-block" style={{ marginTop: 16 }} disabled={!fee || fee.status === "refunded" || reason.trim().length < 5 || sending} onClick={submit}>
            {sending ? <span className="spinner" /> : "Enviar reclamo"}
          </button>
        </div>
      </div>
    </>
  );
}

// --- mis reclamos ----------------------------------------------------------------------------------------------------

function Claims() {
  const { customer } = useSession();
  const navigate = useNavigate();
  const { data } = usePolling(() => api.get<CustomerClaim[]>(`/api/app/customers/${customer.id}/claims`), 8_000, [customer.id]);
  return (
    <>
      <StatusBar />
      <div className="screen">
        <Header title="Mis reclamos" sub="Sigue el estado de tus solicitudes" />
        <div className="m-body">
          <div style={{ height: 16 }} />
          <div className="list">
            {!data && <div className="empty"><span className="spinner" /></div>}
            {data?.length === 0 && (
              <div className="empty">
                Aún no tienes reclamos.
                <div style={{ marginTop: 12 }}>
                  <button className="btn btn-secondary btn-sm" onClick={() => navigate("/app/comisiones")}>Revisar mis comisiones</button>
                </div>
              </div>
            )}
            {data?.map((claim) => (
              <button key={claim.id} className="list-item" onClick={() => navigate(`/app/reclamos/${claim.id}`)}>
                <span className="li-icon"><IconClaim size={19} /></span>
                <span className="li-main">
                  <div className="li-title">{claim.fee_description}</div>
                  <div className="li-sub">
                    {claim.id} · {dateTime(claim.created_at)}
                  </div>
                  <span className={`chip ${claim.status === "refunded" ? "good" : claim.status === "rejected" ? "" : "orange"}`} style={{ marginTop: 6 }}>
                    {claim.status_label}
                  </span>
                </span>
                <span className="li-amount num">{money(claim.fee_amount)}</span>
              </button>
            ))}
          </div>
        </div>
      </div>
      <TabBar />
    </>
  );
}

const STEPS = ["Recibido", "En evaluación", "Aprobado", "Resuelto"];

function ClaimDetail() {
  const { claimId } = useParams();
  const { customer } = useSession();
  const { data: claim, error } = usePolling(
    () => api.get<CustomerClaim>(`/api/app/claims/${claimId}?customer_id=${customer.id}`),
    4_000,
    [claimId, customer.id],
    (value) => !value?.final,
  );
  const step = claim?.step ?? 0;
  const steps = claim?.status === "rejected" ? ["Recibido", "En evaluación", "Revisado", "Resuelto"] : STEPS;
  return (
    <>
      <StatusBar />
      <div className="screen">
        <Header title="Detalle del reclamo" sub={claimId} back="/app/reclamos" />
        <div className="m-body">
          {error && <div className="error-box">{error}</div>}
          {!claim ? (
            <div className="empty"><span className="spinner" /></div>
          ) : (
            <>
              <div className="m-card" style={{ marginTop: 16 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
                  <strong style={{ fontSize: 16 }}>{claim.status_label}</strong>
                  {!claim.final && <span className="chip orange pulse">En curso</span>}
                </div>
                <div className="stepper">
                  <div className="bar" style={{ width: `calc((100% - 28px) * ${step / (steps.length - 1)})` }} />
                  {steps.map((label, index) => (
                    <div key={label} className={`step ${index < step || (claim.final && index === step) ? "done" : index === step ? "current" : ""}`}>
                      <span className="dot">{index < step || (claim.final && index === step) ? <IconCheck size={14} strokeWidth={3} /> : ""}</span>
                      <span>{label}</span>
                    </div>
                  ))}
                </div>
                {!claim.final && (
                  <p className="muted small" style={{ margin: "12px 0 0", lineHeight: 1.5 }}>
                    Te responderemos a más tardar el {day(claim.due_on)}.
                  </p>
                )}
              </div>

              {claim.final && claim.letter && (
                <>
                  <div className="m-section-title">Nuestra respuesta</div>
                  <div className="letter">{claim.letter}</div>
                </>
              )}
              {claim.status === "refunded" && claim.refund_amount != null && (
                <div className="notice good" style={{ marginTop: 12, display: "flex", gap: 10, alignItems: "center" }}>
                  <IconCheck size={20} /> Abonamos {money(claim.refund_amount)} en tu {customer.account_product}.
                </div>
              )}

              <div className="m-section-title">Datos del reclamo</div>
              <div className="m-card">
                <div className="kv"><span>Cobro</span><span>{claim.fee_description}</span></div>
                <div className="kv"><span>Fecha del cobro</span><span>{day(claim.fee_date)}</span></div>
                <div className="kv"><span>Monto</span><span className="num">{money(claim.fee_amount)}</span></div>
                <div className="kv"><span>Registrado</span><span>{dateTime(claim.created_at)}</span></div>
                <div className="kv"><span>Canal</span><span>{claim.channel === "whatsapp" ? "WhatsApp" : "App"}</span></div>
              </div>
              <div className="m-section-title">Tu mensaje</div>
              <div className="m-card" style={{ fontSize: 14, lineHeight: 1.5 }}>{claim.reason}</div>
            </>
          )}
        </div>
      </div>
      <TabBar />
    </>
  );
}
