import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import {
  Activity, BookOpen, Braces, ChevronRight, CircleHelp, Code2, ExternalLink, FileText,
  Layers, ListChecks, LogOut, Radio, RotateCcw, Send, ShieldCheck, Workflow, X,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import Flow from "./Flow";
import Knowledge from "./Knowledge";
import Quiz from "./Quiz";
import BookLink from "./BookLink";
import {
  canEmit, canOperate, defaultPayload, describeTick, dlqReasonLabel, EVENT_TYPES, FAULTS, formatTime,
  messageTone, outcomeLabel, validateEmit,
} from "./logic";
import type {
  ApiOperation, DeliveryView, EffectView, EventType, EventView, Fault, MessageView, PipelineStatus,
  ReplayResult, Role, Session, TickResult,
} from "./types";

const KNOWLEDGE_PAGES: { label: string; icon: LucideIcon }[] = [
  { label: "About this Project", icon: FileText },
  { label: "From the Book", icon: BookOpen },
  { label: "Code Explained", icon: Code2 },
  { label: "Tools & Frameworks", icon: Layers },
  { label: "Term Glossary", icon: BookOpen },
  { label: "API Explorer", icon: Braces },
];
const message = (failure: unknown, fallback: string) => (failure instanceof Error ? failure.message : fallback);
const POLL_MS = 1200;

const EMPTY_STATUS: PipelineStatus = {
  broker: "postgres", outbox_pending: 0, outbox_published: 0, broker_ready: 0, broker_leased: 0,
  broker_acked: 0, dead_letters: 0, effects: 0, duplicates_suppressed: 0, retries_scheduled: 0,
};

function StateBadge({ state }: { state: string }) {
  return <span className={`status ${messageTone(state as MessageView["state"])}`}><span />{state}</span>;
}

export default function App() {
  const [page, setPage] = useState("Event Flow");
  const [key, setKey] = useState("");
  const [keyDraft, setKeyDraft] = useState("");
  const [session, setSession] = useState<Session | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<PipelineStatus | null>(null);
  const [events, setEvents] = useState<EventView[]>([]);
  const [dlq, setDlq] = useState<MessageView[]>([]);
  const [effects, setEffects] = useState<EffectView[]>([]);
  const [deliveries, setDeliveries] = useState<DeliveryView[]>([]);
  const [lastTick, setLastTick] = useState<TickResult | null>(null);
  const [eventType, setEventType] = useState<EventType>("order.created");
  const [fault, setFault] = useState<Fault>("none");
  const [purpose, setPurpose] = useState("Customer placed a paid order");
  const [correlationId, setCorrelationId] = useState("checkout-7f3a9c21");
  const [payloadText, setPayloadText] = useState(defaultPayload("order.created"));
  const [module, setModule] = useState("outbox");
  const [source, setSource] = useState("");
  const [sourcePath, setSourcePath] = useState("");
  const [operations, setOperations] = useState<ApiOperation[]>([]);
  const [swagger, setSwagger] = useState(false);

  const api = useCallback(async <T,>(path: string, init?: RequestInit): Promise<T> => {
    const response = await fetch(path, {
      ...init,
      headers: { "Content-Type": "application/json", "X-API-Key": key, ...init?.headers },
    });
    const data = response.status === 204 ? null : await response.json();
    if (!response.ok) throw new Error(`${data?.error?.code || response.status}: ${data?.error?.message || "Request failed"}`);
    return data as T;
  }, [key]);

  const role: Role | undefined = session?.role;

  // Poll the server's counts. The UI never invents a count; the animation follows the status.
  useEffect(() => {
    if (!session) return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const [nextStatus, recent, dead, effectRows, log] = await Promise.all([
          api<PipelineStatus>("/api/v1/pipeline/status"),
          api<EventView[]>("/api/v1/events?limit=8"),
          api<MessageView[]>("/api/v1/dlq"),
          api<EffectView[]>("/api/v1/effects?limit=20"),
          api<DeliveryView[]>("/api/v1/delivery-log?limit=40"),
        ]);
        if (!disposed) {
          setStatus(nextStatus); setEvents(recent); setDlq(dead); setEffects(effectRows); setDeliveries(log);
        }
      } catch (failure) {
        if (!disposed) setError(message(failure, "Refresh failed"));
      }
      if (!disposed) timer = setTimeout(() => { void tick(); }, POLL_MS);
    };
    void tick();
    return () => { disposed = true; clearTimeout(timer); };
  }, [api, session]);

  useEffect(() => {
    if (page !== "Code Explained" || !session) return;
    let disposed = false;
    setSource("");
    api<{ source: string; path: string }>(`/api/v1/code/${module}`).then((result) => {
      if (!disposed) { setSource(result.source); setSourcePath(result.path); }
    }).catch((failure: unknown) => { if (!disposed) setError(message(failure, "Source loading failed")); });
    return () => { disposed = true; };
  }, [api, module, page, session]);

  useEffect(() => {
    if (page !== "API Explorer") return;
    let disposed = false;
    fetch("/openapi.json").then((response) => response.json()).then((schema: { paths: Record<string, Record<string, { summary?: string }>> }) => {
      if (!disposed) setOperations(Object.entries(schema.paths).flatMap(([path, methods]) =>
        Object.entries(methods).filter(([method]) => ["get", "post", "delete"].includes(method))
          .map(([method, operation]) => ({ path, method: method as ApiOperation["method"], summary: operation.summary || path }))));
    }).catch((failure: unknown) => { if (!disposed) setError(message(failure, "OpenAPI loading failed")); });
    return () => { disposed = true; };
  }, [page]);

  const connect = async (event: FormEvent) => {
    event.preventDefault(); setBusy(true); setError("");
    try {
      const response = await fetch("/api/v1/session", { headers: { "X-API-Key": keyDraft } });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error?.message || "Connection failed");
      setKey(keyDraft); setKeyDraft(""); setSession(result as Session);
      setPage(result.role === "operator" ? "Dead Letters" : "Event Flow");
    } catch (failure) { setError(message(failure, "Connection failed")); }
    finally { setBusy(false); }
  };

  const emit = async (event: FormEvent) => {
    event.preventDefault();
    const problem = validateEmit({ purpose, correlationId, payloadText });
    if (problem) { setError(problem); return; }
    setBusy(true); setError(""); setNotice("");
    try {
      const body = { event_type: eventType, schema_version: "1", correlation_id: correlationId, purpose,
        payload: JSON.parse(payloadText), fault };
      const view = await api<EventView>("/api/v1/events", {
        method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() }, body: JSON.stringify(body),
      });
      setNotice(`Event ${view.event_id.slice(0, 8)} written to the outbox in the same transaction as the change.`);
    } catch (failure) { setError(message(failure, "Emit failed")); }
    finally { setBusy(false); }
  };

  const runTick = async () => {
    setBusy(true); setError("");
    try {
      const result = await api<TickResult>("/api/v1/pipeline/tick", { method: "POST" });
      setLastTick(result);
    } catch (failure) { setError(message(failure, "Tick failed")); }
    finally { setBusy(false); }
  };

  const replay = async (id?: number) => {
    setBusy(true); setError(""); setNotice("");
    try {
      const path = id === undefined ? "/api/v1/dlq/replay" : `/api/v1/dlq/${id}/replay`;
      const result = await api<ReplayResult>(path, { method: "POST" });
      setNotice(`Replayed ${result.replayed} message(s). The next pass will deliver them.`);
    } catch (failure) { setError(message(failure, "Replay failed")); }
    finally { setBusy(false); }
  };

  const nav = (label: string, Icon: LucideIcon, sub = false) => <button key={label}
    className={`nav-item ${page === label ? "active" : ""} ${sub ? "sub" : ""}`}
    aria-current={page === label ? "page" : undefined} onClick={() => setPage(label)}>
    <Icon size={17} /><span>{label}</span>{page === label && <span className="nav-indicator" />}</button>;
  const current = status ?? EMPTY_STATUS;

  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-icon"><Workflow size={23} /></div><div>AGENT<span>ENGINEERING LABS</span></div></div>
      <div className="project-switch"><span className="project-icon">24</span><div>Event Integration<small>Volume 05 / Project 24</small></div><ChevronRight size={15} /></div>
      <nav aria-label="Main navigation">
        <span className="nav-label">WORKSPACE</span>
        {nav("Event Flow", Radio)}
        {nav("Dead Letters", ListChecks)}
        {nav("Delivery Log", Activity)}
        <span className="nav-label knowledge-label"><BookOpen size={13} /> KNOWLEDGE BASE</span>
        {KNOWLEDGE_PAGES.map(({ label, icon }) => nav(label, icon, true))}
      </nav>
      <div className="sidebar-bottom">
        {nav("Check My Understanding", CircleHelp)}
        <div className="environment"><span className={`connection-dot ${session ? "online" : ""}`} />
          <div>{session ? "Connected workspace" : "Workspace disconnected"}<small>{session ? `${session.tenant_id} / ${session.role}` : "Connect with your API key"}</small></div>
          {session && <button className="icon-button" aria-label="Disconnect" onClick={() => {
            setKey(""); setSession(null); setStatus(null); setEvents([]); setDlq([]); setEffects([]); setDeliveries([]);
          }}><LogOut size={15} /></button>}</div>
      </div>
    </aside>
    <div className="main-shell">
      <header className="topbar"><div>Projects <ChevronRight size={13} /> <span>P24</span><ChevronRight size={13} /><strong>{page}</strong></div>
        <span className="top-label"><ShieldCheck size={14} /> Tenant from key</span></header>
      <main>
        {error && <div className="error-banner" role="alert">{error}<button aria-label="Dismiss error" onClick={() => setError("")}><X size={16} /></button></div>}
        {!session && <form className="connection-card card" onSubmit={(event) => { void connect(event); }}>
          <div><strong>Connect to your learning workspace</strong><p>Use a producer, operator or auditor key from your local .env. The key stays in memory and is cleared on refresh.</p></div>
          <label className="sr-only" htmlFor="api-key">API key</label>
          <input id="api-key" type="password" autoComplete="off" placeholder="Enter your API key" value={keyDraft} onChange={(event) => setKeyDraft(event.target.value)} required />
          <button className="primary" disabled={busy}>{busy ? "Connecting..." : "Connect"}</button>
        </form>}
        {notice && <div className="notice" role="status">{notice}</div>}

        {page === "Event Flow" && <section className="fade-in">
          <div className="page-title"><div><span className="eyebrow">PROJECT 24 / INTEGRATION</span><h1>Publish what committed. Apply each event once.</h1>
            <p>Emit a versioned event and watch it move through the outbox, the broker and the consumer. Faults send messages to the dead-letter queue, where replay is an operator action.</p></div>
            <span className="chapter-tag"><Radio size={14} /> {session ? current.broker : "postgres"} broker</span></div>
          <div className="stat-grid">
            {[["OUTBOX PENDING", current.outbox_pending, "Waiting for the relay"], ["IN BROKER", current.broker_ready + current.broker_leased, "Ready or leased"],
              ["APPLIED", current.effects, "Effects committed once"], ["DUPLICATES", current.duplicates_suppressed, "Suppressed by dedup"],
              ["DEAD LETTERS", current.dead_letters, "Need inspection"]].map(([label, value, caption]) =>
              <article className="stat-card" key={String(label)}><span>{String(label)}</span><strong>{String(value).padStart(2, "0")}</strong><small>{String(caption)}</small></article>)}
          </div>
          <div className="card ev-flow-card"><div className="card-heading"><div><span className="eyebrow">LIVE FLOW</span><h2>Producer, outbox, broker, consumer, DLQ</h2></div>
            <span className="tag">{session ? `${session.role} view` : "Idle"}</span></div>
            <Flow status={session ? status : null} />
            <div className="ev-actions">
              <button className="secondary" disabled={!session || busy || !canOperate(role)} onClick={() => { void runTick(); }}><Radio size={14} /> Run one pass now</button>
              <button className="secondary" disabled={!session || busy || !canOperate(role) || current.dead_letters === 0} onClick={() => { void replay(); }}><RotateCcw size={14} /> Replay all dead letters</button>
              <p className="muted small" role="status" aria-live="polite">{describeTick(lastTick)}</p>
            </div>
          </div>
          <div className="lab-grid">
            <article className="card configuration">
              <div className="card-heading"><div><span className="eyebrow">01 / EMIT</span><h2>New event</h2></div><Send size={20} className="teal" /></div>
              {session && !canEmit(role) && <div className="notice">Your role ({role}) cannot emit events. Use a producer key.</div>}
              <form onSubmit={(event) => { void emit(event); }} className="ingest-form">
                <label>Event type<select aria-label="Event type" value={eventType} onChange={(event) => {
                  const next = event.target.value as EventType; setEventType(next); setPayloadText(defaultPayload(next));
                }}>{EVENT_TYPES.map((type) => <option key={type} value={type}>{type}</option>)}</select></label>
                <label>Purpose<input aria-label="Purpose" value={purpose} maxLength={200} onChange={(event) => setPurpose(event.target.value)} /></label>
                <label>Correlation ID<input aria-label="Correlation ID" value={correlationId} maxLength={64} onChange={(event) => setCorrelationId(event.target.value)} /></label>
                <label>Payload (JSON)<textarea aria-label="Payload" rows={6} value={payloadText} onChange={(event) => setPayloadText(event.target.value)} /></label>
                {session?.faults_enabled && <label>Fault injection (fixture only)<select aria-label="Fault injection" value={fault} onChange={(event) => setFault(event.target.value as Fault)}>
                  {FAULTS.map((value) => <option key={value} value={value}>{value === "none" ? "none" : value === "transient" ? "transient: fails once, then retried" : "poison: permanent, goes to DLQ"}</option>)}
                </select></label>}
                <button className="primary" disabled={!session || busy || !canEmit(role)}><Send size={14} /> {busy ? "Working..." : "Emit event"}</button>
              </form>
              <div className="boundary-note"><ShieldCheck size={15} /><p>Payloads are untrusted data. Unknown fields are rejected, and the tenant comes from your key, never from the body.</p></div>
            </article>
            <article className="card evidence-panel">
              <div className="card-heading"><div><span className="eyebrow">RECENT EVENTS</span><h2>Outbox rows in this tenant</h2></div></div>
              {events.length === 0 ? <div className="empty"><Activity /><h3>No events yet</h3><p>Emit one to watch the flow.</p></div> :
                <table><thead><tr><th>Event</th><th>Published</th><th>Time</th></tr></thead><tbody>
                  {events.map((item) => <tr key={item.event_id}>
                    <td><code>{item.event_type}</code><small>{item.event_id.slice(0, 8)} · {item.purpose}</small></td>
                    <td>{item.published_at ? "yes" : "pending"}</td>
                    <td>{formatTime(item.occurred_at)}</td></tr>)}</tbody></table>}
            </article>
          </div>
        </section>}

        {page === "Dead Letters" && <section className="fade-in">
          <div className="section-heading"><span className="eyebrow">RETRIES EXHAUSTED / PERMANENT ERRORS</span><h1>Dead Letters</h1>
            <p>Messages that cannot be applied as they are. Inspect the reason first. Replay only after the cause is fixed; a poison message fails again.</p></div>
          {dlq.length === 0 ? <div className="empty card"><ListChecks /><h3>No dead letters</h3><p>Emit a poison event on the Event Flow page to see one here.</p></div> :
            <div className="hit-list">{dlq.map((item) => <article className="card hit-card" key={item.id}>
              <div className="card-heading"><div><span className="eyebrow">MESSAGE {item.id} / {item.event_id.slice(0, 8)}</span><h2>{item.event_type}</h2></div><StateBadge state={item.state} /></div>
              <p>{dlqReasonLabel(item.dead_reason)}</p>
              <p className="muted small">Attempts {item.attempts} of {item.max_attempts}. Last error: {item.last_error ?? "none"}.</p>
              <button className="secondary" disabled={!session || busy || !canOperate(role)} onClick={() => { void replay(item.id); }}>
                <RotateCcw size={14} /> Replay this message</button>
            </article>)}</div>}
        </section>}

        {page === "Delivery Log" && <section className="fade-in">
          <div className="section-heading"><span className="eyebrow">EVERY DECISION / APPEND-ONLY</span><h1>Delivery Log</h1>
            <p>Each consumer decision is one row: applied once, duplicate suppressed, retry scheduled, dead-lettered, or an ack lost to an unknown outcome.</p></div>
          <div className="history-layout">
            <article className="card history-table">
              <div className="card-heading"><div><span className="eyebrow">DELIVERIES</span><h2>Consumer outcomes</h2></div></div>
              {deliveries.length === 0 ? <div className="empty"><Activity /><h3>No deliveries</h3><p>Run a pass to create entries.</p></div> :
                <table><thead><tr><th>Outcome</th><th>Attempt</th><th>Detail</th><th>Time</th></tr></thead><tbody>
                  {deliveries.map((row) => <tr key={row.id}><td>{outcomeLabel(row.outcome)}</td><td>{row.attempt}</td><td className="small">{row.detail}</td><td>{formatTime(row.created_at)}</td></tr>)}
                </tbody></table>}
            </article>
            <article className="card evidence-panel">
              <div className="card-heading"><div><span className="eyebrow">EFFECTS</span><h2>Committed once each</h2></div></div>
              {effects.length === 0 ? <p className="muted">No effects yet.</p> :
                <ul className="chunk-list">{effects.map((row) => <li key={row.id}>
                  <span className="chunk-index">+</span>
                  <div><small>{row.kind} / {row.agent} / {row.consumer}</small><p>{row.subject}</p></div>
                </li>)}</ul>}
            </article>
          </div>
        </section>}

        {page === "API Explorer" && <section className="fade-in">
          <div className="page-title"><div><span className="eyebrow">VERSIONED CONTRACTS / OPENAPI 3.1</span><h1>API Explorer</h1><p>Every operation below is loaded from the running backend's OpenAPI schema.</p></div>
            <a className="secondary" href="/docs" target="_blank" rel="noreferrer">Open Swagger <ExternalLink size={14} /></a></div>
          <div className="notice">Send X-API-Key on protected routes. Producers emit, operators tick and replay, auditors read.</div>
          <div className="api-list">{operations.map((operation) => <article className="card api-row" key={`${operation.method}${operation.path}`}>
            <span className={`http-method ${operation.method}`}>{operation.method.toUpperCase()}</span><div><code>{operation.path}</code><p>{operation.summary}</p></div><Braces size={18} className="muted" />
          </article>)}</div>
          <button className="primary" onClick={() => setSwagger(!swagger)}>{swagger ? "Hide" : "Show"} interactive Swagger</button>
          {swagger && <iframe className="swagger-frame" title="Interactive Swagger API documentation" src="/docs" />}
          <div className="knowledge-grid api-examples"><article className="card"><h2>Emit an event</h2><pre>{JSON.stringify({
            event_type: "order.created", schema_version: "1", correlation_id: "checkout-7f3a9c21",
            purpose: "Customer placed a paid order", payload: { order_id: "ord-1042", amount_cents: 12500, currency: "USD" },
          }, null, 2)}</pre><p className="muted small">Send an Idempotency-Key header. The tenant comes from the key.</p></article>
          <article className="card"><h2>Actionable failure codes</h2>
            <p><b>401</b> AUTHENTICATION_REQUIRED</p><p><b>403</b> ROLE_REQUIRED</p><p><b>404</b> NOT_FOUND / MODULE_NOT_ALLOWED</p>
            <p><b>409</b> IDEMPOTENCY_CONFLICT / STATE_CONFLICT</p><p><b>422</b> VALIDATION_FAILED / SIMULATION_NOT_ALLOWED</p>
            <p><b>503</b> DEPENDENCY_UNAVAILABLE</p><p>Every error carries request_id for correlation.</p></article></div>
        </section>}

        {KNOWLEDGE_PAGES.some(({ label }) => label === page) && page !== "API Explorer" && <Knowledge page={page} module={module} setModule={setModule} source={source} sourcePath={sourcePath} />}
        {page === "From the Book" && <BookLink />}
        {page === "Check My Understanding" && <Quiz />}
        <footer><span>P24 / Event-Driven Agent Integration</span><span>Learning project. Fixture mode by default. Live Azure not verified.</span></footer>
      </main>
    </div>
  </div>;
}
