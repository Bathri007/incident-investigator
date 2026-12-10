"use client";

import { useEffect, useState } from "react";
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

export default function Home() {
  const [health, setHealth] = useState<Health | null>(null);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [items, setItems] = useState<Investigation[]>([]);
  const [picked, setPicked] = useState("");
  const [code, setCodeState] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [firing, setFiring] = useState<Alert[]>([]);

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
        <h1>Investigate a production alert</h1>
        <p>
          The agent triages the alert, forms hypotheses, queries metrics, logs, traces and
          Kubernetes, and only reports a root cause it can back with cited tool results. It may
          propose one safe fix, which runs only after you approve it.
        </p>
        {health && (
          <p className="muted small">
            Mode: <b>{health.data_source}</b>
            {health.data_source === "replay" &&
              " - telemetry recorded from real fault injections; the LLM calls are live."}
          </p>
        )}
      </section>

      {health?.data_source === "replay" && (
        <section className="card">
          <h2>Start a demo investigation</h2>
          <div className="form-row">
            <label>
              Incident
              <select value={picked} onChange={(e) => setPicked(e.target.value)}>
                {scenarios.map((s) => (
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
            The scenario name hints at the fault; the agent never sees it, only the alert and the
            telemetry.
          </p>
        </section>
      )}

      {health?.data_source === "live" && (
        <section className="card">
          <h2>Firing alerts (live cluster)</h2>
          <p className="muted small">
            Inject a fault with <span className="mono">make inject SCENARIO=...</span>; its alert appears here
            within a few minutes. Approved fixes run for real against the lab cluster.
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
      )}

      {error && <p className="error">{error}</p>}

      <section className="card">
        <h2>Recent investigations</h2>
        {items.length === 0 && <p className="muted">None yet.</p>}
        <table className="list">
          <tbody>
            {items.map((i) => (
              <tr key={i.id}>
                <td>
                  <a href={`/investigation/?id=${i.id}`}>
                    {i.alert.alertname} on {i.alert.service}
                  </a>
                  <div className="muted small">{new Date(i.created_at).toLocaleString()}</div>
                </td>
                <td>
                  <span className={`pill tone-${statusTone(i.status)}`}>{statusLabel(i.status)}</span>
                </td>
                <td className="mono small">{i.root_cause || "-"}</td>
                <td className="small muted">
                  {i.steps} steps - ${i.cost_usd.toFixed(3)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
