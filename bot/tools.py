import json
import logging
from datetime import timedelta

from bot.database import (
    complete_todo,
    delete_note,
    delete_todo,
    fetch_active_todos,
    fetch_recent_notes,
    insert_note,
    insert_reminder,
    insert_todo,
    parse_iso,
    query_notes,
    to_iso,
    update_note,
    update_todos,
    utc_now,
)
from bot.skill_manager import SKILL_TOOL_SCHEMAS, execute_admin_skill_tool
from skills import get_skill_schemas, has_skill, run_skill

_ADMIN_SKILL_NAMES = {s["function"]["name"] for s in SKILL_TOOL_SCHEMAS}

logger = logging.getLogger(__name__)

TOOL_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "save_note",
            "description": "Save a passive idea, fact, or spontaneous brainstorm into the user's Second Brain.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Short descriptive title for the note."},
                    "content": {"type": "string", "description": "Full note content or structured plan."},
                    "category": {"type": "string", "description": "Category such as 'fact', 'idea'."},
                },
                "required": ["title", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_notes",
            "description": "Search the user's saved notes by keywords on titles, content and category.",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "Keyword or topic to search for."},
                },
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_notes",
            "description": "List the user's most recently saved notes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Max number of notes to return (Default 10)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_note",
            "description": "Update the title, type, content, etc. of a pre-existing note.",
            "parameters": {
                "type": "object",
                "properties": {
                    "note_id": {"type": "number", "description": "Numeric ID of the note that is to be edited."},
                    "new_title": {"type": "string", "description": "The updated note title. (Optional)"},
                    "new_content": {"type": "string", "description": "The updated content stored inside the note. (Optional)"},
                    "new_category": {"type": "string", "description": "The updated note category. (Optional)"},
                },
                "required": ["note_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_note",
            "description": "Delete a note from the user's saved notes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "note_id": {"type": "integer", "description": "Numeric ID of the note that is to be deleted."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_reminder",
            "description": (
                "Schedule a one-off reminder for an event. (ex.: a meeting, class)"
                "Optionally provide a `action_prompt` if the LLM is needed at the time the reminder fires."
                "The `action_prompt` should be left empty in case of vanilla reminders."
                "If the user asks to be reminded EVERYDAY about the same thing, at every reminder fire, you would add the action prompt to add another reminder for the next day."
                "Provide a message and EITHER a delay_minutes or a due_at_utc (YYYY-MM-DDTHH:MM:SSZ)"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {"type": "string", "description": "What to remind the user about."},
                    "action_prompt": {
                        "type": "string",
                        "description": "Optional instruction for the LLM to execute when this reminder fires (e.g.: `At 9 PM tomorrow, show me my todos`)",
                    },
                    "delay_minutes": {"type": "integer", "description": "Minutes from now until the reminder fires."},
                    "due_at_utc": {"type": "string", "description": "Exact UTC timestamp in format YYYY-MM-DDTHH:MM:SSZ.",
                    },
                },
                "required": ["message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_todo",
            "description":
                "Create an actionable todo list item with a deadline. Automatically sets a reminder 6 hours before the deadline. Provide EITHER 'due_at_utc' (YYYY-MM-DDTHH:MM:SSZ) OR 'due_in_hours'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "The tasks description."},
                    "due_at_utc": {"type": "string", "description": "Deadline in UTC."},
                    "due_in_hours": {"type": "string", "description": "Hours from now until the deadline."},
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_todos",
            "description": "List all active and overdue todos with their IDs and dues.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_todo",
            "description": "Edit an existing todo's title/agenda, extend deadline, etc. Automatically updates any associated reminders.",
            "parameters": {
                "type": "object",
                "properties": {
                    "todo_id": {"type": "number", "description": "Numeric ID of the todo to be edited."},
                    "new_title": {"type": "string", "description": "The updated task description. (Optional)"},
                    "new_due_at_utc": {
                        "type": "string",
                        "description": "Exact new deadline in UTC (YYYY-MM-DDTHH:MM:SSZ).",
                    },
                    "extend_hours": {
                        "type": "number",
                        "description": "Amount of time from now to extend the deadline by."
                    }
                },
                "required": ["todo_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "complete_todo",
            "description": "Mark a todo as completed and cancel reminders linked to it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "todo_id": {"type": "integer", "description": "Numeric ID of the completed todo."},
                },
                "required": ["todo_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_todo",
            "description": "Remove a todo along with its linked reminders.",
            "parameters": {
                "type": "object",
                "properties": {
                    "todo_id": {"type": "integer", "description": "Numeric ID of the todo to be deleted."},
                },
                "required": ["todo_id"],
            },
        },
    },
]

def get_all_tool_schemas(is_admin: bool = False) -> list[dict]:
    schemas = TOOL_SCHEMA + get_skill_schemas()
    if is_admin:
        schemas = schemas + SKILL_TOOL_SCHEMAS
    return schemas

def _resolve_due_iso(due_at_utc: str | None, offset: float | None = None) -> str | None:
    if due_at_utc:
        return to_iso(parse_iso(due_at_utc))
    if offset is not None:
        return to_iso(utc_now() + timedelta(hours=float(offset)))
    return None

async def execute_tool(name: str, args: dict, acc_id: int, platform: str, chat_id: str | int, is_admin: bool = False) -> str:
    try:

        if name == "add_reminder":
            if args.get("delay_minutes") is not None:
                due_iso = to_iso(utc_now() + timedelta(minutes=int(args["delay_minutes"])))
            elif args.get("due_at_utc"):
                due_iso = to_iso(parse_iso(args["due_at_utc"]))
            else:
                return json.dumps({"error": "Provide either delay_minutes or due_at_utc."})

            rem_id = await insert_reminder(acc_id=acc_id, platform=platform, chat_id=chat_id, message=args["message"], due_at_iso=due_iso, action_prompt=args.get("action_prompt"))
            return json.dumps({"status": "scheduled", "reminder_id": rem_id, "due_at_utc": due_iso, "action": bool(args.get("action_prompt"))})

        elif name == "save_note":
            note_id = await insert_note(acc_id=acc_id, title=args["title"], content=args["content"], category=args.get("category", "general"))
            return json.dumps({"status": "saved", "note_id": note_id, "title": args["title"]})

        elif name == "search_notes":
            notes = await query_notes(acc_id=acc_id, keyword=args["keyword"])
            return json.dumps({"count": len(notes), "notes": notes})

        elif name == "list_notes":
            limit = min(int(args.get("limit", 10)), 25)
            notes = await fetch_recent_notes(acc_id=acc_id, limit=limit)
            return json.dumps({"count": len(notes), "notes": notes})

        elif name == "update_note":
            note_id = int(args["note_id"])
            updated = await update_note(acc_id=acc_id, note_id=note_id, title=args.get("new_title"), content=args.get("new_content"), category=args.get("new_category"))
            if not updated:
                return json.dumps({"status": "not_found", "note_id": note_id})
            return json.dumps({"status": "updated"})

        elif name == "delete_note":
            ok = await delete_note(acc_id=acc_id, note_id=int(args["note_id"]))
            return json.dumps({"status": "deleted" if ok else "not_found", "note_id": args["note_id"]})

        elif name == "add_todo":
            due_iso = _resolve_due_iso(args.get("due_at_utc"), args.get("due_in_hours"))
            if not due_iso:
                return json.dumps({"error": "Provide due_at_utc or due_in_hours!"})
            created = await insert_todo(acc_id=acc_id, title=args["title"], due_at_iso=due_iso, platform=platform, chat_id=chat_id)
            return json.dumps({"status": "created", **created})

        elif name == "list_todos":
            todos = await fetch_active_todos(acc_id=acc_id)
            return json.dumps({"count": len(todos), "todos": todos})

        elif name == "update_todo":
            todo_id = int(str(args["todo_id"]).lstrip("#"))
            new_due = _resolve_due_iso(args.get("new_due_at_utc"), args.get("extend_hours"))
            if not args.get("new_title") and not new_due:
                return json.dumps({"error": "Provide at least new_title, new_due_at_utc or extend_hours."})

            updated = await update_todos(acc_id=acc_id, todo_id=todo_id, new_title=args.get("new_title"), new_due_at_iso=new_due)
            if not updated:
                return json.dumps({"error": f"Todo #{todo_id} not found."})
            return json.dumps({"status": "updated", **updated})

        elif name == "complete_todo":
            ok = await complete_todo(acc_id=acc_id, todo_id=int(args["todo_id"]))
            return json.dumps({"status": "completed" if ok else "not_found", "todo_id": args["todo_id"]})

        elif name == "delete_todo":
            ok = await delete_todo(acc_id=acc_id, todo_id=int(args["todo_id"]))
            return json.dumps({"status": "deleted" if ok else "not_found", "todo_id": args["todo_id"]})

        if name in _ADMIN_SKILL_NAMES:
            if not is_admin:
                return json.dumps({"error": "Admin-only tool."})
            return execute_admin_skill_tool(name, args)

        if has_skill(name):
            ctx = {"account_id": acc_id, "platform": platform, "chat_id": chat_id}
            return await run_skill(name, args, ctx)

        return json.dumps({"error": f"Unknown tool."})

    except Exception as exc:
        logger.exception("execute_tool failure: name=%s args=%s", name, args)
        return json.dumps({"error": str(exc)})
