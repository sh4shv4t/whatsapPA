import json
import os
import re
from typing import Any, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, StateGraph
from sqlalchemy.orm import Session

from app import tools

INTENTS = ("task", "event", "note", "query", "ambiguous")


class AgentState(TypedDict):
    message: str
    intent: str
    entities: dict[str, Any]
    tool_result: str | None
    reply: str
    needs_clarification: bool


def _get_llm() -> ChatGoogleGenerativeAI:
    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise ValueError("GOOGLE_API_KEY environment variable is required")
    return ChatGoogleGenerativeAI(
        model="gemini-2.0-flash",
        google_api_key=api_key,
        temperature=0.2,
    )


def _parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


def classify_intent(state: AgentState) -> AgentState:
    llm = _get_llm()
    system = SystemMessage(
        content=(
            "Classify the WhatsApp message into exactly one intent:\n"
            "- task: something the user needs to do\n"
            "- event: a calendar appointment or meeting with a date/time\n"
            "- note: general information to remember (no action or schedule)\n"
            "- query: asking about saved tasks, events, or notes\n"
            "- ambiguous: could reasonably be a task OR an event\n\n"
            'Respond with JSON only: {"intent": "...", "reason": "..."}'
        )
    )
    response = llm.invoke([system, HumanMessage(content=state["message"])])
    try:
        data = _parse_json(response.content)
        intent = data.get("intent", "note").lower()
        if intent not in INTENTS:
            intent = "note"
    except (json.JSONDecodeError, AttributeError):
        intent = "note"

    return {
        **state,
        "intent": intent,
        "needs_clarification": intent == "ambiguous",
    }


def extract_entities(state: AgentState) -> AgentState:
    if state["needs_clarification"]:
        return {**state, "entities": {}}

    llm = _get_llm()
    intent = state["intent"]

    schemas = {
        "task": '{"title": "...", "due_date": "YYYY-MM-DD or null", "priority": "low|medium|high"}',
        "event": '{"title": "...", "event_date": "YYYY-MM-DD or null", "event_time": "HH:MM or null", "duration": "...", "location": "..."}',
        "note": '{"content": "..."}',
        "query": '{"query_type": "tasks|events|notes|today_tasks", "raw_query": "..."}',
    }

    system = SystemMessage(
        content=(
            f"Extract structured data from the message. Intent is: {intent}.\n"
            f"Return JSON matching this schema: {schemas.get(intent, schemas['note'])}\n"
            "Use null for missing optional fields. Respond with JSON only."
        )
    )
    response = llm.invoke([system, HumanMessage(content=state["message"])])

    try:
        entities = _parse_json(response.content)
    except (json.JSONDecodeError, AttributeError):
        entities = {"content": state["message"]} if intent == "note" else {"title": state["message"]}

    return {**state, "entities": entities}


def execute_tool(state: AgentState, db: Session) -> AgentState:
    if state["needs_clarification"]:
        return {**state, "tool_result": None}

    intent = state["intent"]
    entities = state["entities"]
    result = None

    if intent == "task":
        task = tools.save_task(
            db,
            title=entities.get("title") or state["message"],
            due_date=entities.get("due_date"),
            priority=entities.get("priority") or "medium",
        )
        due = f" (due {task.due_date})" if task.due_date else ""
        result = f"Saved task: {task.title}{due}"

    elif intent == "event":
        event = tools.save_event(
            db,
            title=entities.get("title") or state["message"],
            event_date=entities.get("event_date"),
            event_time=entities.get("event_time"),
            duration=entities.get("duration"),
            location=entities.get("location"),
        )
        when = []
        if event.event_date:
            when.append(event.event_date)
        if event.event_time:
            when.append(event.event_time)
        when_str = " on " + " at ".join(when) if when else ""
        result = f"Saved event: {event.title}{when_str}"

    elif intent == "note":
        content = entities.get("content") or state["message"]
        note = tools.save_note(db, content=content)
        preview = note.content[:80] + ("..." if len(note.content) > 80 else "")
        result = f"Saved note: {preview}"

    elif intent == "query":
        query_type = entities.get("query_type", "tasks")
        if query_type in ("today_tasks", "tasks_today"):
            tasks = tools.query_tasks(db, for_today=True)
            if not tasks:
                result = "You have no tasks due today."
            else:
                lines = [f"• {t.title}" + (f" (due {t.due_date})" if t.due_date else "") for t in tasks]
                result = "Tasks for today:\n" + "\n".join(lines)
        elif query_type == "events":
            events = tools.get_upcoming_events(db)
            if not events:
                result = "No upcoming events saved."
            else:
                lines = [f"• {e.title}" for e in events[:10]]
                result = "Upcoming events:\n" + "\n".join(lines)
        elif query_type == "notes":
            notes = tools.get_all_notes(db)
            if not notes:
                result = "No notes saved."
            else:
                lines = [f"• {n.content[:60]}" for n in notes[:10]]
                result = "Your notes:\n" + "\n".join(lines)
        else:
            tasks = tools.query_tasks(db)
            if not tasks:
                result = "You have no pending tasks."
            else:
                lines = [f"• {t.title}" + (f" (due {t.due_date})" if t.due_date else "") for t in tasks[:10]]
                result = "Pending tasks:\n" + "\n".join(lines)

    return {**state, "tool_result": result}


def compose_reply(state: AgentState) -> AgentState:
    if state["needs_clarification"]:
        reply = (
            "I'm not sure if that's a task or a calendar event. "
            "Could you clarify? For example:\n"
            "• Task: 'Remind me to buy groceries'\n"
            "• Event: 'Meeting with John tomorrow at 3pm'"
        )
        return {**state, "reply": reply}

    if state["tool_result"]:
        llm = _get_llm()
        system = SystemMessage(
            content=(
                "Write a short, friendly WhatsApp confirmation message (1-2 sentences). "
                "Be warm but concise. Do not use markdown."
            )
        )
        prompt = (
            f"User message: {state['message']}\n"
            f"Action taken: {state['tool_result']}\n"
            "Write the reply:"
        )
        response = llm.invoke([system, HumanMessage(content=prompt)])
        reply = response.content.strip()
    else:
        reply = "Got your message! I wasn't sure what to do with it — try rephrasing?"

    return {**state, "reply": reply}


def _route_after_classify(state: AgentState) -> str:
    if state["needs_clarification"]:
        return "compose_reply"
    return "extract_entities"


def _route_after_extract(state: AgentState) -> str:
    return "execute_tool"


def build_graph(db: Session):
    graph = StateGraph(AgentState)

    graph.add_node("classify_intent", classify_intent)
    graph.add_node("extract_entities", extract_entities)
    graph.add_node("execute_tool", lambda state: execute_tool(state, db))
    graph.add_node("compose_reply", compose_reply)

    graph.set_entry_point("classify_intent")
    graph.add_conditional_edges(
        "classify_intent",
        _route_after_classify,
        {"extract_entities": "extract_entities", "compose_reply": "compose_reply"},
    )
    graph.add_edge("extract_entities", "execute_tool")
    graph.add_edge("execute_tool", "compose_reply")
    graph.add_edge("compose_reply", END)

    return graph.compile()


def run_agent(message: str, db: Session) -> str:
    initial: AgentState = {
        "message": message,
        "intent": "",
        "entities": {},
        "tool_result": None,
        "reply": "",
        "needs_clarification": False,
    }
    graph = build_graph(db)
    result = graph.invoke(initial)
    return result["reply"]
