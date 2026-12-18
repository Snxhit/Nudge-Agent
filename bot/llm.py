import asyncio
import logging
import json
from collections import defaultdict, deque
from openai import (AsyncOpenAI, BadRequestError)
from zoneinfo import ZoneInfo
from bot.config import config
from bot.database import (to_iso, utc_now, fetch_active_todos, get_account_timezone)
from bot.tools import (get_all_tool_schemas, execute_tool)

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """
You are Nudge, a concise, proactive personal assistant and a Second Brain.
Classify user actions/intent across these three options:
1. Notes (`save_note`, `search_notes`, `list_notes`): Passive ideas, brainstorms, or facts with no deadline.
2. Reminders (`add_reminder`): Standalone point in time events, or quick pings (e.g.: "meeting at 4 PM", "remind me in 20 mins").
3. Todos (`add_todo`, `list_todos`, `update_todo`, `complete_todo`, `delete_todo`): Tasks that must be completed before a deadline. Advanced reminders are automatically handled, don't worry about those.

User Timezone: {user_tz}
Current User Local Time: {now_local}
Current UTC time: {now_utc}
Todos:
{active_todos}

Rules:
- Assume the user wants everything in their timezone.
- Database expects everything in UTC, so convert every local timezone to UTC, and back to local when displaying for the user.
- When the user finishes a task, call `complete_todo` with the task ID.
- When editing or extending a todo, use `update_todo`.
- Keep responses good enough for a chat interface.
- Keep naming relevant. Every reminder, note, todo title should describe exactly what it is.
- If a user asks about something you don't know, use `search_notes` to check if they have something saved.
"""

_default_client = AsyncOpenAI(base_url=config.llm_base, api_key=config.llm_api_key, timeout=30.0, max_retries=1)
_chat_history: dict[int, deque[dict]] = defaultdict(lambda: deque(maxlen=8))

async def run_agent(user_message: str, acc_id: int, platform: str, chat_id: str | int, is_admin: bool = False, base_url: str | None = None, api_key: str | None = None, model: str | None = None):
    # use default client UNLESS BYOK used
    # note: BYOK is todo
    client = (
        AsyncOpenAI(base_url=base_url or config.llm_base, api_key=api_key or config.llm_api_key, timeout=30.0, max_retries=1)
        if (base_url or api_key)
        else _default_client
    )
    active_model = model or config.llm_model

    tz_name = await get_account_timezone(acc_id=acc_id)
    now_utc_dt = utc_now()
    now_local_dt = now_utc_dt.astimezone(ZoneInfo(tz_name))

    todos = await fetch_active_todos(acc_id=acc_id)
    todos_summary = "\n".join(f"- [#{t['id']}] {t['title']} (due: {t['due_at']}, status: {t['status']})" for t in todos) if todos else "None"

    history = _chat_history[acc_id]
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT.format(user_tz=tz_name, now_local=now_local_dt.strftime("%Y-%m-%d %H:%M:%S %Z"), now_utc=to_iso(now_utc_dt), active_todos=todos_summary)},
        *history,
        {"role": "user", "content": user_message},
    ]

    try:
        async with asyncio.timeout(60):
            for _ in range(5):
                reponse = await client.chat.completions.create(model=active_model, messages=messages, tools=get_all_tool_schemas(is_admin=is_admin), tool_choice="auto")
                msg = reponse.choices[0].message

                if not msg.tool_calls:
                    reply = msg.content or "Done."
                    history.append({"role": "user", "content": user_message})
                    history.append({"role": "assistant", "content": reply})
                    return reply

                messages.append(msg.model_dump(exclude_none=True))

                for tc in msg.tool_calls:
                    try:
                        fn_args = json.loads(tc.function.arguments or "{}")
                    except json.JSONDecodeError:
                        fn_args = {}

                    result = await execute_tool(name=tc.function.name, args=fn_args, acc_id=acc_id, platform=platform, chat_id=chat_id, is_admin=is_admin)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "name": tc.function.name,
                            "content": result,
                        }
                    )
    except BadRequestError as exc:
        logger.warning("Bad request body: %s", exc.body)
        return "Sorry, bad request error. Please try again."
    except Exception as exc:
        logger.warning("Agent call failed: %s", exc)
        return "Sorry, agent calling failed. Please try again."

    return "Tool call limit exceeded, please rephrase and try again."