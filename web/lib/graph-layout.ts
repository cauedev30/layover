// The agent graph's drawing, done by hand. `agent-graph.json` (generated from the compiled LangGraph graph)
// says which nodes and edges exist; this file says where each one sits and how each arrow bends. A test
// compares the two both ways, so a node added to or removed from the code breaks the build until it is drawn.

/** A node's centre in the drawing. Boxes have a width; the two terminals are dots and have none. */
export interface NodePosition {
  x: number;
  y: number;
  width?: number;
}

export const GRAPH_VIEWBOX = "0 0 372 266";
export const NODE_HEIGHT = 42;
export const NODE_RADIUS = 8;
export const TERMINAL_RADIUS = 6;

export const GRAPH_LAYOUT: Record<string, NodePosition> = {
  __start__: { x: 130, y: 13 },
  __end__: { x: 26, y: 64 },
  agent: { x: 130, y: 64, width: 128 },
  tools: { x: 300, y: 64, width: 112 },
  check_refund: { x: 130, y: 156, width: 128 },
  human_approval: { x: 298, y: 156, width: 136 },
  execute_refund: { x: 216, y: 236, width: 124 },
};

/** What the visitor reads in each node; the code name goes under it. */
export const NODE_LABELS: Record<string, string> = {
  __start__: "início",
  __end__: "fim",
  agent: "Modelo",
  tools: "Ferramentas",
  check_refund: "Política",
  human_approval: "Aprovação humana",
  execute_refund: "Reembolso",
};

/** The key of an edge in `GRAPH_EDGES` and in a lit path. */
export function edgeKey(source: string, target: string): string {
  return `${source}>${target}`;
}

/** Each edge's SVG path, keyed by `edgeKey`. Whether it is conditional comes from `agent-graph.json`. */
export const GRAPH_EDGES: Record<string, { d: string }> = {
  "__start__>agent": { d: "M130 20 V43" },
  "agent>agent": { d: "M84 43 C 78 26, 104 24, 102 41" },
  "agent>__end__": { d: "M66 64 H34" },
  "agent>tools": { d: "M194 57 H244" },
  "tools>agent": { d: "M244 71 H194" },
  "agent>check_refund": { d: "M122 85 V135" },
  "check_refund>agent": { d: "M138 135 V85" },
  "check_refund>human_approval": { d: "M194 156 H226" },
  "check_refund>execute_refund": { d: "M160 177 L190 215" },
  "human_approval>execute_refund": { d: "M280 177 L250 215" },
  "human_approval>agent": { d: "M322 135 C322 110 230 104 194 82" },
  "execute_refund>agent": { d: "M154 236 C 40 236 40 100 66 78" },
};
