TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "echo_skill",
        "description": "Echoes back the input provided by the user.",
        "parameters": {
            "type": "object",
            "properties": {
                "message": {
                    "type": "string",
                    "description": "The message to echo back."
                }
            }
        }
    }
}

async def run(args: dict, ctx: dict) -> str:
    message = args.get("message", "Echo!")
    return f"Echo: {message}"
