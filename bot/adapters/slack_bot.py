import json
import logging
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from openai import AsyncOpenAI
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.app.async_app import AsyncApp

from bot.config import config
from bot.database import (
    check_and_increment_usage,
    clear_account_llm_config,
    create_link_code,
    delete_todo,
    fetch_active_todos,
    fetch_recent_notes,
    get_account_llm_config,
    get_account_timezone,
    get_or_create_account,
    get_usage_count_today,
    parse_iso,
    redeem_link_code,
    set_account_llm_config,
    update_account_timezone,
)
from bot.llm import run_agent
from bot.scheduler import register_platform_senders
from bot.messages import Msg

logger = logging.getLogger(__name__)

m = Msg("slack")

PROVIDER_PRESETS = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "gemini-3.1-flash-lite"),
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini"),
    "groq": ("https://api.groq.com/openai/v1", "openai/gpt-oss-20b"),
    "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-4o-mini"),
    "hackclub": ("https://ai.hackclub.com/proxy/v1", "google/gemini-3.1-flash-lite"),
}

def _is_dm_command(command: dict) -> bool:
    return command.get("channel_id", "").startswith("D") or command.get("channel_name") == "directmessage"

async def _respond_chunked(respond, text: str):
    for i in range(0, len(text), 3800):
        await respond(text[i : i + 3800])

