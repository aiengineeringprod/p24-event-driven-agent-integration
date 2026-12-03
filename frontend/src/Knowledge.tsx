import { ArrowRight, BookOpen, CheckCircle2, Code2, Layers, ShieldCheck } from "lucide-react";
import { glossary, tools } from "./knowledge-data";

export const CODE_TABS: [string, string][] = [
  ["outbox", "Transactional outbox: the change and the event commit together, then the relay"],
  ["consumer", "Idempotent consumer: dedup claim, effects, ack, retry and DLQ routing"],
  ["broker-port", "The broker port the relay and consumer depend on"],
  ["postgres-broker", "Default adapter: SKIP LOCKED leasing and compare-and-set transitions"],
  ["azure-broker", "Azure Service Bus adapter: publish and consume, tested with a fake client"],
  ["retry", "Exponential backoff with a cap and the attempt limit"],
  ["contracts", "Versioned event contracts and strict payload models"],
  ["handler-order-created", "One event type, one handler: order.created"],
  ["handler-payment-failed", "One event type, one handler: payment.failed"],
  ["handler-inventory-low", "One event type, one handler: inventory.low"],
];

/** Inline SVG: the outbox pattern. One transaction writes two rows; the relay moves the second. */
export function OutboxInfographic() {
  return (
    <figure className="infographic" aria-label="One transaction writes the change and the outbox row">
      <svg viewBox="0 0 900 190" role="img" aria-labelledby="outbox-title">
        <title id="outbox-title">A single transaction writes the business change and the outbox row, then the relay publishes</title>
        <rect x={30} y={36} width={250} height={110} rx={12} className="chunk-box" />
        <text x={50} y={72} className="infographic-caption">Producer transaction</text>
        <text x={50} y={96} className="infographic-caption">INSERT domain change</text>
        <text x={50} y={120} className="infographic-caption">INSERT outbox row</text>
        <rect x={330} y={36} width={230} height={110} rx={12} className="store-box" />
        <text x={350} y={72} className="infographic-caption">outbox_v1</text>
        <text x={350} y={96} className="infographic-caption">published_at IS NULL</text>
        <text x={350} y={120} className="infographic-caption">waits for the relay</text>
        <rect x={640} y={36} width={230} height={110} rx={12} className="chunk-box" />
        <text x={660} y={72} className="infographic-caption">Relay, then broker</text>
        <text x={660} y={96} className="infographic-caption">send, mark published</text>
        <text x={660} y={120} className="infographic-caption">same transaction</text>
        <line x1={280} y1={91} x2={330} y2={91} className="infographic-link" />
        <line x1={560} y1={91} x2={640} y2={91} className="infographic-link" />
        <circle r={6} className="infographic-dot"><animateMotion dur="4s" repeatCount="indefinite" path="M 280 91 L 640 91" /></circle>
        <text x={450} y={176} textAnchor="middle" className="infographic-caption">
          A crash before commit loses nothing. A crash after send is resent, and the broker dedups it.
        </text>
      </svg>
    </figure>
  );
}

/** Inline SVG: the crash case. The effect commits, the ack is lost, the redelivery is suppressed. */
export function CrashInfographic() {
  const steps = ["Commit effect + claim", "Crash before ack", "Lease expires", "Redelivered", "Claim found: ack only"];
  return (
    <figure className="infographic" aria-label="Timeline of a consumer that crashes after its commit">
      <svg viewBox="0 0 900 180" role="img" aria-labelledby="crash-title">
        <title id="crash-title">Timeline: commit, crash before ack, lease expiry, redelivery suppressed as a duplicate</title>
        <line x1={70} y1={70} x2={830} y2={70} className="flow-rail" />
        {steps.map((step, index) => {
          const x = 70 + index * 190;
          return <g key={step} className="infographic-node" style={{ animationDelay: `${index * 0.12}s` }}>
            <circle cx={x} cy={70} r={22} className={index === 1 ? "crash-dot" : "step-dot"} />
            <text x={x} y={76} textAnchor="middle" className="flow-icon">{index + 1}</text>
            <text x={x} y={118} textAnchor="middle" className="infographic-caption">{step}</text>
          </g>;
        })}
        <text x={450} y={164} textAnchor="middle" className="infographic-caption">
          Exactly one effect: the second delivery finds the claim committed with the effect.
        </text>
      </svg>
    </figure>
  );
}

