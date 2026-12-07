// La base de conocimiento del agente: qué documentos hay indexados, sus chunks con vigencia, y qué encontraría el
// agente para una pregunta en una fecha dada (la misma búsqueda híbrida que usa al analizar un reclamo).
import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, ApiError, type KnowledgeChunk, type KnowledgeDocument, type KnowledgeHit } from "../shared/api";
import { day, usePolling } from "../shared/format";
import { IconExternal } from "../shared/icons";

const DOC_TYPE: Record<string, string> = {
  fee_schedule: "Tarifario", policy: "Política", faq: "Preguntas frecuentes", cases: "Casos resueltos", channel: "Canales",
  glossary: "Glosario", notice: "Comunicado interno", guide: "Guía",
};

function Validity({ item }: { item: { valid_from: string | null; valid_until: string | null; in_force: boolean } }) {
  const range = item.valid_from || item.valid_until
    ? `${item.valid_from ? day(item.valid_from) : "siempre"} → ${item.valid_until ? day(item.valid_until) : "sin vencimiento"}`
    : "Sin fecha de vigencia";
  return (
    <span className="small muted" style={{ display: "inline-flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
      <span className={`chip ${item.in_force ? "good" : ""}`}>{item.in_force ? "Vigente" : "Histórico"}</span>
      {range}
    </span>
  );
}

function highlight(text: string, query: string) {
  const words = query.toLowerCase().split(/\s+/).filter((word) => word.length > 3);
  if (!words.length) return text;
  const pattern = new RegExp(`(${words.map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi");
  return text.split(pattern).map((part, index) => (index % 2 ? <mark key={index}>{part}</mark> : part));
}

export function KnowledgePage() {
  const [params, setParams] = useSearchParams();
  const selected = params.get("doc");
  const documents = usePolling(() => api.get<KnowledgeDocument[]>("/api/bo/knowledge/documents"), 300_000, [], () => false);
  const chunks = usePolling(
    () => (selected ? api.get<KnowledgeChunk[]>(`/api/bo/knowledge/documents/${encodeURIComponent(selected)}`) : Promise.resolve([])),
    300_000, [selected], () => false,
  );
  const [filter, setFilter] = useState("");
  const [query, setQuery] = useState("");
  const [asOf, setAsOf] = useState("");
  const [hits, setHits] = useState<KnowledgeHit[]>();
  const [searchedFor, setSearchedFor] = useState("");
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string>();

  const document = documents.data?.find((item) => item.source === selected);
  const totals = useMemo(() => ({
    documents: documents.data?.length ?? 0,
    chunks: documents.data?.reduce((sum, item) => sum + item.chunks, 0) ?? 0,
    inForce: documents.data?.filter((item) => item.in_force).length ?? 0,
  }), [documents.data]);
  const visible = (chunks.data ?? []).filter((chunk) => !filter || `${chunk.section} ${chunk.content}`.toLowerCase().includes(filter.toLowerCase()));

  const search = async () => {
    if (query.trim().length < 2) return;
    setSearching(true);
    setError(undefined);
    try {
      setHits(await api.post<KnowledgeHit[]>("/api/bo/knowledge/search", { query, as_of: asOf || null, top_k: 6 }));
      setSearchedFor(query);
    } catch (problem) {
      setError(problem instanceof ApiError ? problem.detail : String(problem));
    } finally {
      setSearching(false);
    }
  };

  return (
    <>
      <div className="bo-head">
        <div>
          <h1>Documentos</h1>
          <p>
            Tarifarios, políticas y guías que respaldan cada recomendación: {totals.documents} documentos, {totals.inForce} vigentes hoy.
          </p>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <h2>Buscar en los documentos</h2>
        <form className="kb-search" onSubmit={(event) => { event.preventDefault(); search(); }}>
          <input value={query} placeholder="Ej.: comisión por transferencia interbancaria inmediata" onChange={(event) => setQuery(event.target.value)} />
          <label className="small muted">
            Vigente al
            <input type="date" value={asOf} onChange={(event) => setAsOf(event.target.value)} />
          </label>
          <button className="btn btn-primary btn-sm" disabled={searching || query.trim().length < 2}>
            {searching ? <span className="spinner" /> : "Buscar"}
          </button>
        </form>
        <p className="small muted" style={{ margin: "8px 0 0" }}>
          Con fecha, solo muestra lo que regía ese día: útil para revisar un cobro antiguo con las tarifas de su momento.
        </p>
        {error && <div className="notice bad" style={{ marginTop: 12 }}>{error}</div>}
        {hits && (
          <div style={{ marginTop: 14 }}>
            {hits.length === 0 && <div className="muted small">Sin resultados vigentes para esa fecha.</div>}
            {hits.map((hit, index) => (
              <div key={hit.chunk.id} className="kb-hit">
                <div className="kb-hit-head">
                  <span className="kb-rank">{index + 1}</span>
                  <button className="m-link" onClick={() => setParams({ doc: hit.source })}>{hit.source}</button>
                  <span className="muted small">· {hit.chunk.section}</span>
                </div>
                <ChunkText text={hit.chunk.content} query={searchedFor} section={hit.chunk.section} />
                <Validity item={hit.chunk} />
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="kb-grid">
        <div className="card" style={{ padding: 0 }}>
          {documents.error && <div className="notice bad" style={{ margin: 12 }}>{documents.error}</div>}
          {!documents.data && !documents.error && <div className="muted" style={{ padding: 16 }}>Cargando…</div>}
          {documents.data?.map((item) => (
            <button key={item.source} className={`kb-doc ${item.source === selected ? "active" : ""}`} onClick={() => setParams({ doc: item.source })}>
              <strong>{item.source}</strong>
              <span className="small muted">
                {DOC_TYPE[item.doc_type] ?? item.doc_type} · {item.chunks} {item.chunks === 1 ? "sección" : "secciones"}
                {item.products.length ? ` · ${item.products.map((product) => product.replace(/_/g, " ")).join(", ")}` : ""}
              </span>
              <Validity item={item} />
            </button>
          ))}
        </div>

        <div className="card">
          {!document ? (
            <div className="muted">Elige un documento para leerlo.</div>
          ) : (
            <>
              <div className="card-head">
                <div>
                  <h2 style={{ marginBottom: 4 }}>{document.source}</h2>
                  <Validity item={document} />
                </div>
                {document.has_file && (
                  <a className="btn btn-secondary btn-sm" href={`/api/bo/knowledge/files/${encodeURIComponent(document.source)}`} target="_blank" rel="noreferrer">
                    Abrir original <IconExternal size={14} />
                  </a>
                )}
              </div>
              <input className="kb-filter" value={filter} placeholder="Buscar en este documento…" onChange={(event) => setFilter(event.target.value)} />
              {visible.map((chunk) => (
                <div key={chunk.id} className="kb-chunk">
                  <div className="kb-hit-head">
                    <strong className="small">{chunk.section}</strong>
                    {!chunk.in_force && <span className="chip">Histórico</span>}
                  </div>
                  <ChunkText text={chunk.content} query={filter} section={chunk.section} />
                </div>
              ))}
              {chunks.data && visible.length === 0 && <div className="muted small">Nada coincide en este documento.</div>}
            </>
          )}
        </div>
      </div>
    </>
  );
}

/** El texto de una sección: las tablas en markdown se muestran como tablas; el resto, como párrafos. */
function ChunkText({ text, query, section }: { text: string; query: string; section: string }) {
  const blocks: ({ kind: "table"; rows: string[][] } | { kind: "text"; text: string })[] = [];
  for (const line of text.split("\n")) {
    const trimmed = line.trim();
    if (trimmed.startsWith("|")) {
      const cells = trimmed.replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim().replace(/_/g, " "));
      if (cells.every((cell) => /^:?-{2,}:?$/.test(cell))) continue;
      const last = blocks[blocks.length - 1];
      if (last?.kind === "table") last.rows.push(cells);
      else blocks.push({ kind: "table", rows: [cells] });
    } else if (trimmed) {
      const plain = trimmed.replace(/^#+\s*/, "");
      if (!blocks.length && section.toLowerCase().endsWith(plain.toLowerCase())) continue;  // el título repite la sección
      blocks.push({ kind: "text", text: plain });
    }
  }
  return (
    <div className="kb-text">
      {blocks.map((block, index) =>
        block.kind === "text" ? (
          <p key={index}>{highlight(block.text, query)}</p>
        ) : (
          <div key={index} className="table-wrap">
            <table className="data kb-table">
              <thead><tr>{block.rows[0].map((cell, cellIndex) => <th key={cellIndex}>{cell}</th>)}</tr></thead>
              <tbody>
                {block.rows.slice(1).map((row, rowIndex) => (
                  <tr key={rowIndex}>{row.map((cell, cellIndex) => <td key={cellIndex}>{highlight(cell, query)}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        ),
      )}
    </div>
  );
}
