// El asistente del analista: consulta políticas (RAG) y datos de reclamos con tools de solo lectura. No ejecuta acciones.
import { useEffect, useRef, useState } from "react";
import { api, ApiError, type ChatAnswer } from "../shared/api";
import { Link } from "react-router-dom";

interface Message {
  role: "user" | "bot";
  text: string;
  answer?: ChatAnswer;
}

const TOOL_LABEL: Record<string, string> = {
  get_claim: "Expediente",
  get_customer_fees: "Cobros del cliente",
  search_claims: "Reclamos del cliente",
};

const SUGGESTIONS = [
  "¿Cuándo se exonera la membresía de una tarjeta Oro?",
  "¿Cuánto cuesta una transferencia interbancaria inmediata?",
  "¿Qué reclamos tiene el cliente CUS-2001?",
  "¿El ITF es una comisión del banco?",
];

const CASE_SUGGESTIONS = [
  "Resume este caso en tres líneas.",
  "¿Qué dice el tarifario sobre este cobro?",
  "¿Este cliente tiene otros cobros parecidos?",
];

export function ChatPanel({ claimId }: { claimId?: string }) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [sessionId, setSessionId] = useState<string>();
  const log = useRef<HTMLDivElement>(null);

  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight, behavior: "smooth" });
  }, [messages, busy]);

  const send = async (text: string) => {
    const message = text.trim();
    if (!message || busy) return;
    setInput("");
    setMessages((current) => [...current, { role: "user", text: message }]);
    setBusy(true);
    try {
      const answer = await api.post<ChatAnswer>("/api/bo/chat", { message, session_id: sessionId, claim_id: claimId });
      setSessionId(answer.session_id);
      setMessages((current) => [...current, { role: "bot", text: answer.answer, answer }]);
    } catch (problem) {
      const detail = problem instanceof ApiError ? problem.detail : String(problem);
      setMessages((current) => [...current, { role: "bot", text: `No pude responder: ${detail}` }]);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="chat">
      <div className="chat-log" ref={log}>
        {messages.length === 0 && (
          <div>
            <p className="muted small" style={{ marginTop: 0, lineHeight: 1.5 }}>
              Pregunta por políticas, tarifas o reclamos.
              {claimId && ` Conoce el expediente ${claimId}.`}
            </p>
            <div className="suggestions">
              {(claimId ? CASE_SUGGESTIONS : SUGGESTIONS).map((item) => (
                <button key={item} onClick={() => send(item)}>{item}</button>
              ))}
            </div>
          </div>
        )}
        {messages.map((message, index) => (
          <div key={index} className={`msg ${message.role}`}>
            {message.text}
            {message.answer && (
              <div className="meta">
                {[...new Set(message.answer.citations.map((citation) => citation.source))].map((source) => (
                  <Link key={source} className="chip" to={`/backoffice/documentos?doc=${encodeURIComponent(source)}`}>{source}</Link>
                ))}
                {[...new Set(message.answer.tools.map((tool) => TOOL_LABEL[tool.call.name] ?? "Datos de reclamos"))].map((name) => (
                  <span key={name} className="chip orange">{name}</span>
                ))}
              </div>
            )}
          </div>
        ))}
        {busy && <div className="msg bot"><span className="spinner" style={{ color: "var(--navy-600)" }} /></div>}
      </div>
      <form className="chat-form" onSubmit={(event) => { event.preventDefault(); send(input); }}>
        <input value={input} placeholder="Escribe tu consulta…" maxLength={2000} onChange={(event) => setInput(event.target.value)} />
        <button className="btn btn-primary" disabled={busy || !input.trim()}>Enviar</button>
      </form>
    </div>
  );
}

export function AssistantPage() {
  return (
    <>
      <div className="bo-head">
        <div>
          <h1>Asistente del analista</h1>
          <p>Consulta políticas, tarifas y reclamos. Solo responde: no aprueba, no rechaza ni devuelve.</p>
        </div>
      </div>
      <div className="card"><ChatPanel /></div>
    </>
  );
}
