import logging
import asyncio
from telegram.ext import Application, CommandHandler, MessageHandler, filters, CallbackQueryHandler
from bot.config import config
from bot.adapters.telegram_bot import start_command, handle_message, error_handler, handle_todo_callback, timezone_command, todo_command, setkey_command, clearkey_command, usage_command, setup_telegram_scheduler, link_command
from bot.database import init_db
from bot.scheduler import scheduler_loop

logging.basicConfig(format="%(asctime)s | %(levelname)s | %(name)s | %(message)s", level=logging.INFO)

async def post_init(tg_application: Application):
    await init_db()
    logging.info("SQLite database initialised in WAL mode.")

async def run():
    tg_app = Application.builder().token(config.telegram_token).build()
    tg_app.add_handler(CommandHandler("start", start_command))
    tg_app.add_handler(CommandHandler("link", link_command))
    tg_app.add_handler(CommandHandler("setkey", setkey_command))
    tg_app.add_handler(CommandHandler("clearkey", clearkey_command))
    tg_app.add_handler(CommandHandler("usage", usage_command))
    tg_app.add_handler(CommandHandler("timezone", timezone_command))
    tg_app.add_handler(CommandHandler("todo", todo_command))
    tg_app.add_handler(CallbackQueryHandler(handle_todo_callback, pattern=r"^todo_"))
    tg_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    tg_app.add_error_handler(error_handler)

    await post_init(tg_app)
    await setup_telegram_scheduler(tg_app.bot)

    await tg_app.initialize()
    await tg_app.start()
    await tg_app.updater.start_polling(drop_pending_updates=True)
    logging.info("Telegram part + unified scheduler started!")

    scheduler_task = asyncio.create_task(scheduler_loop(interval_seconds=15))

    try:
        await asyncio.Event().wait()
    finally:
        scheduler_task.cancel()
        await tg_app.updater.stop()
        await tg_app.stop()
        await tg_app.shutdown()

if __name__ == "__main__":
    asyncio.run(run())