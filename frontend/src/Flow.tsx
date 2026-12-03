import { flowCounts, FLOW_NODES, nodeActivity } from "./logic";
import type { FlowNode } from "./logic";
import type { PipelineStatus } from "./types";

const X: Record<FlowNode, number> = { Producer: 90, Outbox: 270, Broker: 450, Consumer: 630, DLQ: 810 };
const Y = 96;

/**
 * Animated event flow: producer, outbox, broker, consumer, DLQ. Counts come from the live status.
 * Particles run along an edge only while it carries work. CSS and the reduced-motion media query
 * stop the particles and the pulses for users who ask for less motion.
 */
export default function Flow({ status }: { status: PipelineStatus | null }) {
  const counts = flowCounts(status);
  const label = `Event flow: ${counts.emitted} written to the outbox, ${counts.inBroker} waiting in the broker, ${counts.applied} applied, ${counts.dead} in the dead-letter queue`;
  const edges: { from: FlowNode; to: FlowNode; text: string; active: boolean; alert?: boolean }[] = [
    { from: "Producer", to: "Outbox", text: `${counts.emitted} written`, active: counts.emitted > 0 },
    { from: "Outbox", to: "Broker", text: `${counts.relayPending} to relay`, active: counts.relayPending > 0 },
    { from: "Broker", to: "Consumer", text: `${counts.inFlight} in flight`, active: counts.inFlight > 0 },
    { from: "Consumer", to: "DLQ", text: `${counts.dead} dead`, active: counts.dead > 0, alert: true },
  ];
  const subtitle: Record<FlowNode, string> = {
    Producer: "POST /events", Outbox: "same transaction", Broker: "ready + leased",
    Consumer: `${counts.applied} applied`, DLQ: "replay to retry",
  };
  return (
    <figure className="ev-flow" aria-label={label} data-testid="event-flow">
      <svg viewBox="0 0 900 230" role="img" aria-labelledby="ev-flow-title">
        <title id="ev-flow-title">{label}</title>
        {edges.map((edge) => {
          const x1 = X[edge.from] + 34, x2 = X[edge.to] - 34;
          return (
            <g key={`${edge.from}-${edge.to}`} className={`ev-edge ${edge.active ? "ev-edge-active" : ""} ${edge.alert && edge.active ? "ev-edge-alert" : ""}`}>
              <line x1={x1} y1={Y} x2={x2} y2={Y} />
              <text x={(x1 + x2) / 2} y={Y - 14} textAnchor="middle" className="ev-edge-label">{edge.text}</text>
              {edge.active && <circle r={5} className="ev-particle" aria-hidden="true">
                <animateMotion dur={edge.alert ? "3.2s" : "2.4s"} repeatCount="indefinite" path={`M ${x1} ${Y} L ${x2} ${Y}`} />
              </circle>}
            </g>
          );
        })}
        {FLOW_NODES.map((node, index) => {
          const activity = nodeActivity(node, counts);
          return (
            <g key={node} className={`ev-node ev-${activity}`} data-node={node} data-activity={activity}
              style={{ animationDelay: `${index * 0.08}s` }}>
              <circle cx={X[node]} cy={Y} r={34} />
              <text x={X[node]} y={Y + 5} textAnchor="middle" className="ev-node-label">{node}</text>
              <text x={X[node]} y={Y + 62} textAnchor="middle" className="ev-node-sub">{subtitle[node]}</text>
            </g>
          );
        })}
        <text x={450} y={210} textAnchor="middle" className="ev-caption">
          {counts.dead > 0
            ? "Dead letters wait for inspection. A replay returns them to the broker with a fresh attempt budget."
            : "The outbox and the business change commit together. Duplicate delivery is absorbed by the consumer's dedup claim."}
        </text>
      </svg>
    </figure>
  );
}
