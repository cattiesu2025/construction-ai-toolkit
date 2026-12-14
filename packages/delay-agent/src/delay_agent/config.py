import os
import sys
from pathlib import Path
from dotenv import load_dotenv

# Ensure workspace packages are importable (needed when .pth file processing is unreliable)
_root = Path(__file__).parents[4]
for _pkg in ["core-tools", "delay-agent", "mcp-server"]:
    _src = str(_root / "packages" / _pkg / "src")
    if _src not in sys.path:
        sys.path.insert(0, _src)

load_dotenv(Path(__file__).parents[4] / ".env")

ANTHROPIC_API_KEY: str | None = os.getenv("ANTHROPIC_API_KEY")  # only needed for anthropic:* models
SLACK_WEBHOOK_URL: str = os.getenv("SLACK_WEBHOOK_URL", "")
SLACK_DRY_RUN: bool = os.getenv("SLACK_DRY_RUN", "").lower() in ("1", "true", "yes")
# Provider spec: "anthropic:claude-sonnet-4-6" (or bare "claude-...") or "ollama:qwen2.5:7b"
AGENT_MODEL: str = os.getenv("AGENT_MODEL", "anthropic:claude-sonnet-4-6")
# hybrid: code grades severity and sends the alert, the LLM explains (default).
# autonomous: the LLM drives the tools, grades and alerts on its own (baseline).
AGENT_MODE: str = os.getenv("AGENT_MODE", "hybrid")
# Hybrid mode: run the ReAct root-cause investigation at or above this severity.
INVESTIGATE_THRESHOLD: str = os.getenv("INVESTIGATE_THRESHOLD", "HIGH")
AGENT_MAX_ITERATIONS: int = int(os.getenv("AGENT_MAX_ITERATIONS", "10"))
SCHEDULE_CRON: str = os.getenv("SCHEDULE_CRON", "0 7 * * *")
ALERT_THRESHOLD: str = os.getenv("ALERT_THRESHOLD", "MEDIUM")
