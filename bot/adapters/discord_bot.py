import logging
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import discord
from discord import app_commands
from openai import AsyncOpenAI

from bot.config import config
from bot.database import (
    check_and_increment_usage,
    clear_account_llm_config,
    create_link_code,
    delete_todo,
    fetch_active_todos,
    fetch_overdue_prompted_todos,
    fetch_recent_notes,
    get_account_llm_config,
    get_account_timezone,
    get_or_create_account,
    get_usage_count_today,
    parse_iso,
    redeem_link_code,
    set_account_llm_config,
    update_account_timezone,
)
from bot.llm import run_agent
from bot.scheduler import register_platform_senders
from bot.messages import Msg

logger = logging.getLogger(__name__)

m = Msg("discord")

PROVIDER_PRESETS = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "gemini-3.1-flash-lite"),
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini"),
    "groq": ("https://api.groq.com/openai/v1", "openai/gpt-oss-20b"),
    "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-4o-mini"),
    "hackclub": ("https://ai.hackclub.com/proxy/v1", "google/gemini-3.1-flash-lite"),
}

async def _send_chunked(channel: discord.abc.Messageable, text: str):
    for i in range(0, len(text), 1900):
        await channel.send(text[i : i + 1900])

class OverdueTodoView(discord.ui.View):
    def __init__(self, todo_id: int, acc_id: int):
        super().__init__(timeout=None)
        self.todo_id = todo_id
        self.acc_id = acc_id
        self.custom_extend.custom_id = f"todo_ext_custom:{acc_id}:{todo_id}"
        self.edit_and_extend.custom_id = f"todo_edit:{acc_id}:{todo_id}"
        self.delete_tt.custom_id = f"todo_del:{acc_id}:{todo_id}"

    @discord.ui.button(label="Custom Extend", style=discord.ButtonStyle.primary)
    async def custom_extend(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content=f"Custom Extend Todo [**#{self.todo_id}**]\nReply with how long to edit to extend by (e.g.: `2h`, `5pm tomorrow`, etc).", view=None)

    @discord.ui.button(label="Edit Agenda & Extend", style=discord.ButtonStyle.secondary)
    async def edit_and_extend(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content=f"Edit Agenda & Extend Todo [**#{self.todo_id}**]\nReply with updated information and deadline.", view=None)

    @discord.ui.button(label="Delete", style=discord.ButtonStyle.danger)
    async def delete_tt(self, interaction: discord.Interaction, button: discord.ui.Button):
        deleted = await delete_todo(self.acc_id, self.todo_id)
        msg = f"Deleted todo #{self.todo_id}." if deleted else f"Todo #{self.todo_id} was already deleted."
        await interaction.response.edit_message(content=msg, view=None)

