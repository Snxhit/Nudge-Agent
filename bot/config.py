import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

def _require_env(name: str) -> str:
    val = os.getenv(name, "").strip()
    if not val:
        raise RuntimeError(f"Missing required env: {name}")
    return val

@dataclass(frozen=True)
class Config:
    tg_token: str
    tg_admin_uid: str
    dc_token: str
    dc_admin_uid: str
    sk_app_token: str
    sk_bot_token: str
    sk_admin_uid: str
    llm_base: str
    llm_api_key: str
    llm_model: str
    database_path: str
    fernet_key: str
    daily_limit: int

config = Config(
    tg_token=_require_env("TG_BOT_TOKEN"),
    tg_admin_uid=int((os.getenv("TG_ADMIN_USER_ID") or "0").strip()),
    dc_token=os.getenv("DC_BOT_TOKEN", ""),
    dc_admin_uid=int((os.getenv("DC_ADMIN_USER_ID") or "0").strip()),
    sk_app_token=os.getenv("SK_APP_TOKEN", ""),
    sk_bot_token=os.getenv("SK_BOT_TOKEN", ""),
    sk_admin_uid=os.getenv("SK_ADMIN_USER_ID", "0"),
    llm_base=_require_env("LLM_BASE_URL"),
    llm_api_key=_require_env("LLM_API_KEY"),
    llm_model=_require_env("LLM_MODEL"),
    database_path=os.getenv("DATABASE_PATH", "data/nudge.db"),
    fernet_key=_require_env("FERNET_ENCRYPTION_KEY"),
    daily_limit=int(os.getenv("DAILY_REQUEST_LIMIT", "25"))
)