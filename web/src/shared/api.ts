// Cliente del BFF local. Los tipos reflejan lo que devuelve src/agent/infrastructure/ops/bff.py.

export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: string,
  ) {
    super(detail);
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const payload = await response.json();
      detail = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail ?? payload);
    } catch {
      /* sin cuerpo JSON */
    }
    throw new ApiError(response.status, detail);
  }
  return response.json() as Promise<T>;
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, body ?? {}),
  put: <T>(path: string, body: unknown) => request<T>("PUT", path, body),
};

// --- app del cliente -------------------------------------------------------------------------------------------------

export interface CustomerCard {
  id: string;
  full_name: string;
  first_name: string;
  segment: string;
  account_product: string;
  account_masked: string;
  card_product: string | null;
  card_masked: string | null;
  available_balance: number;
}

export interface ClaimBrief {
  id: string;
  status: string;
  status_label: string;
}

export interface Fee {
  id: string;
  customer_id: string;
  date: string;
  concept: string;
  description: string;
  amount: number;
  currency: string;
  channel: string;
  operation_id: string | null;
  status: "charged" | "refunded";
  refunded_amount: number;
  claim: ClaimBrief | null;
}

export interface Movement {
  id: string;
  date: string;
  description: string;
  amount: number;
  kind: "operation" | "fee";
}

export interface CustomerClaim {
  id: string;
  fee_id: string;
  fee_description: string;
  fee_amount: number;
  fee_date: string | null;
  reason: string;
  channel: string;
  status: string;
  status_label: string;
  step: number;
  created_at: string;
  due_on: string;
  final: boolean;
  letter: string | null;
  refund_amount: number | null;
  resolved_at: string | null;
}

// --- backoffice ------------------------------------------------------------------------------------------------------

export type Recommendation = "approve" | "reject" | "escalate";
export type ClaimStatus =
  | "received"
  | "analyzing"
  | "pending_review"
  | "approved"
  | "refunded"
  | "rejected"
  | "escalated"
  | "failed";

export interface InboxRow {
  id: string;
  customer_id: string;
  customer_name: string;
  fee_id: string;
  fee_description: string;
  fee_amount: number;
  channel: string;
  status: ClaimStatus;
  created_at: string;
  due_on: string;
  sla_business_days: number | null;
  attempts: number;
  last_error: string;
  recommendation: Recommendation | null;
  refund_amount: number | null;
  confidence: number | null;
  agreement: boolean | null;
  blocked: string | null;
  findings: string[];
  review_action: string | null;
  agreed_with_ai: boolean | null;
}

export interface Finding {
  kind: string;
  detail: string;
  refundable_amount: number;
  source: string | null;
}

export interface Citation {
  source: string;
  section: string;
  chunk_id: string;
}

export interface Usage {
  models: string[];
  llm_calls: number;
  latency_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
}

export interface Decision {
  recommendation: Recommendation;
  refund_amount: number;
  currency: string;
  confidence: number;
  findings: Finding[];
  reasoning: string;
  customer_letter: string;
  citations: Citation[];
  context: { source: string; section: string; content: string; chunk_id: string }[];
  rules_recommendation: Recommendation;
  llm_recommendation: Recommendation | null;
  agreement: boolean;
  reason_matches_evidence: boolean | null;
  expected_amount: number | null;
  blocked: string | null;
  usage: Usage;
  duration_ms: number;
  agent_version: string;
  analyzed_at: string | null;
  trace_id: string;
}

export interface Review {
  analyst: string;
  action: Recommendation;
  refund_amount: number;
  note: string;
  customer_letter: string;
  reviewed_at: string;
  agreed_with_ai: boolean | null;
  amount_edited: boolean;
}

export interface Claim {
  id: string;
  customer_id: string;
  fee_id: string;
  reason: string;
  channel: string;
  status: ClaimStatus;
  created_at: string;
  updated_at: string;
  due_on: string;
  attempts: number;
  last_error: string;
  decision: Decision | null;
  review: Review | null;
  resolution: { refund_id: string; amount: number; channel: string; executed_at: string } | null;
  fee_description: string;
  fee_amount: number;
  fee_date: string | null;
  customer_name: string;
}

export interface CaseEvent {
  id: string;
  claim_id: string;
  at: string;
  kind: string;
  summary: string;
  duration_ms: number;
  data: Record<string, unknown>;
}

export interface CaseView {
  claim: Claim;
  customer: (CustomerCard & { paper_statement_opt_in: boolean; monthly_avg_balance: Record<string, number>; document_masked: string }) | null;
  fee: Fee | null;
  related_fees: { id: string; date: string; description: string; amount: number; status: string; operation_id: string | null }[];
  events: CaseEvent[];
  sla_business_days: number | null;
}

