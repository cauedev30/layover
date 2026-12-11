"""The agent graph's drawing, generated from the compiled graph.

    uv run python -m layover.agent.diagram --write

rewrites `web/lib/agent-graph.json` (the shape the "Bastidores" panel draws) and the Mermaid block
of `README.md` (between `<!-- graph:start -->` and `<!-- graph:end -->`).
`tests/agent/test_diagram.py` fails when either file no longer matches `build_graph`, so the
drawings cannot drift from the code.

Nothing here needs a key, a database or the network: drawing never runs a node, so the graph is
built with the scripted model and in-memory pieces, and `draw_mermaid` only builds text.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from langchain_core.runnables.graph import NodeStyles
from langgraph.graph.state import CompiledStateGraph

from layover.agent.graph import build_graph
from layover.agent.scripted_deps import scripted_deps
from layover.domain.refunds import InMemoryRefundLedger

REPO_ROOT = Path(__file__).resolve().parents[3]
GRAPH_JSON = REPO_ROOT / "web" / "lib" / "agent-graph.json"
README = REPO_ROOT / "README.md"
MARKER_START = "<!-- graph:start -->"
MARKER_END = "<!-- graph:end -->"
WRITE_HINT = "run uv run python -m layover.agent.diagram --write"
# LangGraph's fills, each with a dark text color: GitHub's dark theme draws labels light, and on
# these light boxes they could not be read.
NODE_STYLES = NodeStyles(
    default="fill:#f2f0ff,color:#1e1b4b,line-height:1.2",
    first="fill:#f2f0ff,color:#1e1b4b",
    last="fill:#bfb6fc,color:#1e1b4b",
)


def build_drawing_graph() -> CompiledStateGraph:
    """The compiled graph as the demo builds it, without a checkpointer: enough to draw it."""
    deps = scripted_deps(
        now=datetime.now(UTC),
        ledger=InMemoryRefundLedger(),
        approval_limit_cents=0,  # no node runs, so the limit is never read
    )
    return build_graph(deps)


def graph_shape(graph: CompiledStateGraph) -> dict:
    """The nodes (in the graph's order, with `__start__` and `__end__`) and the edges, sorted.

    An edge is `{"source", "target", "conditional"}`: `conditional` is true when a routing function
    picks the target. No layout: the panel places the nodes itself.
    """
    drawn = graph.get_graph()
    edges = [
        {"source": edge.source, "target": edge.target, "conditional": bool(edge.conditional)}
        for edge in drawn.edges
    ]
    edges.sort(key=lambda edge: (edge["source"], edge["target"]))
    return {"nodes": list(drawn.nodes), "edges": edges}


def mermaid(graph: CompiledStateGraph) -> str:
    """The graph as Mermaid text (LangGraph's own; it builds text and never calls the network)."""
    return graph.get_graph().draw_mermaid(node_colors=NODE_STYLES)


def render_json(shape: dict) -> str:
    return json.dumps(shape, indent=2, ensure_ascii=False) + "\n"


def replace_block(readme: str, diagram: str) -> str:
    """`readme` with what lies between the two markers replaced by the Mermaid `diagram`."""
    start = readme.find(MARKER_START)
    end = readme.find(MARKER_END)
    if start == -1 or end == -1 or end < start:
        raise ValueError(
            f"README.md needs {MARKER_START} and, after it, {MARKER_END} around the graph diagram"
        )
    block = f"{MARKER_START}\n```mermaid\n{diagram.rstrip()}\n```\n"
    return readme[:start] + block + readme[end:]


def write() -> None:
    graph = build_drawing_graph()
    GRAPH_JSON.write_text(render_json(graph_shape(graph)), encoding="utf-8", newline="\n")
    text = README.read_text(encoding="utf-8")
    README.write_text(replace_block(text, mermaid(graph)), encoding="utf-8", newline="\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m layover.agent.diagram",
        description="Rewrites the graph drawings (agent-graph.json and the README diagram).",
    )
    parser.add_argument("--write", action="store_true", help="rewrite the two files")
    args = parser.parse_args(argv)
    if not args.write:
        parser.error("nothing to do: pass --write")
    write()
    print(f"Wrote {GRAPH_JSON.relative_to(REPO_ROOT)} and the diagram in README.md.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
