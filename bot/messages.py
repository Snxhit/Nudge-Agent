from datetime import datetime
from zoneinfo import ZoneInfo
import html

class Msg:
    def __init__(self, platform: str):
        self.platform = platform.lower()

    # formatting helpers

    def b(self, txt: str) -> str:
        if self.platform == "slack":
            return f"*{txt}*"
        if self.platform == "telegram":
            return f"<b>{html.escape(str(txt))}</b>"
        return f"**{txt}**"

    def code(self, txt: str) -> str:
        if self.platform == "telegram":
            return f"<code>{html.escape(str(txt))}</code>"
        return f"`{txt}`"

    def fmt_time(self, dt_utc: datetime, tz_name: str = "UTC") -> str:
        local_dt = dt_utc.astimezone(ZoneInfo(tz_name))
        return local_dt.strftime("%b %d, %I:%M %p %Z")

    def cmd(self, name: str, args: str = "") -> str:
        suffix = f" {args}" if args else ""
        return self.code(f"/{name}{suffix}")

    # core messages

    def welcome(self, name: str, acc_id: int) -> str:
        return (
            f"👋 Hey {name}! Nudge is here.\n\n"
            f"I'm your Second Brain, here to help you reorganise your life.\n"
            f"I can take notes, add todos as well as create custom actions for you.\n\n"
            f"Here is a list of commands to help you start.\n"
            f"{self.cmd('todos')} - Show active & overdue todos\n"
            f"{self.cmd('notes')} - Shows all your notes\n"
            f"{self.cmd('timezone', 'Area/City')} - Set local timezone\n"
            f"{self.cmd('setkey', 'provider api_key model')} - Bring your own key setup\n"
            f"{self.cmd('clearkey')} - Delete your BYOK setup, goes back to hosted default\n"
            f"{self.cmd('usage')} - Check daily LLM usage limits\n"
            f"{self.cmd('link')} - Merge accounts across Telegram, Discord & Slack\n\n"
            f"Or, just send a message here! I can directly do stuff for you!"
        )

    def todo_list(self, todos: list[dict], tz_name: str, parse_iso_fn) -> str:
        if not todos:
            return "🎉 No active todos. You can sit back and relax!"

        lines = [f"📋 {self.b("Active Todos")}\n"]
        for t in todos:
            local_due = self.fmt_time(parse_iso_fn(t["due_at"]), tz_name)
            prefix = "⚠️ OVERDUE" if t["status"] == "overdue_prompted" else "•"
            lines.append(f"{prefix} {self.code(f'#{t["id"]}')} {t['title']} - due {self.b(local_due)}")
        return "\n".join(lines)