export interface Kpis {
  generated_at: string;
  operations: {
    total: number;
    open: number;
    pending_review: number;
    escalated: number;
    failed: number;
    closed: number;
    received_24h: number;
    avg_minutes_to_recommendation: number | null;
    avg_hours_to_resolution: number | null;
    sla_compliance: number | null;
    overdue: number;
    due_in_3_business_days: number;
    refunded_amount: number;
    refunded_count: number;
    by_status: Record<string, number>;
  };
  quality: {
    analyst_agreement: number | null;
    reviewed: number;
    amount_edit_rate: number | null;
    rules_llm_agreement: number | null;
    ai_escalation_rate: number | null;
    guardrail_blocks: number;
    avg_confidence: number | null;
    recommendations: Record<string, number>;
  };
  efficiency: {
    analyzed: number;
    analyzed_last_hour: number;
    analyzed_24h: number;
    p50_analysis_ms: number | null;
    p95_analysis_ms: number | null;
    prompt_tokens: number;
    completion_tokens: number;
    tokens_per_case: number | null;
    cost_total: number | null;
    cost_per_case: number | null;
  };
  daily: { day: string; received: number; analyzed: number; reviewed: number; refunded: number; tokens: number }[];
  queue: { claims: number | null; evals: number | null };
}

export interface Telemetry {
  available: boolean;
  error?: string;
  usage?: { day: string; span: string; calls: number; errors: number; input_tokens: number; output_tokens: number; p50_ms: number; p95_ms: number }[];
  guardrails?: { day: string; layer: string; checks: number; blocked: number }[];
  exceptions?: { exception_type: string; outer: string; occurrences: number; last_seen: string }[];
  dependencies?: { target: string; calls: number; failures: number; p95_ms: number }[];
}

export interface AnalysisRow {
  claim_id: string;
  analyzed_at: string | null;
  recommendation: Recommendation;
  rules: Recommendation;
  llm: Recommendation | null;
  agreement: boolean;
  confidence: number;
  duration_ms: number;
  llm_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  models: string[];
  blocked: string | null;
  agent_version: string;
  trace_id: string;
  attempts: number;
  status: ClaimStatus;
}

export interface Span {
  timestamp: string;
  itemType: string;
  name: string;
  id: string;
  parent: string;
  duration: number | null;
  success: string;
  resultCode: string;
  type: string;
  target: string;
  message: string;
  outerMessage: string;
  customDimensions: string | Record<string, string> | null;
}

export interface EvalRun {
  id: string;
  kind: "offline" | "online";
  trigger: "manual" | "scheduled";
  status: "queued" | "running" | "done" | "failed";
  requested_by: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  total: number;
  done: number;
  agent_url: string;
  agent_version: string;
  model: string;
  metrics: Record<string, number>;
  breakdown: Record<string, Record<string, number>>;
  regressions: string[];
  error: string;
}

export interface EvalResult {
  id: string;
  case_id: string;
  scenario: string;
  expected_recommendation: Recommendation | null;
  actual_recommendation: Recommendation | null;
  expected_amount: number | null;
  actual_amount: number | null;
  expected_findings: string[];
  actual_findings: string[];
  recommendation_ok: boolean | null;
  amount_ok: boolean | null;
  findings_ok: boolean | null;
  agreement: boolean | null;
  groundedness: number | null;
  judge_reasoning: string;
  latency_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  passed: boolean;
  error: string;
}

export interface EvalSchedule {
  offline_enabled: boolean;
  offline_time: string;
  online_enabled: boolean;
  online_time: string;
  online_window_days: number;
  online_judge_sample: number;
  last_offline: string | null;
  last_online: string | null;
}

export interface AgentStatus {
  reachable: boolean;
  url: string;
  version?: string;
  domain?: string;
  chat_model?: string;
  claims_model?: string;
  error?: string;
}

export interface ChatAnswer {
  session_id: string;
  intent: string;
  answer: string;
  citations: Citation[];
  tools: { call: { name: string; arguments: Record<string, unknown> }; status: string }[];
  usage: Usage;
}

// --- base de conocimiento ---------------------------------------------------------------------------------------------

export interface KnowledgeDocument {
  source: string;
  doc_type: string;
  products: string[];
  chunks: number;
  characters: number;
  sections: string[];
  valid_from: string | null;
  valid_until: string | null;
  in_force: boolean;
  has_file: boolean;
}

export interface KnowledgeChunk {
  id: string;
  section: string;
  content: string;
  doc_type: string;
  product: string | null;
  valid_from: string | null;
  valid_until: string | null;
  in_force: boolean;
}

export interface KnowledgeHit {
  score: number;
  source: string;
  chunk: KnowledgeChunk;
}
