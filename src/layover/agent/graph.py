"""The graph that wires the nodes: the loop of the model and its tools, and the refund path."""

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from layover.agent.deps import Deps
from layover.agent.nodes import (
    make_nodes,
    route_after_agent,
    route_after_approval,
    route_after_check,
)
from layover.agent.state import AgentState


def build_graph(deps: Deps, checkpointer: BaseCheckpointSaver | None = None) -> CompiledStateGraph:
    """The agent graph. Pausing for approval and resuming needs a checkpointer."""
    builder = StateGraph(AgentState)
    for name, node in make_nodes(deps).items():
        builder.add_node(name, node)
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", route_after_agent, ["tools", "check_refund", END])
    builder.add_edge("tools", "agent")
    builder.add_conditional_edges(
        "check_refund", route_after_check, ["agent", "human_approval", "execute_refund"]
    )
    builder.add_conditional_edges(
        "human_approval", route_after_approval, ["execute_refund", "agent"]
    )
    builder.add_edge("execute_refund", "agent")
    return builder.compile(checkpointer=checkpointer)
