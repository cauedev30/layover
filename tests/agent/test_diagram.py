"""The graph's drawing is generated from the compiled graph (task 7.5).

`web/lib/agent-graph.json` (the "Bastidores" panel) and the Mermaid block of `README.md` must say
what `build_graph` builds. When the graph changes and these files do not, the tests below fail and
name the command that fixes them.
"""

import json

import pytest

from layover.agent.diagram import (
    GRAPH_JSON,
    MARKER_END,
    MARKER_START,
    README,
    build_drawing_graph,
    graph_shape,
    mermaid,
    render_json,
    replace_block,
)

# The edges `build_graph` declares, as (source, target, conditional).
EXPECTED_EDGES = [
    ("__start__", "agent", False),
    ("agent", "__end__", True),
    ("agent", "agent", True),
    ("agent", "check_refund", True),
    ("agent", "tools", True),
    ("check_refund", "agent", True),
    ("check_refund", "execute_refund", True),
    ("check_refund", "human_approval", True),
    ("execute_refund", "agent", False),
    ("human_approval", "agent", True),
    ("human_approval", "execute_refund", True),
    ("tools", "agent", False),
]


def test_the_shape_has_the_five_nodes_between_start_and_end() -> None:
    shape = graph_shape(build_drawing_graph())

    assert shape["nodes"] == [
        "__start__",
        "agent",
        "tools",
        "check_refund",
        "human_approval",
        "execute_refund",
        "__end__",
    ]


def test_the_shape_has_the_edges_of_the_spec_with_only_three_keys_each() -> None:
    shape = graph_shape(build_drawing_graph())

    assert all(set(edge) == {"source", "target", "conditional"} for edge in shape["edges"])
    assert [(e["source"], e["target"], e["conditional"]) for e in shape["edges"]] == EXPECTED_EDGES


def test_the_shape_and_the_diagram_do_not_change_between_builds() -> None:
    first, second = build_drawing_graph(), build_drawing_graph()

    assert graph_shape(first) == graph_shape(second)
    assert mermaid(first) == mermaid(second)


def test_mermaid_draws_every_node_and_the_conditional_edges_dashed() -> None:
    text = mermaid(build_drawing_graph())

    assert text.startswith("---") or text.startswith("graph")
    for name in ("agent", "tools", "check_refund", "human_approval", "execute_refund"):
        assert f"\t{name}(" in text
    assert "agent -.-> tools;" in text
    assert "tools --> agent;" in text


def test_every_filled_node_style_sets_its_text_color() -> None:
    """GitHub's dark theme draws labels in a light color: a light box needs its own dark text."""
    text = mermaid(build_drawing_graph())
    styles = [line for line in text.splitlines() if "classDef" in line]
    filled = [line for line in styles if "fill:#" in line]

    assert filled == styles, "a transparent node would show dark text on the dark theme"
    for line in filled:
        assert "color:#" in line.replace("fill:#", ""), line


def test_render_json_is_stable_and_diff_friendly() -> None:
    shape = graph_shape(build_drawing_graph())
    text = render_json(shape)

    assert text.endswith("}\n") and text.startswith('{\n  "nodes": [')
    assert json.loads(text) == shape


def test_the_json_file_matches_the_current_graph() -> None:
    expected = render_json(graph_shape(build_drawing_graph()))

    assert GRAPH_JSON.read_text(encoding="utf-8") == expected, (
        "web/lib/agent-graph.json is out of date with the graph: "
        "run uv run python -m layover.agent.diagram --write"
    )


def test_the_readme_block_matches_the_current_graph() -> None:
    text = README.read_text(encoding="utf-8")
    expected = replace_block(text, mermaid(build_drawing_graph()))

    assert text == expected, (
        "README.md's graph diagram is out of date with the graph: "
        "run uv run python -m layover.agent.diagram --write"
    )


def test_replace_block_changes_only_what_is_between_the_markers() -> None:
    text = f"before\n{MARKER_START}\nold\n{MARKER_END}\nafter\n"

    result = replace_block(text, "graph TD;")

    assert result == f"before\n{MARKER_START}\n```mermaid\ngraph TD;\n```\n{MARKER_END}\nafter\n"
    assert replace_block(result, "graph TD;") == result


@pytest.mark.parametrize(
    "text",
    [
        "no markers at all",
        f"{MARKER_START}\nonly the start",
        f"{MARKER_END}\n{MARKER_START}\nend before start",
    ],
)
def test_replace_block_fails_loudly_when_the_markers_are_missing(text: str) -> None:
    with pytest.raises(ValueError, match="graph:start"):
        replace_block(text, "graph TD;")
