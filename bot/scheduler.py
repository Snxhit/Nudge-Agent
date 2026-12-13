import logging
from typing import Awaitable, Callable
import asyncio
from telegram import InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import ContextTypes
from bot.database import fetch_due_reminders, mark_reminder_sent, fetch_newly_overdue_todos, mark_overdue_prompted

logger = logging.getLogger(__name__)

ReminderSender = Callable[[str, str], Awaitable[None]]
OverdueSender = Callable[[str, dict], Awaitable[None]]

_reminder_senders: dict[str, ReminderSender] = {}
_overdue_senders: dict[str, OverdueSender] = {}

def register_platform_senders(platform: str, reminder_sender: ReminderSender, overdue_sender: OverdueSender) -> None:
    _reminder_senders[platform] = reminder_sender
    _overdue_senders[platform] = overdue_sender
    logger.info("Registered scheduler senders for platform: %s", platform)

async def process_tick(context: ContextTypes.DEFAULT_TYPE):
    due_items = await fetch_due_reminders()
    for item in due_items:
        sender = _reminder_senders.get(item["platform"])
        if not sender:
            continue
        try:
            await sender(item["chat_id"], item["message"])
            await mark_reminder_sent(item["id"])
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