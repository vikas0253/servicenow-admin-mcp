from __future__ import annotations

from typing import Any


def needs_confirmation(action: str, target: Any) -> dict[str, Any]:
    """Returned by destructive tools when called without confirm=True."""
    return {
        "status": "confirmation_required",
        "action": action,
        "target": target,
        "message": "Nothing was changed. Show this to the user and, if they agree, "
        "call the tool again with confirm=true.",
    }


def done(action: str, result: Any) -> dict[str, Any]:
    return {"status": "ok", "action": action, "result": result}
