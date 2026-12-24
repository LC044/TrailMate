"""Replay only host-issued proposal references. No model, tools or business writes."""

import json
import sys
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt


class Gate(TypedDict, total=False):
    proposal_id: str
    decision_id: str
    status: str


def sync(packet):
    proposal = packet["proposal_id"]
    decision = packet["decision_id"]
    status = packet["status"]
    if status == "approved" and not (decision and packet["committed"]):
        raise ValueError("missing receipt")

    def wait_for_host(state):
        token = interrupt({"proposal_id": state["proposal_id"]})
        if token != decision or state["proposal_id"] != proposal or status == "pending":
            raise ValueError("unexpected decision")
        return {"decision_id": decision, "status": status}

    config = {"configurable": {"thread_id": "approval-" + proposal}}
    graph = StateGraph(Gate)
    graph.add_node("approval", wait_for_host)
    graph.add_edge(START, "approval")
    graph.add_edge("approval", END)
    with SqliteSaver.from_conn_string(packet["checkpoint"]) as saver:
        app = graph.compile(checkpointer=saver)
        snapshot = app.get_state(config)
        if not snapshot.values or (snapshot.next and not snapshot.interrupts):
            app.invoke(None if snapshot.values else {"proposal_id": proposal}, config)
            snapshot = app.get_state(config)
        if status == "pending":
            return (
                bool(snapshot.interrupts) and snapshot.values["proposal_id"] == proposal
            )
        if snapshot.interrupts:
            app.invoke(Command(resume=decision), config)
            snapshot = app.get_state(config)
        return not snapshot.next and snapshot.values == {
            "proposal_id": proposal,
            "decision_id": decision,
            "status": status,
        }


if __name__ == "__main__":
    sys.exit(0 if sync(json.load(sys.stdin)) else 1)
