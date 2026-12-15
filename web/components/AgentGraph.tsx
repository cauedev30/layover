import graph from "@/lib/agent-graph.json";
import type { LitPath } from "@/lib/backstage";
import {
  GRAPH_EDGES,
  GRAPH_LAYOUT,
  GRAPH_VIEWBOX,
  NODE_HEIGHT,
  NODE_LABELS,
  NODE_RADIUS,
  TERMINAL_RADIUS,
  edgeKey,
} from "@/lib/graph-layout";

type NodeState = "current" | "waiting" | "lit" | "idle";

/**
 * The agent's graph, drawn from the compiled graph's shape (`agent-graph.json`) and the hand-made layout.
 * `lit` is the path a turn walked; `waiting` marks the pause at the human approval; `current` is the node the
 * agent is at right now. The SVG is a picture of what the list of steps already says in words, so the list is
 * its text equivalent.
 */
export function AgentGraph({
  lit,
  waiting,
  current,
  pointed,
}: {
  lit: LitPath;
  waiting: boolean;
  /** The node the agent is at while it runs, or null. */
  current: string | null;
  /** The node of the step the visitor is hovering or focusing: it gets an outline. */
  pointed: string | null;
}) {
  const litEdges = new Set(lit.edges.map(([source, target]) => edgeKey(source, target)));
  const litNodes = new Set(lit.nodes);

  function stateOf(id: string): NodeState {
    if (waiting && id === "human_approval") return "waiting";
    if (id === current) return "current";
    return litNodes.has(id) ? "lit" : "idle";
  }

  return (
    <svg viewBox={GRAPH_VIEWBOX} role="img" aria-labelledby="graph-title graph-desc" className="block h-auto w-full">
      <title id="graph-title">Grafo do agente, com o caminho do turno escolhido aceso</title>
      <desc id="graph-desc">
        {waiting
          ? "O turno parou no nó de aprovação humana, esperando um atendente."
          : current !== null
            ? `O agente está agora no nó ${NODE_LABELS[current] ?? current}.`
            : "Os passos do turno estão listados abaixo, em ordem."}
      </desc>
      <defs>
        <marker id="graph-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M0 1 L9 5 L0 9 z" fill="#b3bfca" />
        </marker>
        <marker id="graph-arrow-lit" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M0 1 L9 5 L0 9 z" fill="#14304a" />
        </marker>
      </defs>

      {graph.edges.map(({ source, target, conditional }) => {
        const key = edgeKey(source, target);
        const isLit = litEdges.has(key);
        return (
          <path
            key={key}
            d={GRAPH_EDGES[key].d}
            data-edge={key}
            data-lit={isLit}
            fill="none"
            markerEnd={`url(#${isLit ? "graph-arrow-lit" : "graph-arrow"})`}
            className={
              isLit
                ? "stroke-tinta transition-[stroke] duration-200"
                : `stroke-[#c3cdd6] transition-[stroke] duration-200 ${conditional ? "[stroke-dasharray:2_4]" : "[stroke-dasharray:4_4]"}`
            }
            style={{ strokeWidth: isLit ? 2 : 1.5 }}
          />
        );
      })}

      {graph.nodes.map((id) =>
        id === "__start__" || id === "__end__" ? (
          <Terminal key={id} id={id} lit={stateOf(id) === "lit"} />
        ) : (
          <Box key={id} id={id} state={stateOf(id)} pointed={pointed === id} />
        ),
      )}
    </svg>
  );
}

function Terminal({ id, lit }: { id: string; lit: boolean }) {
  const { x, y } = GRAPH_LAYOUT[id];
  const start = id === "__start__";
  return (
    <g data-node={id} data-state={lit ? "lit" : "idle"}>
      <circle
        cx={x}
        cy={y}
        r={TERMINAL_RADIUS}
        className={lit ? "fill-tinta stroke-tinta" : "fill-superficie stroke-[#a9b6c2]"}
        style={{ strokeWidth: 1.5 }}
      />
      <text
        x={start ? x + 12 : x}
        y={start ? y + 4 : y + 22}
        textAnchor={start ? "start" : "middle"}
        className="fill-tinta-2 font-sans text-[11px] font-medium"
      >
        {NODE_LABELS[id]}
      </text>
    </g>
  );
}

const BOX_FILL: Record<NodeState, string> = {
  idle: "fill-superficie",
  current: "fill-tinta",
  lit: "fill-aprovado-fundo",
  waiting: "fill-espera-fundo",
};

const BOX_STROKE: Record<NodeState, string> = {
  idle: "stroke-borda",
  current: "stroke-tinta",
  lit: "stroke-tinta",
  waiting: "stroke-espera",
};

const LABEL_COLORS: Record<NodeState, string> = {
  idle: "fill-tinta-2",
  current: "fill-white",
  lit: "fill-tinta",
  waiting: "fill-espera-texto",
};

function Box({ id, state, pointed }: { id: string; state: NodeState; pointed: boolean }) {
  const { x, y, width = 0 } = GRAPH_LAYOUT[id];
  const strokeWidth = pointed ? 2.5 : state === "waiting" ? 2 : 1.5;
  return (
    <g data-node={id} data-state={state} data-pointed={pointed}>
      <rect
        x={x - width / 2}
        y={y - NODE_HEIGHT / 2}
        width={width}
        height={NODE_HEIGHT}
        rx={NODE_RADIUS}
        className={`transition-[fill,stroke] duration-200 ${BOX_FILL[state]} ${pointed ? "stroke-[#4c8bd1]" : BOX_STROKE[state]}`}
        style={{ strokeWidth }}
      />
      <text
        x={x}
        y={y - 2}
        textAnchor="middle"
        className={`font-sans text-[13px] font-semibold ${LABEL_COLORS[state]}`}
      >
        {NODE_LABELS[id]}
      </text>
      <text
        x={x}
        y={y + 13}
        textAnchor="middle"
        className={`font-sans text-[10.5px] ${state === "current" ? "fill-[#b9c8d6]" : "fill-[#8a98a6]"}`}
      >
        {id}
      </text>
      {state === "waiting" && <WaitingOval x={x + width / 2 - 30} y={y + 24} />}
    </g>
  );
}

/** The holding pattern, small, under the right corner of the node that is waiting for a human. */
function WaitingOval({ x, y }: { x: number; y: number }) {
  return (
    <g transform={`translate(${x} ${y})`} aria-hidden="true">
      <path
        d="M14 6 H34 A10 10 0 0 1 34 26 H14 A10 10 0 0 1 14 6 Z"
        transform="scale(.6)"
        fill="none"
        stroke="#d6dee4"
        strokeWidth={3}
      />
      <circle className="holding-dot-mini" r="3.4" fill="#f2c230" stroke="#14304a" strokeWidth={1.2} />
    </g>
  );
}
