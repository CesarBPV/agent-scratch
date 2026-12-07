import type { ClaimStatus, Recommendation } from "../shared/api";

export const RECOMMENDATION: Record<Recommendation, string> = {
  approve: "Devolver",
  reject: "No procede",
  escalate: "Escalar",
};

export const STATUS: Record<ClaimStatus, string> = {
  received: "Recibido",
  analyzing: "Analizando",
  pending_review: "Por revisar",
  approved: "Aprobado",
  refunded: "Devuelto",
  rejected: "Rechazado",
  escalated: "Escalado",
  failed: "Falló el análisis",
};

export const FINDING: Record<string, string> = {
  duplicate: "Cobro duplicado",
  tariff_mismatch: "Monto distinto al tarifario",
  exempt: "Exonerado",
  not_requested: "Servicio no solicitado",
  not_applicable_tax: "ITF no aplica",
  not_a_bank_fee: "Impuesto, no comisión",
  out_of_window: "Fuera de plazo",
  already_refunded: "Ya devuelto",
  correct_charge: "Cobro correcto",
  unknown_tariff: "Sin tarifa",
  fee_not_found: "Cobro no encontrado",
  suspicious_text: "Texto sospechoso",
};

export const EVENT: Record<string, string> = {
  submitted: "Reclamo recibido",
  queued: "En cola",
  analysis_started: "Inicia el análisis",
  guardrail: "Control de seguridad",
  evidence: "Revisión de movimientos",
  rules: "Cálculo con el tarifario",
  retrieval: "Consulta de políticas",
  llm: "Análisis del caso",
  reconcile: "Contraste",
  decision: "Recomendación lista",
  analysis_failed: "Falló el análisis",
  review: "Revisión del analista",
  refund: "Devolución",
  letter: "Carta al cliente",
  retry: "Reintento",
};

export const label = (map: Record<string, string>, key: string | null | undefined) => (key ? map[key] ?? key : "—");
