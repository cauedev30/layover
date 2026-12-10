import { describe, expect, it } from "vitest";
import graph from "./agent-graph.json";
import { GRAPH_EDGES, GRAPH_LAYOUT, NODE_LABELS, edgeKey } from "./graph-layout";

const nodeIds = [...graph.nodes].sort();
const edgeKeys = graph.edges.map((edge) => edgeKey(edge.source, edge.target)).sort();

describe("the graph layout", () => {
  it("has a position for every node of the compiled graph, and no stale one", () => {
    expect(Object.keys(GRAPH_LAYOUT).sort()).toEqual(nodeIds);
  });

  it("has a drawn path for every edge of the compiled graph, and no stale one", () => {
    expect(Object.keys(GRAPH_EDGES).sort()).toEqual(edgeKeys);
  });

  it("has a Portuguese label for every node, and no stale one", () => {
    expect(Object.keys(NODE_LABELS).sort()).toEqual(nodeIds);
  });

  it("gives every box a width and leaves the two terminals without one", () => {
    for (const id of graph.nodes) {
      const { width } = GRAPH_LAYOUT[id];
      if (id === "__start__" || id === "__end__") expect(width).toBeUndefined();
      else expect(width).toBeGreaterThan(0);
    }
  });

  it("draws every edge as a path that starts with a move command", () => {
    for (const { d } of Object.values(GRAPH_EDGES)) expect(d).toMatch(/^M\s?-?\d/);
  });
});
