"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import {
  api,
  statusLabel,
  statusTone,
  TERMINAL,
  type EvidenceItem,
  type Investigation,
  type StepEvent,
} from "@/lib/api";

export default function Page() {
  return (
    <Suspense fallback={<p className="muted">Loading...</p>}>
      <InvestigationView />
    </Suspense>
  );
}

const KIND_ICON: Record<string, string> = {
  node_start: ">",
  tool_call: "T",
  hypothesis: "H",
  verdict: "V",
  report: "R",
  escalation: "!",
  injection: "!",
  proposal: "?",
  approval: "A",
  executed: "X",
  blocked: "!",
  confirm: "C",
  rolled_back: "!",
  memory: "M",
  no_action: "-",
  allowed: "+",
  llm: "L",
  llm_error: "!",
  error: "!",
};

function InvestigationView() {
  const id = useSearchParams().get("id") ?? "";
  const [inv, setInv] = useState<Investigation | null>(null);
  const [events, setEvents] = useState<StepEvent[]>([]);
  const [focus, setFocus] = useState<string>("");
  const [showLlm, setShowLlm] = useState(false);
  const [error, setError] = useState("");
  const [inrRate, setInrRate] = useState(88);
  useEffect(() => {
    api.health().then((h) => setInrRate(h.usd_to_inr)).catch(() => {});
  }, []);

  const refresh = useCallback(() => {
    if (id) api.get(id).then(setInv).catch((e) => setError(e.message));
  }, [id]);

  useEffect(() => {
    if (!id) return;
    refresh();
    const source = new EventSource(api.eventsUrl(id));
    source.addEventListener("step", (msg) => {
      const event = JSON.parse((msg as MessageEvent).data) as StepEvent;
      setEvents((prev) => (prev.some((e) => e.seq === event.seq) ? prev : [...prev, event]));
    });
    source.addEventListener("status", (msg) => {
      const { status } = JSON.parse((msg as MessageEvent).data) as { status: string };
      refresh();
      if (TERMINAL.has(status)) source.close();
    });
    source.onerror = () => {
      // The server closes the stream when the investigation ends; reload final state.
      refresh();
    };
    return () => source.close();
  }, [id, refresh]);

  const evidence = useMemo(() => {
    const map = new Map<string, EvidenceItem>();
    inv?.report?.evidence_items?.forEach((e) => map.set(e.id, e));
    return map;
  }, [inv]);

  if (!id) return <p className="error">No investigation id in the address.</p>;
  if (!inv) return <p className="muted">{error || "Loading..."}</p>;

  const report = inv.report;
  const shown = events.filter((e) => showLlm || e.kind !== "llm");
  const running = ["queued", "investigating", "executing"].includes(inv.status);
  // Count live from the event stream; the stored totals arrive only when a phase ends.
  const liveSteps = events.filter((e) => e.kind === "tool_call").length;
  const liveCost = events.reduce((sum, e) => sum + (e.kind === "llm" ? Number(e.data.cost_usd ?? 0) : 0), 0);
  const steps = Math.max(inv.steps, liveSteps);
  const cost = Math.max(inv.cost_usd, liveCost);

  return (
    <>
      <a className="back" href="/">
        ‹ All investigations
      </a>
      <section className="inv-head">
        <div>
          <h1>
            {inv.alert.alertname} on <span className="svc">{inv.alert.service}</span>.
          </h1>
          <p className="muted">{inv.alert.summary}</p>
        </div>
        <div className="inv-meta">
          <span className={`pill tone-${statusTone(inv.status)}`}>
            {running && <span className="spinner" aria-hidden />}
            {statusLabel(inv.status)}
          </span>
          <div className="stats">
            <div className="stat">
              <b>{steps}</b>
              <span>tool calls</span>
            </div>
            <div className="stat">
              <b>₹{(cost * inrRate).toFixed(2)}</b>
              <span>cost</span>
            </div>
            <div className="stat">
              <b>{inv.source}</b>
              <span>mode</span>
            </div>
          </div>
        </div>
      </section>

      {inv.error && <p className="error">{inv.error}</p>}

      {inv.status === "awaiting_approval" && inv.proposal && (
        <ApprovalCard inv={inv} onDone={refresh} />
      )}

      <div className="grid">
        <section className="card">
          <div className="card-head">
            <h2>Timeline</h2>
            <label className="small muted">
              <input type="checkbox" checked={showLlm} onChange={(e) => setShowLlm(e.target.checked)} />{" "}
              show LLM calls
            </label>
          </div>
          <ol className="timeline">
            {shown.map((e) => (
              <li key={e.seq} className={`ev ev-${e.kind}`}>
                <span className="ev-icon" aria-hidden>
                  {KIND_ICON[e.kind] ?? "-"}
                </span>
                <div>
                  <div className="ev-meta">
                    {new Date(e.at).toLocaleTimeString()} - {e.node}
                  </div>
                  <div className="ev-msg">
                    {typeof e.data.evidence_id === "string" ? (
                      <button className="link" onClick={() => setFocus(e.data.evidence_id as string)}>
                        {e.message}
                      </button>
                    ) : (
                      e.message
                    )}
                  </div>
                </div>
              </li>
            ))}
            {running && <li className="ev muted">working...</li>}
          </ol>
        </section>

        <div className="stack">
          {report && (
            <section className={`card report ${report.escalated ? "report-escalated" : ""}`}>
              <h2>{report.escalated ? "Escalated - not proven" : "Root cause"}</h2>
              <p className="root">
                <span className="mono big">{report.service || "?"}</span>
                <span className="tag">{report.fault_type ?? "unknown"}</span>
                <span className="small muted">Confidence {(report.confidence * 100).toFixed(0)}%</span>
              </p>
              <p>{report.root_cause}</p>
              <h3>Evidence</h3>
              {report.evidence.length === 0 && <p className="muted small">No proven claims.</p>}
              <ul className="claims">
                {report.evidence.map((c, n) => (
                  <li key={n}>
                    <span className={c.supported ? "ok" : "bad"}>{c.supported ? "verified" : "unverified"}</span>{" "}
                    {c.claim}{" "}
                    <button className="link mono small" onClick={() => setFocus(c.evidence_id)}>
                      [{c.evidence_id}] &quot;{c.quote}&quot;
                    </button>
                  </li>
                ))}
              </ul>
              {report.faithfulness !== null && (
                <p className="small muted">
                  Evidence faithfulness: {(report.faithfulness * 100).toFixed(0)}% of claims match a tool result.
                </p>
              )}
              <p>
                <b>Proposed fix:</b> {report.proposed_fix}
              </p>
              {report.refusal && <p className="small muted">Guardrail: {report.refusal}</p>}
              <h3>Hypotheses</h3>
              <ul className="hyps">
                {report.hypotheses.map((h, n) => (
                  <li key={n}>
                    <span className={`hstatus h-${h.status}`}>{h.status}</span>{" "}
                    <span className="mono">
                      {h.service}/{h.fault_type}
                    </span>{" "}
                    <span className="muted small">{h.note || h.rationale}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}

          <section className="card">
            <h2>Evidence ({evidence.size})</h2>
            {evidence.size === 0 && <p className="muted small">Tool results appear here when the report is ready.</p>}
            {[...evidence.values()].map((e) => (
              <details key={e.id} open={focus === e.id} className={focus === e.id ? "focused" : ""}>
                <summary>
                  <span className="mono">[{e.id}]</span> {e.tool}
                  {e.untrusted && <span className="tag tag-warn">untrusted text</span>}
                  {!e.ok && <span className="tag tag-bad">failed</span>}
                </summary>
                <pre>{e.summary}</pre>
              </details>
            ))}
          </section>

          {inv.audit && inv.audit.length > 0 && (
            <section className="card">
              <h2>Write audit log</h2>
              <ul className="small">
                {inv.audit.map((a, n) => (
                  <li key={n}>
                    {new Date(a.at).toLocaleTimeString()} - {a.action} -{" "}
                    {a.executed ? "executed" : "blocked"}: {a.detail}
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      </div>
    </>
  );
}

function ApprovalCard({ inv, onDone }: { inv: Investigation; onDone: () => void }) {
  const p = inv.proposal!;
  const [name, setName] = useState("");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function decide(approved: boolean) {
    setBusy(true);
    setError("");
    try {
      await api.decide(inv.id, approved, name.trim(), comment, p.action_hash);
      onDone();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <section className="card approval">
      <h2>Approval needed</h2>
      <p>
        The agent proposes: <b className="mono">{p.describe}</b>
      </p>
      {p.why && <p className="muted">{p.why}</p>}
      {p.injection_attempts > 0 && (
        <p className="warn">
          Warning: {p.injection_attempts} line(s) in logs or events looked like instructions to the agent and were
          removed. Check the evidence before approving.
        </p>
      )}
      <div className="form-row">
        <label>
          Your name
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="on-call engineer" />
        </label>
        <label className="grow">
          Comment
          <input value={comment} onChange={(e) => setComment(e.target.value)} placeholder="optional" />
        </label>
        <button className="primary" disabled={busy || !name.trim()} onClick={() => decide(true)}>
          Approve
        </button>
        <button className="danger" disabled={busy || !name.trim()} onClick={() => decide(false)}>
          Reject
        </button>
      </div>
      {inv.source === "replay" ? (
        <p className="small muted">Replay mode: an approved fix is simulated, nothing real changes.</p>
      ) : (
        <p className="warn small">Live mode: approving runs this action on the cluster.</p>
      )}
      {error && <p className="error">{error}</p>}
    </section>
  );
}