class DMOnlyCommandTree(app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild is not None or not isinstance(interaction.channel, discord.DMChannel):
            await interaction.response.send_message("Nudge Agent only works in Direct Messages. Please DM me directly!", ephemeral=True)
            return False
        return True

class NudgeDiscordClient(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(intents=intents)
        self.tree = DMOnlyCommandTree(self)

    async def setup_hook(self):
        for todo in await fetch_overdue_prompted_todos("discord"):
            self.add_view(OverdueTodoView(todo_id=todo["id"], acc_id=todo["account_id"]))
        self._register_slash_commands()
        await self.tree.sync()

    async def on_ready(self):
        logger.info("Discord adapter connected.")

    async def _get_account(self, user: discord.User | discord.Member) -> int:
        acc_id, is_new = await get_or_create_account(platform="discord", platform_uid=user.id, chat_id=user.id, username=str(user))
        if is_new:
            await user.send(m.welcome(user.display_name or str(user), acc_id))
        return acc_id

    def _register_slash_commands(self):
        @self.tree.command(name="link", description="Generates or redeems a cross platform account linking code.")
        @app_commands.allowed_contexts(guilds=False, dms=True, private_channels=False)
        @app_commands.allowed_installs(guilds=False, users=True)
        @app_commands.describe(code="Optional link code from Telegram or Slack.")
        async def link_cmd(interaction: discord.Interaction, code: Optional[str] = None):
            acc_id = await self._get_account(interaction.user)
            if not code:
                generated = await create_link_code(acc_id)
                await interaction.response.send_message(f"Account link code (Account #{acc_id}):\n`/link {generated}`\nUse this on Telegram or Slack within 10 minutes to merge accounts.")
            else:
                _, reply = await redeem_link_code(code=code, platform="discord", platform_user_id=interaction.user.id, chat_id=interaction.user.id, username=str(interaction.user))
                await interaction.response.send_message(reply)

        @self.tree.command(name="todos", description="List your active todos.")
        @app_commands.allowed_contexts(guilds=False, dms=True, private_channels=False)
        @app_commands.allowed_installs(guilds=False, users=True)
        async def todo_cmd(interaction: discord.Interaction):
            await interaction.response.defer()
            acc_id = await self._get_account(interaction.user)
            tz_name = await get_account_timezone(acc_id)
            tz_obj = ZoneInfo(tz_name)
            todos = await fetch_active_todos(acc_id)

            if not todos:
                await interaction.followup.send("No active todos. You're all caught up!")
                return

            lines = [f"!! **Active Todos:**"]
            for t in todos:
                local_due = parse_iso(t["due_at"]).astimezone(tz_obj).strftime("%b %d, %I:%M %p %Z")
                prefix = "!! OVERDUE" if t["status"] == "overdue_prompted" else "-"
                lines.append(f"{prefix} `[#{t['id']}]` {t['title']} - due **{local_due}**")

            full_text = "\n".join(lines)
            for i in range(0, len(full_text), 1900):
                await interaction.followup.send(full_text[i : i + 1900])

        @self.tree.command(name="notes", description="List your recent notes.")
        @app_commands.allowed_contexts(guilds=False, dms=True, private_channels=False)
        @app_commands.allowed_installs(guilds=False, users=True)
        async def note_cmd(interaction: discord.Interaction):
            await interaction.response.defer()
            acc_id = await self._get_account(interaction.user)

            notes = await fetch_recent_notes(acc_id)

            if not notes:
                await interaction.followup.send("You have no notes!")
                return

            lines = [f"Notes:\n"]
            for n in notes:
                lines.append(f"#{n['id']} - {n['title']}\n> Category: {n['category']}\n> Content: {n['content']}")

            full_text = "\n".join(lines)
            for i in range(0, len(full_text), 1900):
                await interaction.followup.send(full_text[i : i + 1900])

        @self.tree.command(name="timezone", description="View or update your timezone.")
        @app_commands.allowed_contexts(guilds=False, dms=True, private_channels=False)
        @app_commands.allowed_installs(guilds=False, users=True)
        @app_commands.describe(tz="IANA timezone name (E.g.: America/New_York)")
        async def timezone_cmd(interaction: discord.Interaction, tz: Optional[str] = None):
            acc_id = await self._get_account(interaction.user)
            if not tz:
                tz_name = await get_account_timezone(acc_id)
                await interaction.response.send_message(f"Current timezone: `{tz_name}`.\n Usage: `/timezone Asia/Kolkata`")
                return
            try:
                ZoneInfo(tz)
            except ZoneInfoNotFoundError:
                await interaction.response.send_message(f"!! Unknown timezone `{tz}`.")
                return
            await update_account_timezone(acc_id, tz)
            await interaction.response.send_message(f"Timezone updated to `{tz}`!")

        @self.tree.command(name="usage", description="Check your daily message limit usage or BYOK status.")
        @app_commands.allowed_contexts(guilds=False, dms=True, private_channels=False)
        @app_commands.allowed_installs(guilds=False, users=True)
        async def usage_cmd(interaction: discord.Interaction):
            acc_id = await self._get_account(interaction.user)

            byok = await get_account_llm_config(acc_id)
            if byok:
                msg = f"Mode: BYOK (`{byok['model']}` - Unlimited.)"
            else:
                used = await get_usage_count_today(acc_id)
                msg = f"Usage today: {used} / {config.daily_limit} msgs."

            if interaction.user.id == config.dc_admin_uid:
                msg = "Mode: Admin\nDaily limit: Unlimited."

            await interaction.response.send_message(msg)

        @self.tree.command(name="clearkey", description="Remove your saved BYOK configuration.")
        @app_commands.allowed_contexts(guilds=False, dms=True, private_channels=False)
        @app_commands.allowed_installs(guilds=False, users=True)
        async def clearkey_cmd(interaction: discord.Interaction):
            acc_id = await self._get_account(interaction.user)
            await clear_account_llm_config(acc_id)
            await interaction.response.send_message("Removed BYOK credentials.")

        @self.tree.command(name="setkey", description="Configure your own LLM API key (BYOK).")
        @app_commands.allowed_contexts(guilds=False, dms=True, private_channels=False)
        @app_commands.allowed_installs(guilds=False, users=True)
        @app_commands.describe(
            provider="Preset provider (Gemini, OpenAI, Groq, HackClub) or custom URL.",
            api_key="An API key from your provider.",
            model="Optional custom model override."
        )
        async def setkey_cmd(interaction: discord.Interaction, provider: str, api_key: str, model: Optional[str] = None):
            await interaction.response.defer(ephemeral=True)
            acc_id = await self._get_account(interaction.user)

            if provider.lower() in PROVIDER_PRESETS:
                base_url, default_model = PROVIDER_PRESETS[provider.lower()]
                chosen_model = model or default_model
            elif provider.startswith("https://") and model:
                base_url, chosen_model = provider, model
            else:
                await interaction.followup.send("Custom URLs must use `https://` and include `model`.")
                return

            test_client = AsyncOpenAI(base_url=base_url, api_key=api_key, timeout=10.0)
            try:
                await test_client.chat.completions.create(
                    model=chosen_model,
                    messages=[{"role": "user", "content": "ping pong"}],
                    max_tokens=1,
                )
            except Exception as exc:
                await interaction.followup.send(f"!! Key verification failed: `{exc}`")
                return
            finally:
                await test_client.close()

            await set_account_llm_config(acc_id, base_url, api_key, chosen_model)
            await interaction.followup.send("Encrypted key and saved credentials.")

    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.content:
            return
        if not isinstance(message.channel, discord.DMChannel):
            return

        content = message.content.strip()
        if not content:
            return

        acc_id = await self._get_account(message.author)
        byok = await get_account_llm_config(acc_id)
        if not byok and str(message.author.id) != str(config.dc_admin_uid):
            allowed, _ = await check_and_increment_usage(acc_id, config.daily_limit)
            if not allowed:
                await message.channel.send(f"!! Daily limit reached! ({config.daily_limit} msgs). Add your own key with /setkey.")
                return

        async with message.channel.typing():
            try:
                reply = await run_agent(user_message=content, acc_id=acc_id, platform="discord", chat_id=message.author.id, is_admin=(message.author.id == config.dc_admin_uid), base_url=byok["base_url"] if byok else None, api_key=byok["api_key"] if byok else None, model=byok["model"] if byok else None)
            except Exception as exc:
                logger.exception("Discord agent error!")
                reply = f"!! Error: {exc}"

        await _send_chunked(message.channel, reply)

def create_discord_client() -> NudgeDiscordClient:
    client = NudgeDiscordClient()

    async def _send_reminder(chat_id: str, message: str):
        user = await client.fetch_user(int(chat_id))
        await user.send(f"!! Reminder:\n{message}")

    async def _send_overdue(chat_id: str, todo: dict):
        user = await client.fetch_user(int(chat_id))
        view = OverdueTodoView(todo_id=todo["id"], acc_id=todo["account_id"])
        await user.send(content=f"!! Overdue Todo [**#{todo['id']}**]:\n{todo['title']}\nDeadline was {todo['due_at']}. What do you want to do?", view=view)

    register_platform_senders("discord", _send_reminder, _send_overdue)
    return client