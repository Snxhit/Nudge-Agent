

SKILL_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "list_skills",
            "description": "Admin-only; List all dynamic skills in skills/ and errors.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_skill",
            "description": "Admin-only; Read the Python source code of a dynamic skill.",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_name": {
                        "type": "string",
                        "description": "Filename without extension. (e.g.: hello_world_skill)",
                    },
                },
                "required": ["skill_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_skill",
            "description": (
                "Admin-only; Create or overwrite a dynamic skill in skills/. Validate it via ast.parse + import, reload all skills.",
                "The Python code MUST define:\n",
                "1. TOOL_SCHEMA (dict with type function where function contains name, description, parameters)\n",
                "2. async def run(args: dict, ctx: dict) -> str\n",
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_name": {
                        "type": "string",
                        "description": "Module name without extension in snake case.",
                    },
                    "code": {
                        "type": "string",
                        "description": (
                            "Complete Python source code for the skill.",
                            "The solution should always be minimal. Any insanely complicated feature requests should be rejected, or split into standalone skills.",
                            "Prefer using Python native libraries."
                        )
                    },
                },
                "required": ["skill_name", "code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_skill",
            "description": "Admin-only; Delete a dynamic skill from skills/ and reload skills.",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_name": {
                        "type": "string",
                        "description": "Filename without extension. (e.g.: hello_world_skill)",
                    },
                },
                "required": ["skill_name"],
            },
        },
    },
]