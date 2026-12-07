"""Append-only audit trail of every tool call made on behalf of a user.

One JSON object per line. Destination: AUDIT_LOG_FILE (default logs/audit.jsonl
under the repo root); set AUDIT_LOG_FILE=- to write to stderr only (useful on
Railway, where the platform collects stderr).
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).parents[4]
_lock = threading.Lock()
_log = logging.getLogger("core_tools.audit")


def _destination() -> str:
    return os.getenv("AUDIT_LOG_FILE", str(_ROOT / "logs" / "audit.jsonl"))


def record(
    *,
    surface: str,
    user_id: str | None,
    role: str | None,
    action: str,
    target: str,
    args: dict[str, Any],
    decision: str,
    reason: str | None = None,
    duration_ms: float | None = None,
    result_size: int | None = None,
) -> dict[str, Any]:
    """Write one audit event and return it (returned for tests and callers)."""
    event = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "surface": surface,
        "user_id": user_id,
        "role": role,
        "action": action,          # "tool" | "resource" | "prompt" | "auth"
        "target": target,          # tool name, resource URI, prompt name
        "args": args,
        "decision": decision,      # "allow" | "deny" | "error"
        "reason": reason,
        "duration_ms": None if duration_ms is None else round(duration_ms, 1),
        "result_size": result_size,
    }
    line = json.dumps(event, default=str)
    dest = _destination()
    try:
        with _lock:
            if dest == "-":
                print(line, file=sys.stderr, flush=True)
            else:
                path = Path(dest)
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
    except OSError:
        # Never let audit I/O failure break the request, but make it loud.
        _log.exception("Failed to write audit event: %s", line)
    return event
