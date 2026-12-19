import logging
import asyncio
from telegram.ext import Application, CommandHandler, MessageHandler, filters, CallbackQueryHandler, Defaults
from telegram.constants import ParseMode
from bot.config import config
from bot.adapters.telegram_bot import start_command, handle_message, error_handler, handle_todo_callback, timezone_command, todo_command, setkey_command, clearkey_command, usage_command, setup_telegram_scheduler, link_command, notes_command
from bot.adapters.discord_bot import create_discord_client
from bot.adapters.slack_bot import create_slack_handler
from bot.database import init_db
from bot.scheduler import scheduler_loop
from skills import load_skills

logging.basicConfig(format="%(asctime)s | %(levelname)s | %(name)s | %(message)s", level=logging.INFO)

async def post_init(tg_application: Application):
    await init_db()
    logging.info("SQLite database initialised in WAL mode.")

async def run():
    tg_app = Application.builder().token(config.tg_token).defaults(Defaults(parse_mode=ParseMode.HTML)).build()
    tg_app.add_handler(CommandHandler("start", start_command))
    tg_app.add_handler(CommandHandler("link", link_command))
    tg_app.add_handler(CommandHandler("setkey", setkey_command))
    tg_app.add_handler(CommandHandler("clearkey", clearkey_command))
    tg_app.add_handler(CommandHandler("usage", usage_command))
    tg_app.add_handler(CommandHandler("timezone", timezone_command))
    tg_app.add_handler(CommandHandler("todos", todo_command))
    tg_app.add_handler(CommandHandler("notes", notes_command))
    tg_app.add_handler(CallbackQueryHandler(handle_todo_callback, pattern=r"^todo_"))
    tg_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    tg_app.add_error_handler(error_handler)

    await post_init(tg_app)
    await setup_telegram_scheduler(tg_app.bot)

    await tg_app.initialize()
    await tg_app.start()
    await tg_app.updater.start_polling(drop_pending_updates=True)
    logging.info("Telegram part + unified scheduler started!")

    scheduler_tasks = [asyncio.create_task(scheduler_loop(interval_seconds=15))]

    discord_client = None
    if config.dc_token:
        discord_client = create_discord_client()
        scheduler_tasks.append(asyncio.create_task(discord_client.start(config.dc_token)))
        logging.info("Discord adapter starting...")

    slack_handler = None
    if config.sk_app_token and config.sk_bot_token:
        slack_handler = create_slack_handler()
        scheduler_tasks.append(asyncio.create_task(slack_handler.start_async()))
        logging.info("Slack Socket Mode adapter starting...")

    schemas, errors = load_skills()
    logging.info("Loaded %s dynamic skills (with %d errors).", len(schemas), len(errors))

    try:
        await asyncio.Event().wait()
    finally:
        for t in scheduler_tasks:
            t.cancel()
        if discord_client and not discord_client.is_closed():
            await discord_client.close()
        if slack_handler:
            await slack_handler.close_async()
        await tg_app.updater.stop()
        await tg_app.stop()
        await tg_app.shutdown()

if __name__ == "__main__":
    asyncio.run(run())