"use client";

import { useEffect, useMemo, useState } from "react";
import {
  api,
  getCode,
  setCode,
  statusLabel,
  statusTone,
  type Alert,
  type Health,
  type Investigation,
  type Scenario,
} from "@/lib/api";

// Short labels for the alert-type tiles. Unknown alert names fall back to their first letters.
const TILE: Record<string, { icon: string; label: string }> = {
  HighCPU: { icon: "CPU", label: "High CPU" },
  HighErrorRate: { icon: "5xx", label: "Error rate" },
  PodRestartingFrequently: { icon: "↻", label: "Restarts" },
  HighLatencyP95: { icon: "ms", label: "Latency" },
  PodOOMKilled: { icon: "OOM", label: "Out of memory" },
};

function tileFor(alertname: string) {
  return TILE[alertname] ?? { icon: alertname.slice(0, 3), label: alertname };
}

export default function Home() {
  const [health, setHealth] = useState<Health | null>(null);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [items, setItems] = useState<Investigation[]>([]);
  const [picked, setPicked] = useState("");
  const [kind, setKind] = useState("");
  const [code, setCodeState] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [firing, setFiring] = useState<Alert[]>([]);
  const inrRate = health?.usd_to_inr ?? 88;

  useEffect(() => {
    setCodeState(getCode());
    api.health().then(setHealth).catch((e) => setError(`API not reachable: ${e.message}`));
    api.scenarios().then((s) => {
      setScenarios(s);
      if (s.length) setPicked(s[0].id);
    }).catch(() => undefined);
    const load = () => {
      api.list().then(setItems).catch(() => undefined);
      api.firing().then(setFiring).catch(() => undefined);
    };
    load();
    const timer = setInterval(load, 4000);
    return () => clearInterval(timer);
  }, []);

  const kinds = useMemo(() => {
    const counts = new Map<string, number>();
    scenarios.forEach((s) => counts.set(s.alert.alertname, (counts.get(s.alert.alertname) ?? 0) + 1));
    return [...counts.entries()];
  }, [scenarios]);
  const shown = kind ? scenarios.filter((s) => s.alert.alertname === kind) : scenarios;

  function pickKind(name: string) {
    const next = name === kind ? "" : name;
    setKind(next);
    const first = next ? scenarios.find((s) => s.alert.alertname === next) : scenarios[0];
    if (first) setPicked(first.id);
  }

  async function start(alert?: Alert) {
    setBusy(true);
    setError("");
    try {
      setCode(code);
      const { id } = alert ? await api.startLive(alert) : await api.start(picked);
      window.location.assign(`/investigation/?id=${id}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  const current = scenarios.find((s) => s.id === picked);

  return (
    <>
      <section className="hero">
        <h1>Investigate.</h1>
        <div className="hero-side">
          <p>The best way to find a root cause: with cited evidence and a human in the loop.</p>
          <p className="more muted">
            The agent queries metrics, logs, traces and Kubernetes, and proposes one safe fix that runs only after you
            approve it.
          </p>
          {health && (
            <p className="mode">
              Mode: <b>{health.data_source}</b>
              {health.data_source === "replay" && " · recorded telemetry, live LLM calls"}
            </p>
          )}
        </div>
      </section>

      {health?.data_source === "replay" && kinds.length > 0 && (
        <div className="tiles" role="group" aria-label="Filter incidents by alert type">
          {kinds.map(([name, count]) => {
            const t = tileFor(name);
            return (
              <button
                key={name}
                className={`tile ${kind === name ? "active" : ""}`}
                aria-pressed={kind === name}
                onClick={() => pickKind(name)}
              >
                <span className="tile-icon" aria-hidden>
                  {t.icon}
                </span>
                {t.label}
                <small>{count} incidents</small>
              </button>
            );
          })}
        </div>
      )}

      {health?.data_source === "replay" && (
        <>
          <h2 className="section-title" id="start">
            <b>Start an investigation.</b> <span>Pick a recorded incident.</span>
          </h2>
          <section className="card">
            <div className="form-row">
              <label>
                Incident
                <select value={picked} onChange={(e) => setPicked(e.target.value)}>
                  {shown.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.alert.alertname} on {s.alert.service || "?"} ({s.id})
                    </option>
                  ))}
                </select>
              </label>
              {health.access_code_required && (
                <label>
                  Access code
                  <input
                    type="password"
                    value={code}
                    onChange={(e) => setCodeState(e.target.value)}
                    placeholder="from the project README"
                  />
                </label>
              )}
              <button className="primary" disabled={!picked || busy} onClick={() => start()}>
                {busy ? "Starting..." : "Start investigation"}
              </button>
            </div>
            {current && (
              <p className="alert-line">
                <span className={`sev sev-${current.alert.severity}`}>{current.alert.severity}</span>
                {current.alert.summary || current.alert.alertname}
              </p>
            )}
            <p className="muted small">
              The scenario name hints at the fault; the agent never sees it, only the alert and the telemetry.
            </p>
          </section>
        </>
      )}

      {health?.data_source === "live" && (
        <>
          <h2 className="section-title" id="start">
            <b>Firing alerts.</b> <span>Straight from the live lab cluster.</span>
          </h2>
          <section className="card">
            <p className="muted small">
              Inject a fault with <span className="mono">make inject SCENARIO=...</span>; its alert appears here within a
              few minutes. Approved fixes run for real against the lab cluster.
            </p>
            {firing.length === 0 && <p className="muted">No alerts are firing.</p>}
            <table className="list">
              <tbody>
                {firing.map((a) => (
                  <tr key={`${a.alertname}/${a.service}`}>
                    <td>
                      <span className={`sev sev-${a.severity}`}>{a.severity}</span>
                      {a.alertname} on <span className="mono">{a.service}</span>
                      <div className="muted small">{a.summary}</div>
                    </td>
                    <td>
                      <button className="primary" disabled={busy} onClick={() => start(a)}>
                        Investigate
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        </>
      )}

      {error && <p className="error">{error}</p>}

      <h2 className="section-title" id="recent">
        <b>Recent investigations.</b> <span>Every run, with its cost.</span>
      </h2>
      {items.length === 0 && <p className="empty">None yet. Start one above.</p>}
      <div className="shelf">
        {items.map((i) => (
          <a key={i.id} className="shelf-card" href={`/investigation/?id=${i.id}`}>
            <p className="eyebrow">{new Date(i.created_at).toLocaleString()}</p>
            <h4>
              {i.alert.alertname} on {i.alert.service}
            </h4>
            <span className="cause">{i.root_cause || "no root cause yet"}</span>
            <span>
              <span className={`pill tone-${statusTone(i.status)}`}>{statusLabel(i.status)}</span>
            </span>
            <div className="foot">
              <div>
                <div className="price">₹{(i.cost_usd * inrRate).toFixed(2)}</div>
                <div className="small muted">{i.steps} tool calls</div>
              </div>
              <span className="chev" aria-hidden>
                ›
              </span>
            </div>
          </a>
        ))}
      </div>
    </>
  );
}
