import asyncio
import logging
from typing import Awaitable, Callable

from telegram.ext import ContextTypes

from bot.config import config
from bot.database import (
    check_and_increment_usage,
    fetch_due_reminders,
    fetch_newly_overdue_todos,
    get_account_llm_config,
    mark_overdue_prompted,
    mark_reminder_sent,
)
from bot.llm import run_agent

logger = logging.getLogger(__name__)

ReminderSender = Callable[[str, str], Awaitable[None]]
OverdueSender = Callable[[str, dict], Awaitable[None]]

_reminder_senders: dict[str, ReminderSender] = {}
_overdue_senders: dict[str, OverdueSender] = {}

def register_platform_senders(platform: str, reminder_sender: ReminderSender, overdue_sender: OverdueSender) -> None:
    _reminder_senders[platform] = reminder_sender
    _overdue_senders[platform] = overdue_sender
    logger.info("Registered scheduler senders for platform: %s", platform)

async def process_tick():
    due_items = await fetch_due_reminders()

    for item in due_items:
        sender = _reminder_senders.get(item["platform"])
        if not sender:
            continue

        msg = item["message"]
        action = item.get("action_prompt")

        if action:
            acc_id = item["account_id"]
            byok = await get_account_llm_config(acc_id)

            allowed = True

            admin_uid = ""
            if (item['platform'] == "telegram"):
                admin_uid = config.tg_admin_uid
            elif (item['platform'] == "discord"):
                admin_uid = config.dc_admin_uid
            else:
                admin_uid = config.sk_admin_uid

            if not byok and str(item['chat_id']) != str(admin_uid):
                allowed, _ = await check_and_increment_usage(acc_id, config.daily_limit)

            if not allowed:
                msg = f"{item['message']}\n\n!! Action didn't run: Daily limit exceeded!\n- Original prompt: {item['action_prompt']}"
            else:
                try:
                    result = await run_agent(
                        user_message=f"[Scheduled Action - Reminder #{item['id']}: {item['message']}]\n{action}",
                        acc_id=acc_id,
                        platform=item['platform'],
                        chat_id=item['chat_id'],
                        is_admin=False,
                        base_url=byok["base_url"] if byok else None,
                        api_key=byok["api_key"] if byok else None,
                        model=byok["model"] if byok else None,
                    )
                    msg = f"{item['message']}\n\n{result}"
                except Exception as exc:
                    logger.exception("Smart action failed for reminder #%s", item['id'])
                    msg = f"{item['message']}\n\n!! Action didn't run: {str(exc)}\n- Original prompt: {item['action_prompt']}"

        try:
            await sender(item['chat_id'], msg)
            await mark_reminder_sent(item['id'])
            logger.info("Sent reminder #%s via %s", item["id"], item["platform"])
        except Exception:
            logger.exception("Failed to send reminder #%s via %s", item["id"], item["platform"])

    overdue_todos = await fetch_newly_overdue_todos()
    for todo in overdue_todos:
        sender = _overdue_senders.get(todo["source_platform"])
        if not sender:
            continue
        try:
            await sender(todo["source_chat_id"], todo)
            await mark_overdue_prompted(todo["id"])
            logger.info("Sent overdue prompt for todo #%s via %s", todo["id"], todo["source_platform"])
        except Exception:
            logger.exception("Failed to send overdue prompt for todo #%s", todo["id"])

async def scheduler_loop(interval_seconds: int = 15):
    await asyncio.sleep(5)
    while True:
        try:
            await process_tick()
        except Exception:
            logger.exception("Unexpected error in scheduler loop.")
        await asyncio.sleep(interval_seconds)