import ast
import importlib.util
import inspect
import json
import logging
import re
import subprocess
import tempfile
from pathlib import Path

from skills import SKILLS_DIR, get_skill_errors, load_skills

logger = logging.getLogger(__name__)

_VALID_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")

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
                "Admin-only; Create or overwrite a dynamic skill in skills/. Validate it via ast.parse + import, reload all skills."
                "The Python code MUST define:\n"
                "1. TOOL_SCHEMA (dict with type function where function contains name, description, parameters)\n"
                "2. async def run(args: dict, ctx: dict) -> str\n"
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
                            "Complete Python source code for the skill."
                            "The solution should always be minimal. Any insanely complicated feature requests should be rejected, or split into standalone skills."
                            "Prefer using Python native libraries."
                        ),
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

def _resolve_skill_path(skill_name: str) -> Path:
    clean = skill_name.strip().removesuffix(".py")
    if not _VALID_NAME_RE.match(clean):
        raise ValueError(f"Invalid skill_name '{skill_name}'. Use lowercase, snake case.")
    path = (SKILLS_DIR / f"{clean}.py").resolve()
    return path

def _valid_skill_code(code: str) -> str:
    ast.parse(code)

    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", encoding="utf-8", delete=True) as tmp:
        tmp.write(code)
        tmp.flush()

        spec = importlib.util.spec_from_file_location("nudge_skill_dryrun", tmp.name)
        if not spec or not spec.loader:
            raise RuntimeError("Could not create dryrun module.")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        schema = getattr(module, "TOOL_SCHEMA", None)
        runner = getattr(module, "run", None)

        if not isinstance(schema, dict) or schema.get("type") != "function":
            raise ValueError("TOOL_SCHEMA must be a dict with type function!")
        fn_name = schema.get("function", {}).get("name")
        if not fn_name or not isinstance(fn_name, str):
            raise ValueError("TOOL_SCHEMA function name should be non-empty string.")
        if not runner or not inspect.iscoroutinefunction(runner):
            raise ValueError("Skill must define run function!")
        return fn_name

def _git_commit_skill(path: Path, action: str) -> str | None:
    repo_root = SKILLS_DIR.parent
    try:
        subprocess.run(
            ["git", "add", "--", str(path)],
            cwd=repo_root,
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
        res = subprocess.run(
            ["git", "commit", "-m", f"agent: skill({path.stem}): {action}"],
            cwd=repo_root,
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode == 0:
            return f"Committed: skill({path.stem}): {action}"
        return None
    except Exception as exc:
        logger.warning("Git auto commited skipped for %s cuz: %s", path.name, exc)
        return None

def execute_admin_skill_tool(name: str, args: dict) -> str:
    if name == "list_skills":
        files = sorted(p.stem for p in SKILLS_DIR.glob("*.py") if not p.name.startswith("_"))
        return json.dumps({"skills": files, "errors": get_skill_errors()})

    if name == "read_skill":
        path = _resolve_skill_path(args["skill_name"])
        if not path.exists():
            return json.dumps({"error": f"Skill {path.stem} not found!"})
        return json.dumps({"skill_name": path.stem, "code": path.read_text(encoding="utf-8")})

    if name == "save_skill":
        path = _resolve_skill_path(args["skill_name"])
        code = args["code"]
        existed = path.exists()

        try:
            fn_name = _valid_skill_code(code=code)
        except Exception as exc:
            return json.dumps(
                {
                    "status": "validation_failed",
                    "error": f"{type(exc).__name__}: {exc}",
                    "hint": "Fix the error and call save_skill again.",
                }
            )

        path.write_text(code, encoding="utf-8")
        schemas, errors = load_skills()
        action = "updated" if existed else "created"
        git_comm = _git_commit_skill(path, action)
        return json.dumps(
            {
                "status": "updated" if existed else "created",
                "skill_name": path.stem,
                "tool_name": fn_name,
                "loaded_count": len(schemas),
                "reload_errors": errors,
                "git": git_comm,
            }
        )

    if name == "delete_skill":
        path = _resolve_skill_path(args["skill_name"])
        if not path.exists():
            return json.dumps({"errors": f"Skill `{path.stem}` not found."})
        path.unlink()
        schemas, errors = load_skills()
        git_comm = _git_commit_skill(path, "deleted")
        return json.dumps(
            {
                "status": "deleted",
                "skill_name": path.stem,
                "loaded_count": len(schemas),
                "reload_errors": errors,
                "git": git_comm,
            }
        )

    return json.dumps({"error": f"Unknown admin skills tool: {name}"})