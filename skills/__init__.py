import importlib.util
import logging
import inspect
from pathlib import Path
from typing import Awaitable, Callable


logger = logging.getLogger(__name__)

SKILLS_DIR = Path(__file__).parent
SkillFn = Callable[[dict, dict], Awaitable[str]]

_skill_schemas: list[dict] = []
_skill_handlers: dict[str, SkillFn] = {}
_skill_errors: dict[str, str] = {}

def load_skills() -> tuple[list[dict], dict[str, str]]:
    _skill_schemas.clear()
    _skill_handlers.clear()
    _skill_errors.clear()

    for path in sorted(SKILLS_DIR.glob("*.py")):
        if path.name.startswith("_"):
            continue

        try:
            spec = importlib.util.spec_from_file_location(f"nudge_skill_{path.stem}", path)
            if not spec or not spec.loader:
                raise RuntimeError("Could not create module spec.")

            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)

            schema = getattr(module, "TOOL_SCHEMA", None)
            runner = getattr(module, "run", None)

            if not isinstance(schema, dict) or schema.get("type") != "function":
                raise ValueError("Missing valid TOOL_SCHEMA with type function!")
            fn_name = schema.get("function", {}).get("name")
            if not fn_name or not isinstance(fn_name, str):
                raise ValueError("Tool name must be non-empty string.")
            if not runner or not inspect.iscoroutinefunction(runner):
                raise ValueError("Missing async def run()!")

            _skill_schemas.append(schema)
            _skill_handlers[fn_name] = runner
            logger.info("Loaded dynamic skill '%s' from %s", fn_name, path.name)

        except Exception as exc:
            _skill_errors[path.name] = str(exc)
            logger.exception("Failed to load skill %s (Skipped!)", path.name)

    return list(_skill_schemas), dict(_skill_errors)

def get_skill_schemas() -> list[dict]:
    return list(_skill_schemas)

def get_skill_errors() -> dict[str, str]:
    return dict(_skill_errors)

def has_skill(name: str) -> bool:
    return name in _skill_handlers

async def run_skill(name: str, args: dict, ctx: dict) -> str:
    handler = _skill_handlers.get(name)
    if not handler:
        raise KeyError(f"Skill '{name}' not found.")
    return await handler(args, ctx)