// Small typed client for the FastAPI backend.

export const API = process.env.NEXT_PUBLIC_API_URL ?? "";

export type Alert = { alertname: string; service: string; severity: string; summary: string };

export type Scenario = { id: string; title: string; alert: Alert };

export type Claim = { claim: string; evidence_id: string; quote: string; supported: boolean };

export type Hypothesis = {
  service: string;
  fault_type: string;
  confidence: number;
  rationale: string;
  status: "open" | "confirmed" | "rejected" | "unproven";
  note: string;
};

export type EvidenceItem = {
  id: string;
  tool: string;
  args: Record<string, unknown>;
  ok: boolean;
  untrusted: boolean;
  summary: string;
};

export type Report = {
  root_cause: string;
  service: string;
  fault_type: string | null;
  confidence: number;
  escalated: boolean;
  evidence: Claim[];
  faithfulness: number | null;
  proposed_fix: string;
  hypotheses: Hypothesis[];
  evidence_items?: EvidenceItem[];
  refusal?: string;
};

export type Proposal = {
  action: string;
  deployment: string;
  replicas: number | null;
  why: string;
  action_hash: string;
  describe: string;
  injection_attempts: number;
};

export type Investigation = {
  id: string;
  created_at: string;
  status: string;
  source: string;
  scenario_id: string;
  alert: Alert;
  report: Report | null;
  proposal: Proposal | null;
  cost_usd: number;
  steps: number;
  error: string;
  root_cause?: string;
  audit?: { at: string; action: string; executed: boolean; detail: string }[];
};

export type StepEvent = {
  seq: number;
  at: string;
  node: string;
  kind: string;
  message: string;
  data: Record<string, unknown>;
};

export type Health = {
  ok: boolean;
  data_source: string;
  access_code_required: boolean;
  usd_to_inr: number;
};

const CODE_KEY = "incident-access-code";

export function getCode(): string {
  return typeof window === "undefined" ? "" : localStorage.getItem(CODE_KEY) ?? "";
}

export function setCode(code: string): void {
  localStorage.setItem(CODE_KEY, code);
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", "X-Access-Code": getCode(), ...init?.headers },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* not JSON */
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => call<Health>("/api/health"),
  scenarios: () => call<Scenario[]>("/api/scenarios"),
  firing: () => call<Alert[]>("/api/alerts"),
  startLive: (alert: Alert) =>
    call<{ id: string }>("/api/investigations", {
      method: "POST",
      body: JSON.stringify({ alert }),
    }),
  list: () => call<Investigation[]>("/api/investigations"),
  get: (id: string) => call<Investigation>(`/api/investigations/${id}`),
  start: (scenarioId: string) =>
    call<{ id: string }>("/api/investigations", {
      method: "POST",
      body: JSON.stringify({ scenario_id: scenarioId }),
    }),
  decide: (id: string, approved: boolean, approver: string, comment: string, actionHash: string) =>
    call<{ status: string }>(`/api/investigations/${id}/approval`, {
      method: "POST",
      body: JSON.stringify({ approved, approver, comment, action_hash: actionHash }),
    }),
  eventsUrl: (id: string) => `${API}/api/investigations/${id}/events`,
};

export const TERMINAL = new Set([
  "reported", "escalated", "no_action", "rejected", "resolved", "resolved_unverified",
  "fix_failed", "blocked", "error",
]);

export function statusLabel(status: string): string {
  return (
    {
      queued: "Queued",
      investigating: "Investigating",
      awaiting_approval: "Waiting for approval",
      executing: "Applying fix",
      reported: "Root cause found",
      escalated: "Escalated to a human",
      no_action: "Root cause found - no automatic fix",
      rejected: "Fix rejected",
      resolved: "Resolved",
      resolved_unverified: "Fix applied (simulated)",
      fix_failed: "Fix did not help - rolled back",
      blocked: "Blocked by guardrail",
      error: "Error",
    }[status] ?? status
  );
}

export function statusTone(status: string): "run" | "wait" | "good" | "warn" | "bad" {
  if (["queued", "investigating", "executing"].includes(status)) return "run";
  if (status === "awaiting_approval") return "wait";
  if (["resolved", "resolved_unverified", "reported", "no_action"].includes(status)) return "good";
  if (["escalated", "rejected"].includes(status)) return "warn";
  return "bad";
}