def create_slack_handler() -> AsyncSocketModeHandler:
    slack_app = AsyncApp(token=config.sk_bot_token)

    async def _get_account(slack_uid: str, username: str) -> int:
        acc_id, is_new = await get_or_create_account(platform="slack", platform_uid=slack_uid, chat_id=slack_uid)
        logger.info("Is new?: %s", is_new)
        if is_new:
            text = m.welcome(username, acc_id)
            await slack_app.client.chat_postMessage(channel=slack_uid, text=text)

        return acc_id

    @slack_app.command("/link")
    async def link_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return

        slack_user_id = command["user_id"]
        acc_id = await _get_account(slack_uid=slack_user_id, username=command["user_name"])
        code = (command.get("text") or "").strip()

        if not code:
            generated = await create_link_code(acc_id=acc_id)
            await respond(f"Account Link Code generated.\n`link {generated}`\nUse this on Telegram or Discord within 10 minutes to link your accounts.")
        else:
            _, reply = await redeem_link_code(code=code, platform="slack", platform_user_id=slack_user_id, chat_id=slack_user_id)
            await respond(reply)

    @slack_app.command("/todos")
    async def todo_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return

        acc_id = await _get_account(command["user_id"], username=command["user_name"])
        tz_name = await get_account_timezone(acc_id)
        tz_obj = ZoneInfo(tz_name)
        todos = await fetch_active_todos(acc_id)

        if not todos:
            await respond("No active todos!")
            return

        lines = ["Active Todos:"]
        for t in todos:
            local_due = parse_iso(t["due_at"]).astimezone(tz_obj).strftime("%b %d, %I:%M %p %Z")
            prefix = "!! OVERDUE" if t["status"] == "overdue_prompted" else "-"
            lines.append(f"{prefix} `[#{t['id']}]` {t['title']} - due {local_due}")
        await _respond_chunked(respond, "\n".join(lines))

    @slack_app.command("/notes")
    async def note_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return

        acc_id = await _get_account(command["user_id"], command["user_name"])
        notes = await fetch_recent_notes(acc_id)

        if not notes:
            await respond("You have no notes!")
            return

        lines = ["Saved notes:"]
        for n in notes:
            lines.append(f"#{n['id']} - {n['title']}\n> Category: {n['category']}\n> Content: {n['content']}")

        await _respond_chunked(respond, "\n".join(lines))

    @slack_app.command("/timezone")
    async def timezone_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return

        acc_id = await _get_account(command["user_id"], command["user_name"])
        tz_arg = (command.get("text") or "").strip()

        if not tz_arg:
            tz_name = await get_account_timezone(acc_id)
            await respond(f"Current timezone: `{tz_name}`.\nUsage `/timezone Asia/Kolkata`")
            return

        try:
            ZoneInfo(tz_arg)
        except ZoneInfoNotFoundError:
            await respond(f"Unknown timezone: {tz_arg}.")
            return

        await update_account_timezone(acc_id, tz_arg)
        await respond(f"Timezone updated `{tz_arg}`.")

    @slack_app.command("/usage")
    async def usage_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return

        acc_id = await _get_account(command["user_id"], username=command["user_name"])
        byok = await get_account_llm_config(acc_id)
        if byok:
            await respond("Mode: BYOK\nUnlimited usage.")
        else:
            used = await get_usage_count_today(acc_id)
            await respond(f"Usage today: {used} / {config.daily_limit} msgs.")
            if config.sk_admin_uid == command["user_id"]:
                await respond("Mode: Admin\nUnlimited usage.")

    @slack_app.command("/clearkey")
    async def clearkey_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return

        acc_id = await _get_account(command["user_id"], command["user_name"])
        await clear_account_llm_config(acc_id)
        await respond("Removed BYOK credentials.")

    @slack_app.command("/setkey")
    async def setkey_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return

        acc_id = await _get_account(command["user_id"], command["user_name"])
        args = (command.get("text") or "").split()

        if len(args) < 2:
            await respond("Usage: `/setkey <gemini|openai|groq|hackclub|link> <api_key> <model>`")
            return

        prov, api_key = args[0], args[1]
        if prov.lower() in PROVIDER_PRESETS:
            base_url, default_model = PROVIDER_PRESETS[prov.lower()]
            model = args[2] if len(args) >= 3 else default_model
        elif prov.startswith("https://") and len(args) >= 3:
            base_url, model = prov, args[2]
        else:
            await respond("Custom URLs must be use https and include model field.")
            return

        await respond("Verifying API credentials...")
        test_client = AsyncOpenAI(base_url=base_url, api_key=api_key, timeout=10.0)
        try:
            await test_client.chat.completions.create(model=model, messages=[{"role": "user", "content": "ping pong"}], max_tokens=1)
        except Exception as exc:
            await respond(f"!! Key verification failed: `{exc}`.")
            return
        finally:
            await test_client.close()

        await set_account_llm_config(acc_id, base_url, api_key, model)
        await respond(f"Encypted key and saved model.")

    @slack_app.event("message")
    async def handle_dm(event: dict, say, client):
        if event.get("bot_id") or event.get("subtype"):
            return
        if event.get("channel_type") != "im":
            return

        slack_user_id = event.get("user", "")
        content = (event.get("text") or "").strip()
        if not slack_user_id or not content:
            return

        user_info = await client.users_info(user=slack_user_id)
        profile = user_info["user"]
        username = profile.get("name")

        acc_id = await _get_account(slack_uid=slack_user_id, username=username)

        byok = await get_account_llm_config(acc_id)
        if not byok:
            allowed, _ = await check_and_increment_usage(acc_id, config.daily_limit)
            if not allowed:
                await say(f"Daily limit reached ({config.daily_limit} msgs). Add your own key with `/setkey`.")
                return

        try:
            reply = await run_agent(user_message=content, acc_id=acc_id, platform="slack", chat_id=slack_user_id, is_admin=(slack_user_id == config.sk_admin_uid), base_url=byok["base_url"] if byok else None, api_key=byok["api_key"] if byok else None, model=byok["model"] if byok else None)
        except Exception as exc:
            logger.exception("Slack agent error.")
            reply = f"Error: `{exc}`"

        await _respond_chunked(say, reply)

    @slack_app.action("slack_todo_ext_custom")
    async def handle_slack_ext_custom(ack, body, respond):
        await ack()
        payload = json.loads(body["actions"][0]["value"])
        todo_id = payload["todo_id"]
        await respond(replace_original=True, text=f"Custom Extend Todo [#{todo_id}]\nReply with how long to extend it (e.g.: 2h, tommorrow 5pm, etc.)")

    @slack_app.action("slack_todo_edit")
    async def handle_slack_edit(ack, body, respond):
        await ack()
        payload = json.loads(body["actions"][0]["value"])
        todo_id = payload["todo_id"]
        await respond(replace_original=True, text=f"Edit Agenda & Extend Todo [#{todo_id}]\nReply with updated information and deadline.")

    @slack_app.action("slack_todo_del")
    async def handle_slack_del(ack, body, respond):
        await ack()
        payload = json.loads(body["actions"][0]["value"])
        todo_id, acc_id = payload["todo_id"], payload["account_id"]
        deleted = await delete_todo(acc_id=acc_id, todo_id=todo_id)
        msg = f"Deleted Todo [#{todo_id}]." if deleted else f"Todo #{todo_id} was not found!"
        await respond(replace_original=True, text=msg)

    async def _send_reminder(slack_user_id: str, message: str):
        dm = await slack_app.client.conversations_open(users=slack_user_id)
        channel_id = dm["channel"]["id"]
        await slack_app.client.chat_postMessage(channel=channel_id, text=f"!! Reminder:\n{message}")

    async def _send_overdue(slack_user_id: str, todo: dict):
        dm = await slack_app.client.conversations_open(users=slack_user_id)
        channel_id = dm["channel"]["id"]
        todo_id = todo["id"]
        btn_val = json.dumps({"todo_id": todo_id, "account_id": todo["account_id"]})
        text_fallback = f"!! Overdue Todo [#{todo_id}]: '{todo['title']}'\nDeadline was {todo['due_at']}."
        await slack_app.client.chat_postMessage(
            channel=channel_id,
            text=text_fallback,
            blocks=[
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"{text_fallback}\nPick an action."
                    },
                },
                {
                    "type": "actions",
                    "elements": [
                        {
                            "type": "button",
                            "text": {"type": "plain_text", "text": "Custom Extend"},
                            "style": "primary",
                            "action_id": "slack_todo_ext_custom",
                            "value": btn_val,
                        },
                        {
                            "type": "button",
                            "text": {"type": "plain_text", "text": "Edit Agenda & Extend"},
                            "action_id": "slack_todo_edit",
                            "value": btn_val,
                        },
                        {
                            "type": "button",
                            "text": {"type": "plain_text", "text": "Delete"},
                            "style": "danger",
                            "action_id": "slack_todo_del",
                            "value": btn_val,
                        },
                    ],
                },
            ],
        )

    register_platform_senders("slack", _send_reminder, _send_overdue)
    return AsyncSocketModeHandler(slack_app, config.sk_app_token)