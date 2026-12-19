import asyncio
import logging
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from openai import AsyncOpenAI, BadRequestError
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.error import NetworkError
from telegram.ext import ContextTypes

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
    to_iso,
    update_account_timezone,
    update_todos,
    utc_now,
)
from bot.llm import run_agent
from bot.scheduler import register_platform_senders

logger = logging.getLogger(__name__)

PROVIDER_PRESETS = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "gemini-3.1-flash-lite"),
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini"),
    "groq": ("https://api.groq.com/openai/v1", "openai/gpt-oss-20b"),
    "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-4o-mini"),
    "hackclub": ("https://ai.hackclub.com/proxy/v1", "google/gemini-3.1-flash-lite"),
}

async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if isinstance(context.error, NetworkError):
        logger.warning("Network error on Telegram: %s", context.error)
        return
    logger.error("Unhandled exception: ", exc_info=context.error)

async def link_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if not update.message or not user or not chat:
        return None

    acc_id = await get_or_create_account("telegram", user.id, chat.id, user.username)

    if not context.args:
        code = await create_link_code(acc_id)
        await update.message.reply_text(
            "Account Link Code:\n\n"
            f"`/link {code}`\n\n"
            "Send this command on Discord or Slack within 10mins to link accounts!"
        )
        return

    _, msg = await redeem_link_code(
        code=context.args[0],
        platform="telegram",
        platform_user_id=user.id,
        chat_id=chat.id,
        username=user.username,
    )
    await update.message.reply_text(msg)

async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if not update.message or not user or not chat:
        return

    acc_id = await get_or_create_account("telegram", user.id, chat.id, user.username)
    tz_name = await get_account_timezone(acc_id)
    byok = await get_account_llm_config(acc_id)
    key_status = f"BYOK ({byok['model']})" if byok else "Hosted Default"
    await update.message.reply_text(
        f"Hey {user.first_name}, I'm Nudge, your new second brain, here to help keep track of your life!\n"
        "I can help make notes, add todo list items and give you reminders.\n\n"
        "Commands:\n"
        "> /todos - Lists active and overdue todos\n"
        "> /timezone <area/city> - Set your local timezone (e.g.: /timezone America/New_York)\n"
        "> /setkey <provider|base_url> <api_key> <model> - Configure your own API key.\n"
        "> /clearkey - Wipe your API key config. (Reverts to hosted default)"
    )

async def setkey_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if not update.message or not user or not chat:
        return None

    try:
        await update.message.delete()
    except Exception:
        pass

    acc_id = await get_or_create_account("telegram", user.id, chat.id, user.username)
    args = context.args or []

    if len(args) < 2:
        byok = await get_account_llm_config(acc_id)
        current = f"`{byok['model']}` via `{byok['base_url']}`" if byok else "None (Hosted Default)"
        await chat.send_message(
            f"Current BYOK: {current}\n\n"
            "Usage:\n"
            "> `/setkey gemini API_KEY model_name_optional`\n"
            "> `/setkey https://api.com/v1/ API_KEY model_name`\n"
            "Presets: `gemini`, `openai`, `groq`, `openrouter`, `hackclub`."
        )
        return

    provider_or_url = args[0].strip()
    api_key = args[1].strip()

    if provider_or_url.lower() in PROVIDER_PRESETS:
        base_url, default_model = PROVIDER_PRESETS[provider_or_url.lower()]
        model = args[2].strip() if len(args) >= 3 else default_model
    else:
        if len(args) < 3:
            await chat.send_message("When passing custom URL, please also pass a model.\n`/setkey url api_key model`")
            return
        base_url = provider_or_url
        if not base_url.lower().startswith("https://"):
            await chat.send_message("Custom URLs must start with https://!")
            return
        model = args[2].strip()

    status_msg = await chat.send_message("Verifiyng API credentials...")
    try:
        test_client = AsyncOpenAI(base_url=base_url, api_key=api_key)
        await test_client.chat.completions.create(model=model, messages=[{"role": "user", "content": "ping pong"}], max_tokens=1)
    except Exception as exc:
        await status_msg.edit_text(f"!! Key verification failed!\n`{exc}`")
        return

    await set_account_llm_config(acc_id, base_url, api_key, model)
    await status_msg.edit_text(f"New config was encrypted and safely saved!")

async def clearkey_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if not update.message or not user or not chat:
        return None

    acc_id = await get_or_create_account("telegram", user.id, chat.id, user.username)
    await clear_account_llm_config(acc_id)
    await update.message.reply_text("Removed your BYOK credentials. Will now use the Hosted Default!")

async def timezone_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if not update.message or not user or not chat:
        return

    acc_id = await get_or_create_account("telegram", user.id, chat.id, user.username)

    if not context.args:
        current_tz = await get_account_timezone(acc_id=acc_id)
        local_now = utc_now().astimezone(ZoneInfo(current_tz)).strftime("%Y-%m-%d %H:%M %Z")
        await update.message.reply_text(
            f"Current timezone: {current_tz} ({local_now})\n"
            "Usage: /timezone America/New_York (or Europe/London, Asia/Kolkata)"
        )
        return

    tz_candidate = context.args[0].strip()
    try:
        tz_obj = ZoneInfo(tz_candidate)
    except ZoneInfoNotFoundError:
        await update.message.reply_text(
            f"Unknown timezone `{tz_candidate}`!\n"
            "Use a standard IANA name."
        )
        return

    await update_account_timezone(acc_id, tz_candidate)
    local_now = utc_now().astimezone(tz_obj).strftime("%Y-%m-%d %H:%M %Z")
    await update.message.reply_text(f"Timezone updated to {tz_candidate} (local time: {local_now})")

