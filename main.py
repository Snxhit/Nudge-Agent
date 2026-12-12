import logging
from telegram.ext import Application, CommandHandler, MessageHandler, filters, CallbackQueryHandler
from bot.config import config
from bot.handlers import start_command, handle_message, error_handler, handle_todo_callback, timezone_command, todo_command, setkey_command, clearkey_command, usage_command
from bot.database import init_db
from bot.scheduler import process_tick

logging.basicConfig(format="%(asctime)s | %(levelname)s | %(name)s | %(message)s", level=logging.INFO)

async def post_init(application: Application):
    await init_db()
    logging.info("SQLite database initialised in WAL mode.")

def main():
    app = Application.builder().token(config.telegram_token).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("setkey", setkey_command))
    app.add_handler(CommandHandler("clearkey", clearkey_command))
    app.add_handler(CommandHandler("usage", usage_command))
    app.add_handler(CommandHandler("timezone", timezone_command))
    app.add_handler(CommandHandler("todo", todo_command))
    app.add_handler(CallbackQueryHandler(handle_todo_callback, pattern=r"^todo_"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    app.job_queue.run_repeating(process_tick, interval=15, first=5)

    logging.info("Nudge Agent Bot started...")
    app.run_polling(drop_pending_updates=True)

    app.add_error_handler(error_handler)

if __name__ == "__main__":
    main()