import logging
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from openai import AsyncOpenAI
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.app.async_app import AsyncApp
from bot.config import config
from bot.database import get_or_create_account


logger = logging.getLogger(__name__)


def _is_dm_command(command: dict) -> bool:
    return command.get("channel_id", "").startswith("D") or command.get("channel_name") == "directmessage"

def create_slack_handler() -> AsyncSocketModeHandler:
    slack_app = AsyncApp(token=config.sk_bot_token)

    async def _get_account(slack_uid: str) -> int:
        return await get_or_create_account(platform="slack", platform_uid=slack_uid, chat_id=slack_uid)

    @slack_app.command("/link")
    async def link_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return
        acc_id = await _get_account(command["user_id"])
        await respond(f"Account #{acc_id} ready. Command wired.")

    @slack_app.command("/todos")
    async def todo_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return
        acc_id = await _get_account(command["user_id"])
        await respond(f"Account #{acc_id} ready. Command wired.")

    @slack_app.command("/todos")
    async def todo_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return
        acc_id = await _get_account(command["user_id"])
        await respond(f"Account #{acc_id} ready. Command wired.")

    @slack_app.command("/notes")
    async def note_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return
        acc_id = await _get_account(command["user_id"])
        await respond(f"Account #{acc_id} ready. Command wired.")

    @slack_app.command("/timezone")
    async def todo_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return
        acc_id = await _get_account(command["user_id"])
        await respond(f"Account #{acc_id} ready. Command wired.")

    @slack_app.command("/usage")
    async def todo_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return
        acc_id = await _get_account(command["user_id"])
        await respond(f"Account #{acc_id} ready. Command wired.")

    @slack_app.command("/clearkey")
    async def todo_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return
        acc_id = await _get_account(command["user_id"])
        await respond(f"Account #{acc_id} ready. Command wired.")

    @slack_app.command("/setkey")
    async def todo_cmd(ack, command, respond):
        await ack()
        if not _is_dm_command(command):
            await respond("Nudge Agent only works in Direct Messages!")
            return
        acc_id = await _get_account(command["user_id"])
        await respond(f"Account #{acc_id} ready. Command wired.")

    @slack_app.event("message")
    async def handle_dm(event: dict, say):
        if event.get("bot_id") or event.get("subtype"):
            return
        if event.get("channel_type") != "im":
            return

        slack_user_id = event.get("user", "")
        content = (event.get("text") or "").strip()
        if not slack_user_id or not content:
            return

        acc_id = await _get_account(slack_uid=slack_user_id)
        await say(f"DM received for acc: #{acc_id}")

    return AsyncSocketModeHandler(slack_app, config.sk_app_token)