async def todo_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if not update.message or not user or not chat:
        return

    acc_id = await get_or_create_account("telegram", user.id, chat.id, user.username)
    tz_name = await get_account_timezone(acc_id)
    tz_obj = ZoneInfo(tz_name)
    todos = await fetch_active_todos(acc_id=acc_id)

    if not todos:
        await update.message.reply_text("No active todos. You're all caught up!")
        return

    lines = [f"Active Todos ({tz_name}):\n"]
    for t in todos:
        local_due = parse_iso(t["due_at"]).astimezone(tz_obj).strftime("%b %d, %I:%M %p %Z")
        prefix = "!! OVERDUE" if t["status"] == "overdue_prompted" else "-"
        lines.append(f"{prefix} [#{t['id']}] {t['title']} - due {local_due}")

    await update.message.reply_text("\n".join(lines))

async def notes_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if not update.message or not user or not chat:
        return

    acc_id = await get_or_create_account("telegram", user.id, chat.id, user.username)

    notes = await fetch_recent_notes(acc_id)

    if not notes:
        await update.message.reply_text("You have no notes!")
        return

    lines = [f"Notes:\n"]
    for n in notes:
        lines.append(f"#{n['id']} - {n['title']}\n> Category: {n['category']}\n> Content: {n['content']}")

    await update.message.reply_text("\n".join(lines))

async def usage_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if not update.message or not user or not chat:
        return None

    acc_id = await get_or_create_account("telegram", user.id, chat.id, user.username)
    byok = await get_account_llm_config(acc_id)

    if byok:
        await update.message.reply_text("Mode: BYOK\nDaily limit: Unlimited.")
        return

    if user.id == config.tg_admin_uid:
        await update.message.reply_text("Mode: Admin\nDaily limit: Unlimited.")
        return

    used = await get_usage_count_today(acc_id)
    limit = config.daily_limit
    await update.message.reply_text(
        "Hosted Default Free Usage (Resets at 00:00 UTC)\n"
        f"Today: {used} / {limit} messages\n\n"
        "You can use your own API for unlimited usage! Run `/setkey`."
    )

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if not update.message or not update.message.text or not user or not chat:
        return

    acc_id = await get_or_create_account("telegram", user.id, chat.id, user.username)

    byok = await get_account_llm_config(acc_id=acc_id)

    base_url = None
    api_key = None
    model = None

    if byok:
        base_url = byok['base_url']
        api_key = byok['api_key']
        model = byok['model']

    if not byok and user.id != config.tg_admin_uid:
        allowed, _ = await check_and_increment_usage(acc_id, config.daily_limit)
        if not allowed:
            await update.message.reply_text(f"You've reached today's request limit. ({config.daily_limit} msgs/day.)\nLimit will reset at UTC 00:00.\n\nSlash commands will still work. Try `/todos`!")
            return

    try:
        reply = await run_agent(
            user_message=update.message.text,
            acc_id=acc_id,
            platform="telegram",
            chat_id=chat.id,
            is_admin=(user.id == config.tg_admin_uid),
            base_url=base_url,
            api_key=api_key,
            model=model,
        )
    except Exception as exc:
        logger.exception("Agent error.")
        reply = f"Error: `{exc}`"

    await update.message.reply_text(reply)

async def handle_todo_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = update.effective_user
    chat = update.effective_chat
    if not query or not query.data or not user or not chat:
        return

    await query.answer()
    acc_id = await get_or_create_account("telegram", user.id, chat.id, user.username)

    action, raw_id = query.data.split(":", 1)
    todo_id = int(raw_id)

    if action == "todo_ext_custom":
        await query.edit_message_text(f"Reply with the new deadline for Todo [#{todo_id}] with the todo id.")

    elif action == "todo_edit":
        await query.edit_message_text(f"Reply with the new deadline and revised agenda for Todo [#{todo_id}] with the todo id.")

    elif action == "todo_delete":
        deleted = await delete_todo(acc_id=acc_id, todo_id=todo_id)
        if deleted:
            await query.edit_message_text(f"Deleted todo [#{todo_id}] and its linked reminders.")
        else:
            await query.edit_message_text(f"Couldn't delete todo [#{todo_id}].")

async def setup_telegram_scheduler(bot):
    async def _send_reminder(chat_id: str, message: str):
        await bot.send_message(chat_id=int(chat_id), text=f"!! Reminder:\n{message}")

    async def _send_overdue(chat_id: str, todo: dict):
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
        await bot.send_message(
            chat_id=int(chat_id),
            text=(
                f"!! Overdue Todo [#{todo_id}]\n"
                f"- {todo['title']}\n"
                f"Deadline was {todo['due_at']}.\n\n"
                "What do you want to do?"
            ),
            reply_markup=keyboard,
        )

    register_platform_senders("telegram", _send_reminder, _send_overdue)