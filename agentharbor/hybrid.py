"""A LangGraph workflow with GLM-Harness read/plan segments and a separate write boundary.

The graph is the only resumable conversation. The write journal protects non-idempotent
operations even when a graph node is replayed before it saved a checkpoint. Callers
must supply an authoritative receipt lookup to resolve an interrupted write automatically.
"""
import asyncio
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import TypedDict


class State(TypedDict, total=False):
    task: str
    conversation: dict
    pending: dict
    status: str
    answer: str
    authorization: str


def operation_key(thread, name, args):
    wire = json.dumps([thread, name, args], sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(wire.encode()).hexdigest()


def write_once(path, key, action, lookup=None):
    """Claim before dispatch. A missing receipt never authorizes another dispatch."""
    db = sqlite3.connect(path, timeout=15)
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS effects (id TEXT PRIMARY KEY, output TEXT)")
            claimed = db.execute("INSERT OR IGNORE INTO effects VALUES (?, NULL)", (key,)).rowcount
            previous, = db.execute("SELECT output FROM effects WHERE id=?", (key,)).fetchone()
        if previous is not None:
            return (*json.loads(previous), "cached")
        if not claimed:
            output = lookup() if lookup else None
            if output is None:
                return False, "Unconfirmed write. Check the ledger before proceeding.", "unknown"
            ok, source = True, "reconciled"
        else:
            try:
                output = action()
                ok = True
            except (PermissionError, ValueError) as exc:
                # The AgentHarbor adapters use these for pre-dispatch policy and input errors.
                ok, output = False, "Error: " + str(exc)
            source = "dispatched"
        if not isinstance(output, str):
            raise ValueError("A write receipt must be text")
        with db:
            db.execute("UPDATE effects SET output=? WHERE id=?", (json.dumps([ok, output]), key))
        return ok, output, source
    finally:
        db.close()


class SegmentStore:
    """Keep Harness state in the node. LangGraph persists the plain dictionary at its boundary."""
    def __init__(self, glm, store, previous):
        self.session_path = store.session_path
        self.trace_path = store.trace_path
        self.current = glm.SessionState(**previous) if previous else None

    def load(self, session_id):
        if not self.current or self.current.session_id != session_id:
            raise ValueError("No matching harness state")
        return self.current

    def save(self, state):
        self.current = state

    def checkpoint(self, state, event):
        self.save(state)


def workflow(glm, harness_type, cfg, provider, registry, task, directory, dispatch, *,
             thread="trial", require_approval=False, resume=False, decision=None,
             lookup=None, observe=None, audit=None):
    """Run or resume one isolated workflow. Reuse the directory, thread and task on resume.

    dispatch(name, validated_args) is the sole write adapter. If available, supply
    lookup(name, validated_args) -> confirmed receipt text or None for reconciliation.
    Decisions must be explicit booleans. A rejection ends the workflow without writing.
    """
    try:
        from langgraph.graph import StateGraph, START, END
        from langgraph.types import interrupt, Command
        from langgraph.checkpoint.sqlite import SqliteSaver
    except ImportError as exc:
        raise RuntimeError("Install AgentHarbor's hybrid extra to run this provider") from exc
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    emit = audit or (lambda *a, **kw: None)

    class Segment(harness_type):
        previous_read = None
        repeats = 0
        proposal = None

        async def _execute_calls(self, state, calls, event):
            writes = [c for c in calls if registry.has(c.name) and not registry.get(c.name).read_only]
            if writes:
                # Never let an unreviewed write reach the inner executor, including a mixed batch.
                try:
                    if len(calls) != 1 or cfg.read_only or state.read_only:
                        raise ValueError("Submit one permitted write at a time")
                    call = writes[0]
                    args = registry.get(call.name).validate_args(call.arguments)
                except (glm.ToolValidationError, ValueError) as exc:
                    for c in calls:
                        self._observe(state, event, c, "Write unavailable: " + str(exc))
                    return
                self.proposal = dict(name=call.name, args=args, id=call.id,
                                     key=operation_key(thread, call.name, args))
                glm.AgentHarness._observe(self, state, event, call, "Pending authorization")
                state.status = "PROPOSED"
                return
            await super()._execute_calls(state, calls, event)
            if not cfg.enable_loop_guard or state.status != "RUNNING" or len(calls) != 1:
                self.previous_read = None
                self.repeats = 0
                return
            call = calls[0]
            if call.name != "read_file" or not event["tools"][-1]["ok"]:
                self.previous_read = None
                self.repeats = 0
                return
            path = json.loads(call.arguments).get("path")
            identity = (path, hashlib.sha256(state.messages[-1]["content"].encode()).digest())
            self.repeats = self.repeats + 1 if self.previous_read == identity else 1
            self.previous_read = identity
            if self.repeats >= 2:
                emit("same_result", count=self.repeats)
                if self.repeats >= 3:
                    state.status = "LOOP_ABORTED"
                    state.error_detail = "Three identical consecutive observations from one file"
                else:
                    state.messages.append(dict(role="system", content=(
                        "The last two reads of this file returned identical content. "
                        "Stop polling unchanged data. Conclude from the evidence or change approach.")))

    def agent(state):
        emit("node", name="agent")
        segment = Segment(cfg, provider=provider, registry=registry)
        previous = state.get("conversation")
        segment.store = SegmentStore(glm, segment.store, previous)
        result = asyncio.run(segment.run("" if previous else task, session_id=thread, resume=bool(previous)))
        emit("harness", compactions=result.compactions_count, offloads=result.offloaded_count,
             interventions=result.loop_interventions)
        return dict(conversation=asdict(segment.store.current), pending=segment.proposal or {},
                    status=result.status, answer=result.final_answer, authorization="")

    def route(state):
        if state["status"] != "PROPOSED":
            return END
        return "review" if require_approval else "commit"

    def review(state):
        receipt = state["pending"]
        emit("review_entry")
        decision = interrupt(dict(operation=receipt["key"], name=receipt["name"], args=receipt["args"]))
        if decision is not True:
            return dict(status="REJECTED", authorization="", pending={}, answer="")
        return dict(authorization=receipt["key"])

    def commit(state):
        p = state["pending"]
        name, args, key = p["name"], p["args"], p["key"]
        if key != operation_key(thread, name, args) or (require_approval and state["authorization"] != key):
            raise PermissionError("No matching write authorization")
        emit("node", name="commit", operation=key)
        ok, text, source = write_once(
            directory / "operations.sqlite", key, lambda: dispatch(name, args),
            (lambda: lookup(name, args)) if lookup else None)
        emit("receipt", source=source, ok=ok, operation=key)
        conversation = dict(state["conversation"])
        if observe:
            observe(name, args, text, conversation["steps_used"], ok)
        if source == "unknown":
            return dict(status="OUTCOME_UNKNOWN", authorization="", answer="")
        messages = list(conversation["messages"])
        if messages[-1].get("tool_call_id") != p["id"]:
            raise RuntimeError("Missing write proposal")
        messages[-1] = {**messages[-1], "content": text}
        conversation.update(messages=messages, has_effects=ok or conversation["has_effects"], status="RUNNING")
        status = "RUNNING" if conversation["steps_used"] < cfg.max_steps else "MAX_STEPS_EXCEEDED"
        return dict(conversation=conversation, status=status, authorization="", pending={})

    graph = StateGraph(State)
    graph.add_node("agent", agent)
    graph.add_node("review", review)
    graph.add_node("commit", commit)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", route, ["review", "commit", END])
    graph.add_conditional_edges("review", lambda s: END if s["status"] == "REJECTED" else "commit",
                                ["commit", END])
    graph.add_conditional_edges("commit", lambda s: "agent" if s["status"] == "RUNNING" else END,
                                ["agent", END])
    options = {"configurable": {"thread_id": thread}, "recursion_limit": 4 * cfg.max_steps + 8}
    conn = sqlite3.connect(directory / "graph.sqlite", check_same_thread=False)
    try:
        app = graph.compile(checkpointer=SqliteSaver(conn))
        snapshot = app.get_state(options)
        if resume:
            if not snapshot.values or snapshot.values.get("task") != task:
                raise ValueError("No matching workflow to resume")
            if decision is not None and (type(decision) is not bool or not snapshot.interrupts):
                raise ValueError("No pending approval for this decision")
            if snapshot.interrupts and decision is None:
                return dict(status="PAUSED_FOR_APPROVAL", answer="")
            command = Command(resume=decision) if decision is not None else None
        else:
            if snapshot.values or decision is not None:
                raise ValueError("Use a fresh session or explicitly resume an existing one")
            command = dict(task=task, status="RUNNING", answer="")
        state = app.invoke(command, options, durability="sync")
        if state.get("__interrupt__"):
            return dict(status="PAUSED_FOR_APPROVAL", answer="")
        return dict(status=state["status"], answer=state["answer"])
    finally:
        conn.close()
