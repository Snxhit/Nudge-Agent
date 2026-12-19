class Msg:
    def __init__(self, platform: str):
        self.platform = platform.lower()

    # formatting helpers

    def cmd(self, name: str, args: str = "") -> str:
        suffix = f" {args}" if args else ""
        return f"`/{name}{suffix}`"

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