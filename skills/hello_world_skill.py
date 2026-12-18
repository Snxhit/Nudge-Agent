import json
from datetime import datetime, timezone

TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "ping_pong_skill",
        "description": "Diagnostic skill to verify skill loader.",
        "parameters": {
            "type": "object",
            "properties": {
                "note": {"type": "string", "description": "Optional text to echo back to the user!"},
            },
        },
    },
}

async def run(args: dict, ctx: dict) -> str:
    return json.dumps(
        {
            "status": "ok",
            "echo": args.get("note", "pong"),
            "platform": ctx.get("platform"),
            "account_id": ctx.get("account_id"),
            "utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    )