import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiosqlite

from bot.config import config
from bot.crypto import decrypt_secret, encrypt_secret

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

def utc_now() -> datetime:
    return datetime.now(timezone.utc)

def to_iso(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def parse_iso(iso_str: str) -> datetime:
    clean = iso_str.strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(clean)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)

def _compute_lead_reminder_iso(due_dt: datetime) -> str | None:
    lead_dt = due_dt - timedelta(hours=6)
    if lead_dt > utc_now():
        return to_iso(lead_dt)
    return None

def format_user_dt(iso_str: str, tz_name: str = "UTC", fmt: str = "%b %d, %Y %I:%M %p %Z") -> str:
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        tz = ZoneInfo("UTC")
    return parse_iso(iso_str).astimezone(tz).strftime(fmt)

@asynccontextmanager
async def get_db():
    db_dir = os.path.dirname(config.database_path)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

    db = await aiosqlite.connect(config.database_path)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL;")
    await db.execute("PRAGMA foreign_keys=ON;")
    try:
        yield db
    finally:
        await db.close()

async def init_db() -> None:
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    async with get_db() as db:
        await db.executescript(schema_sql)
        await db.commit()

async def get_or_create_account(platform: str, platform_uid: str | int, chat_id: str | int, username: str | None = None) -> tuple[int, bool]:
    p_uid = str(platform_uid)
    c_id = str(chat_id)
    now = to_iso(utc_now())

    async with get_db() as db:
        cursor = await db.execute(
            "SELECT account_id FROM platform_links WHERE platform = ? AND platform_user_id = ?",
            (platform, p_uid),
        )
        row = await cursor.fetchone()
        if row:
            account_id = row["account_id"]
            await db.execute(
                """
                UPDATE platform_links
                SET chat_id = ?, username = ?
                WHERE platform = ? AND platform_user_id = ?
                """,
                (c_id, username, platform, p_uid),
            )
            await db.commit()
            return account_id, False

        acc_cursor = await db.execute(
            "INSERT INTO accounts (timezone, created_at) VALUES ('UTC', ?)",
            (now,),
        )
        account_id = acc_cursor.lastrowid

        await db.execute(
            """
            INSERT INTO platform_links (platform, platform_user_id, chat_id, username, account_id, linked_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (platform, p_uid, c_id, username, account_id, now),
        )

        await db.commit()
        return account_id, True

async def get_account_timezone(acc_id: int) -> str:
    async with get_db() as db:
        cursor = await db.execute("SELECT timezone FROM accounts WHERE id = ?", (acc_id,))
        row = await cursor.fetchone()
        return row["timezone"] if row else "UTC"

async def update_account_timezone(acc_id: int, tz_name: str) -> None:
    async with get_db() as db:
        await db.execute("UPDATE accounts SET timezone = ? WHERE id = ?", (tz_name, acc_id))
        await db.commit()

async def set_account_llm_config(acc_id: int, base_url: str, api_key: str, model: str):
    enc_key = encrypt_secret(api_key)
    async with get_db() as db:
        await db.execute(
            """
            UPDATE accounts
            SET llm_base_url = ?, llm_api_key_enc = ?, llm_model = ?
            WHERE id = ?
            """,
            (base_url.strip(), enc_key, model.strip(), acc_id)
        )
        await db.commit()

async def get_account_llm_config(acc_id: int) -> dict | None:
    async with get_db() as db:
        cursor = await db.execute("SELECT llm_base_url, llm_api_key_enc, llm_model FROM accounts WHERE id = ?", (acc_id,))
        row = await cursor.fetchone()
        if not row or not row["llm_api_key_enc"]:
            return None
        return {
            "base_url": row["llm_base_url"],
            "api_key": decrypt_secret(row["llm_api_key_enc"]),
            "model": row["llm_model"],
        }

async def clear_account_llm_config(acc_id: int):
    async with get_db() as db:
        await db.execute(
            """
            UPDATE accounts
            SET llm_base_url = NULL, llm_api_key_enc = NULL, llm_model = NULL
            WHERE id = ?
            """,
            (acc_id,),
        )
        await db.commit()

async def check_and_increment_usage(acc_id: int, daily_limit: int) -> tuple[bool, int]:
    today_utc = utc_now().strftime("%Y-%m-%d")
    async with get_db() as db:
        cursor = await db.execute("SELECT daily_req_count, daily_req_date FROM accounts WHERE id = ?", (acc_id,))
        row = await cursor.fetchone()
        if not row:
            return False, 0

        count = row["daily_req_count"] if row["daily_req_date"] == today_utc else 0
        if count >= daily_limit:
            return False, count

        new_count = count + 1
        await db.execute("UPDATE accounts SET daily_req_count = ?, daily_req_date = ? WHERE id = ?", (new_count, today_utc, acc_id))
        await db.commit()
        return True, new_count

async def get_usage_count_today(acc_id: int) -> int:
    today_utc = utc_now().strftime("%Y-%m-%d")
    async with get_db() as db:
        cursor = await db.execute("SELECT daily_req_count, daily_req_date FROM accounts where id = ?", (acc_id,))
        row = await cursor.fetchone()
        if not row or row["daily_req_date"] != today_utc:
            return 0
        return row["daily_req_count"]

async def create_link_code(acc_id: int) -> str:
    code = secrets.token_hex(3).upper()
    expires_iso = to_iso(utc_now() + timedelta(minutes=10))
    async with get_db() as db:
        await db.execute("DELETE FROM link_codes WHERE expires_at <= ?", (to_iso(utc_now()),))
        await db.execute("INSERT OR REPLACE INTO link_codes (code, account_id, expires_at) VALUES (?, ?, ?)", (code, acc_id, expires_iso))
        await db.commit()
    return code

async def redeem_link_code(code: str, platform: str, platform_user_id: str | int, chat_id: str | int, username: str | None = None) -> tuple[bool, str]:
    clean_code = code.strip().upper()
    p_uid = str(platform_user_id)
    c_id = str(chat_id)
    now_iso = to_iso(utc_now())

    async with get_db() as db:
        cursor = await db.execute("SELECT account_id, expires_at FROM link_codes WHERE code = ?", (clean_code,))
        row = await cursor.fetchone()
        if not row:
            return False, "!! Invalid or already used link code."
        if row["expires_at"] <= now_iso:
            await db.execute("DELETE FROM link_codes WHERE code = ?", (clean_code,))
            await db.commit()
            return False, "!! Used link code has already expired. Generate a fresh one."

        target_acc_id = row["account_id"]

        cur_link = await db.execute("SELECT account_id FROM platform_links WHERE platform = ? AND platform_user_id = ?", (platform, p_uid))
        existing = await cur_link.fetchone()
        old_acc_id = existing["account_id"] if existing else None

        if old_acc_id == target_acc_id:
            await db.execute("DELETE FROM link_codes WHERE code = ?", (clean_code,))
            await db.commit()
            return True, f"This {platform} account is already linked to #{target_acc_id}!"

        if old_acc_id is not None:
            await db.execute("UPDATE notes SET account_id = ? WHERE account_id = ?", (target_acc_id, old_acc_id))
            await db.execute("UPDATE todos SET account_id = ? WHERE account_id = ?", (target_acc_id, old_acc_id))
            await db.execute("UPDATE reminders SET account_id = ? WHERE account_id = ?", (target_acc_id, old_acc_id))
            await db.execute("UPDATE platform_links SET account_id = ? WHERE account_id = ?", (target_acc_id, old_acc_id))

        await db.execute(
            """
            INSERT INTO platform_links (platform, platform_user_id, chat_id, username, account_id, linked_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(platform, platform_user_id) DO UPDATE SET
                account_id = excluded.account_id,
                chat_id = excluded.chat_id,
                username = excluded.username,
                linked_at = excluded.linked_at
            """,
            (platform, p_uid, c_id, username, target_acc_id, now_iso),
        )

        if old_acc_id is not None:
            await db.execute("DELETE FROM accounts WHERE id = ?", (old_acc_id,))

        await db.execute("DELETE FROM link_codes WHERE code = ?", (clean_code,))
        await db.commit()
        return True, f"Linked! Your {platform} account now shares Account #{target_acc_id}"

async def insert_note(acc_id: int, title: str, content: str, category: str = "general") -> int:
    async with get_db() as db:
        cursor = await db.execute(
            """
            INSERT INTO notes (account_id, category, title, content, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (acc_id, category.lower().strip(), title.strip(), content.strip(), to_iso(utc_now()))
        )
        await db.commit()
        return cursor.lastrowid

async def query_notes(acc_id: int, keyword: str) -> list[dict]:
    pattern = f"%{keyword.strip()}%"
    async with get_db() as db:
        cursor = await db.execute(
            """
            SELECT id, category, title, content, created_at
            FROM notes
            WHERE account_id = ? AND (title LIKE ? OR content LIKE ? OR category LIKE ?)
            ORDER BY id DESC
            LIMIT 15
            """,
            (acc_id, pattern, pattern, pattern),
        )
        return [dict(r) for r in await cursor.fetchall()]

async def fetch_recent_notes(acc_id: int, limit: int = 10) -> list[dict]:
    async with get_db() as db:
        cursor = await db.execute(
            """
            SELECT id, category, title, content, created_at
            FROM notes
            WHERE account_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (acc_id, limit),
        )
        return [dict(r) for r in await cursor.fetchall()]

async def update_note(acc_id: int, note_id: int, title: str | None = None, content: str | None = None, category: str | None = None) -> bool:
    async with get_db() as db:
        cursor = await db.execute("SELECT title, content, category FROM notes WHERE id = ? AND account_id = ?", (note_id, acc_id))
        row = await cursor.fetchone()
        if not row:
            return False
        await db.execute(
            "UPDATE notes SET title = ?, content = ?, category = ? WHERE id = ? AND account_id = ?",
            (title.strip() if title else row["title"], content.strip() if content else row["content"], category.strip() if category else row["category"], note_id, acc_id),
        )
        await db.commit()
        return True

async def delete_note(acc_id: int, note_id: int) -> bool:
    async with get_db() as db:
        cursor = await db.execute("DELETE FROM notes WHERE id = ? AND account_id = ?", (note_id, acc_id))
        await db.commit()
        return cursor.rowcount > 0

async def insert_reminder(acc_id: int, platform: str, chat_id: str | int, message: str, due_at_iso: str, todo_id: int | None = None, action_prompt: str | None = None):
    action = action_prompt.strip() if action_prompt else None
    async with get_db() as db:
        cursor = await db.execute(
            """
            INSERT INTO reminders (account_id, todo_id, message, action_prompt, due_at, platform, chat_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (acc_id, todo_id, message.strip(), action, due_at_iso, platform, str(chat_id), to_iso(utc_now())),
        )
        await db.commit()
        return cursor.lastrowid

async def fetch_due_reminders(platform: str | None = None) -> list[dict]:
    now_iso = to_iso(utc_now())
    async with get_db() as db:
        if platform:
            cursor = await db.execute(
                """
                SELECT id, account_id, todo_id, message, action_prompt, due_at, platform, chat_id
                FROM reminders
                WHERE platform = ? AND is_sent = 0 AND due_at <= ?
                ORDER BY due_at ASC
                """,
                (platform, now_iso),
            )
        else:
            cursor = await db.execute(
                """
                SELECT id, account_id, todo_id, message, action_prompt, due_at, platform, chat_id
                FROM reminders
                WHERE is_sent = 0 AND due_at <= ?
                ORDER BY due_at ASC
                """,
                (now_iso,),
            )
        return [dict(r) for r in await cursor.fetchall()]

async def mark_reminder_sent(reminder_id: int):
    async with get_db() as db:
        await db.execute("UPDATE reminders SET is_sent = 1 WHERE id = ?", (reminder_id,))
        await db.commit()

async def delete_reminder(acc_id: int, reminder_id: int) -> bool:
    async with get_db() as db:
        cursor = await db.execute("DELETE FROM reminders WHERE id = ? AND account_id = ? AND is_sent = 0", (reminder_id, acc_id))
        await db.commit()
        return cursor.rowcount > 0

async def insert_todo(acc_id: int, title: str, due_at_iso: str, platform: str, chat_id: str | int) -> dict:
    now_iso = to_iso(utc_now())
    due_dt = parse_iso(due_at_iso)
    normalized_due = to_iso(due_dt)
    lead_iso = _compute_lead_reminder_iso(due_dt)

    async with get_db() as db:
        cursor = await db.execute(
            """
            INSERT INTO todos (account_id, title, due_at, status, source_platform, source_chat_id, created_at)
            VALUES (?, ?, ?, 'active', ?, ?, ?)
            """,
            (acc_id, title.strip(), normalized_due, platform, str(chat_id), now_iso),
        )
        todo_id = cursor.lastrowid

        if lead_iso:
            await db.execute(
                """
                INSERT INTO reminders (account_id, todo_id, message, due_at, platform, chat_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (acc_id, todo_id, f"Todo due in 6 hours: {title.strip()}", lead_iso, platform, str(chat_id), now_iso),
            )

        await db.commit()
        return {
            "todo_id": todo_id,
            "title": title.strip(),
            "due_at_utc": normalized_due,
            "reminder_scheduled_utc": lead_iso,
        }

async def fetch_active_todos(acc_id: int) -> list[dict]:
    async with get_db() as db:
        cursor = await db.execute(
            """
            SELECT id, title, due_at, status, created_at
            FROM todos
            WHERE account_id = ? AND status IN ('active', 'overdue_prompted')
            ORDER BY due_at ASC
            """,
            (acc_id,),
        )
        return [dict(r) for r in await cursor.fetchall()]

async def fetch_newly_overdue_todos(platform: str | None = None) -> list[dict]:
    now_iso = to_iso(utc_now())
    async with get_db() as db:
        if platform:
            cursor = await db.execute(
                """
                SELECT id, account_id, title, due_at, source_platform, source_chat_id
                FROM todos
                WHERE source_platform = ? AND status = 'active' AND due_at <= ?
                ORDER BY due_at ASC
                """,
                (platform, now_iso),
            )
        else:
            cursor = await db.execute(
                """
                SELECT id, account_id, title, due_at, source_platform, source_chat_id
                FROM todos
                WHERE status = 'active' AND due_at <= ?
                ORDER BY due_at ASC
                """,
                (now_iso,),
            )
        return [dict(r) for r in await cursor.fetchall()]

async def fetch_overdue_prompted_todos(platform: str | None = None) -> list[dict]:
    async with get_db() as db:
        if platform:
            cursor = await db.execute(
                """
                SELECT id, account_id, title, due_at, source_platform, source_chat_id
                FROM todos
                WHERE source_platform = ? AND status = 'overdue_prompted'
                """,
                (platform,),
            )
        else:
            cursor = await db.execute(
                """
                SELECT id, account_id, title, due_at, source_platform, source_chat_id
                FROM todos
                WHERE status = 'overdue_prompted'
                """
            )
        return [dict(r) for r in await cursor.fetchall()]

async def update_todos(acc_id: int, todo_id: int, new_title: str | None = None, new_due_at_iso: str | None = None) -> dict | None:
    async with get_db() as db:
        cursor = await db.execute(
            "SELECT * FROM todos WHERE id = ? AND account_id = ? AND status != 'completed'",
            (todo_id, acc_id),
        )
        row = await cursor.fetchone()
        if not row:
            return None

        title = new_title.strip() if new_title else row["title"]
        due_dt = parse_iso(new_due_at_iso) if new_due_at_iso else parse_iso(row["due_at"])
        normalized_due = to_iso(due_dt)

        await db.execute("UPDATE todos SET title = ?, due_at = ?, status = 'active' WHERE id = ? AND account_id = ?", (title, normalized_due, todo_id, acc_id))

        await db.execute("DELETE FROM reminders WHERE todo_id = ? AND is_sent = 0", (todo_id,))

        lead_iso = _compute_lead_reminder_iso(due_dt)
        if lead_iso:
            await db.execute(
                """
                INSERT INTO reminders (account_id, todo_id, message, due_at, platform, chat_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (acc_id, todo_id, f"Todo due in 6 hours: {title}", lead_iso, row["source_platform"], row["source_chat_id"], to_iso(utc_now())),
            )

        await db.commit()
        return {
            "todo_id": todo_id,
            "title": title,
            "due_at_utc": normalized_due,
            "reminder_scheduled_utc": lead_iso,
        }

async def mark_overdue_prompted(todo_id: int):
    async with get_db() as db:
        await db.execute("UPDATE todos SET status = 'overdue_prompted' WHERE id = ?", (todo_id,))
        await db.commit()

async def complete_todo(acc_id: int, todo_id: int) -> bool:
    async with get_db() as db:
        cursor = await db.execute(
            """
            UPDATE todos
            SET status = 'completed'
            WHERE id = ? AND account_id = ? AND status != 'completed'
            """,
            (todo_id, acc_id),
        )
        if cursor.rowcount == 0:
            return False

        await db.execute("DELETE FROM reminders WHERE todo_id = ? AND is_sent = 0", (todo_id,))
        await db.commit()
        return True

async def delete_todo(acc_id: int, todo_id: int) -> bool:
    async with get_db() as db:
        cursor = await db.execute("DELETE FROM todos WHERE id = ? AND account_id = ?", (todo_id, acc_id))
        await db.commit()
        return cursor.rowcount > 0