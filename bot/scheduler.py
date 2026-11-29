import logging
from telegram import InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import ContextTypes
from bot.database import fetch_due_reminders, mark_reminder_sent, fetch_newly_overdue_todos, mark_overdue_prompted

logger = logging.getLogger(__name__)

async def process_tick(context: ContextTypes.DEFAULT_TYPE):
    due_items = await fetch_due_reminders(platform="telegram")
    for item in due_items:
        try:
            await context.bot.send_message(chat_id=int(item["chat_id"]), text=f"!! Reminder:\n{item['message']}")
            await mark_reminder_sent(item["id"])
        except Exception:
            logger.exception("Failed to send reminder #%s", item["id"])

    due_items = await fetch_due_reminders(platform="telegram")
    for item in due_items:
        try:
            await context.bot.send_message(chat_id=int(item["chat_id"]), text=f"!! Reminder:\n{item['message']}")
            await mark_reminder_sent(item["id"])
            logger.info("Sent reminder #%s to chat %s.", item["id"], item["chat_id"])
        except Exception:
            logger.exception("Failed to send reminder: #%s", item["id"])

    overdue_todos = await fetch_newly_overdue_todos(platform="telegram")
    for todo in overdue_todos:
        todo_id = todo["id"]
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Custom Extend", callback_data=f"todo_ext_custom:{todo_id}"),
                    InlineKeyboardButton("Edit Agenda & Extend", callback_data=f"todo_edit:{todo_id}"),
                    InlineKeyboardButton("Delete", callback_data=f"todo_delete:{todo_id}"),
                ],
            ]
        )
        try:
            await context.bot.send_message(
                chat_id=int(todo["source_chat_id"]),
                text=(
                    f"Overdue Todo [#{todo_id}]:\n"
                    f"{todo['title']}\n"
                    f"Deadline was {todo['due_at']} UTC.\n\n"
                    "What do you want to do?"
                ),
                reply_markup=keyboard,
            )
            await mark_overdue_prompted(todo_id=todo_id)
            logger.info("Sent overdue prompt for todo #%s", todo_id)
        except Exception:
            logger.exception("Failed to send overdue prompt for todo #%s.", todo_id)