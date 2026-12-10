"""The graph that wires the nodes: the loop of the model and its tools, and the refund path."""

from typing import Any

from langchain_core.runnables import RunnableConfig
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
    builder.add_conditional_edges(
        "agent", route_after_agent, ["agent", "tools", "check_refund", END]
    )
    builder.add_edge("tools", "agent")
    builder.add_conditional_edges(
        "check_refund", route_after_check, ["agent", "human_approval", "execute_refund"]
    )
    builder.add_conditional_edges(
        "human_approval", route_after_approval, ["execute_refund", "agent"]
    )
    builder.add_edge("execute_refund", "agent")
    return builder.compile(checkpointer=checkpointer)


def run_graph(graph: CompiledStateGraph, graph_input: Any, config: RunnableConfig) -> dict:
    """Run or resume the graph, saving every checkpoint before the next node starts.

    By default LangGraph saves in the background while the next node already runs, so a crash
    could lose the checkpoint that precedes a payment. The demo, the service and the evals call
    the graph only through here.
    """
    return graph.invoke(graph_input, config, durability="sync")