/** Inline SVG: backoff bars for the first six attempts with the cap shown as a dashed line. */
export function RetryInfographic() {
  const delays = [1, 2, 4, 8, 16, 32].map((attempt) => Math.min(60, 2 ** (attempt - 1)));
  return (
    <figure className="infographic" aria-label="Retry delays double after each failed attempt, capped at 60 seconds">
      <svg viewBox="0 0 900 200" role="img" aria-labelledby="retry-title">
        <title id="retry-title">Backoff delays: 1, 2, 4, 8, 16 and 32 seconds, with a 60 second cap</title>
        {delays.map((delay, index) => {
          const height = delay * 2.4;
          const x = 80 + index * 130;
          return <g key={index} className="infographic-node" style={{ animationDelay: `${index * 0.1}s` }}>
            <rect x={x} y={160 - height} width={70} height={height} rx={6} className="lane lane-execute" />
            <text x={x + 35} y={150 - height} textAnchor="middle" className="infographic-caption">{delay}s</text>
            <text x={x + 35} y={182} textAnchor="middle" className="infographic-caption">attempt {index + 1}</text>
          </g>;
        })}
        <line x1={60} y1={160 - 60 * 2.4} x2={860} y2={160 - 60 * 2.4} strokeDasharray="6 6" className="infographic-link" />
        <text x={860} y={160 - 60 * 2.4 - 6} textAnchor="end" className="infographic-caption">cap 60s</text>
      </svg>
    </figure>
  );
}

export function Architecture() {
  return <div className="architecture" aria-label="Write, relay, deliver, apply, dead-letter">
    {[["01", "Write", "Change and outbox row commit together"], ["02", "Relay", "Outbox to broker, dedup on event ID"],
      ["03", "Deliver", "Lease, claim, effect, then ack"], ["04", "Recover", "Backoff, DLQ and replay"]].map(
      ([number, title, caption], index) => <div className="arch-pair" key={number}>
        <div className={`arch-node node-${index}`}><span>{number}</span><strong>{title}</strong><small>{caption}</small></div>
        {index < 3 && <ArrowRight className="flow-arrow" size={18} />}
      </div>)}
  </div>;
}

export default function Knowledge({ page, module, setModule, source, sourcePath }: {
  page: string; module: string; setModule: (module: string) => void; source: string; sourcePath: string;
}) {
  return <section className="fade-in">
    <div className="section-heading"><span className="eyebrow">KNOWLEDGE BASE / P24</span>
      <h1>{page}</h1><p>Event-driven integration: a transactional outbox, idempotent consumers, retries and a dead-letter queue.</p></div>
    {page === "About this Project" && <>
      <article className="hero knowledge-hero"><div><span className="pill">THEME / INTEGRATION</span>
        <h2>Publish what committed.<br />Apply each event once.</h2>
        <p>A producer writes its change and an outbox row in one transaction. A relay moves the row to the broker. A consumer claims each event ID once, applies its effect in the same transaction, then acknowledges. Failures retry with backoff, and then land in a dead-letter queue.</p></div>
        <ShieldCheck size={100} strokeWidth={1} /></article>
      <OutboxInfographic />
      <CrashInfographic />
      <div className="knowledge-grid">
        <article className="card"><Layers className="teal" /><h2>No lost events</h2>
          <p>The outbox row exists if and only if the change committed. A relay crash only causes a resend.</p></article>
        <article className="card"><CheckCircle2 className="teal" /><h2>No duplicate effects</h2>
          <p>The dedup claim and the effects commit together, keyed by consumer group and event ID.</p></article>
        <article className="card"><ShieldCheck className="teal" /><h2>Tenant from the key</h2>
          <p>Bodies cannot name a tenant or caller. Every read and replay is scoped to the key's tenant.</p></article>
        <article className="card"><BookOpen className="teal" /><h2>Honest limits</h2>
          <p>PostgreSQL is the tested broker. Azure Service Bus publish and consume are implemented and tested with a fake client, but not verified against a live namespace. No LLM is used here.</p></article>
      </div>
      <RetryInfographic />
      <Architecture />
    </>}
    {page === "Term Glossary" && <div className="glossary-grid">{glossary.map(([term, definition], index) =>
      <article className="card" key={term}><span className="term-number">{String(index + 1).padStart(2, "0")}</span>
        <h2>{term}</h2><p>{definition}</p></article>)}</div>}
    {page === "Tools & Frameworks" && <div className="tools-grid">{tools.map(([name, description, tag]) =>
      <article className="card tool-card" key={name}><span className="tag">{tag}</span><Layers size={24} className="teal" />
        <h2>{name}</h2><p>{description}</p></article>)}</div>}
    {page === "Code Explained" && <>
      <div className="card code-intro"><Code2 className="teal" /><div><h2>Read the code that is actually running</h2>
        <p>These are allowlisted backend modules, read from the API. Configuration and secrets are never exposed.</p></div></div>
      <div className="tabs" role="tablist">{CODE_TABS.map(([name]) =>
        <button key={name} className={module === name ? "selected" : ""} onClick={() => setModule(name)}>{name}</button>)}</div>
      <div className="code-caption">{CODE_TABS.find(([name]) => name === module)?.[1]}{sourcePath && <> · <code>{sourcePath}</code></>}</div>
      <pre className="source-code"><code>{source || "Connect to the API to load source."}</code></pre>
    </>}
  </section>;
}
