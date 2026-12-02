"""Runs one analysis request on the user's local Claude Code, headless, with structured output.

Every call uses the model and effort chosen in Settings (default Sonnet 5.5, Medium), disables tools unless
Claude has to look at images, and asks for JSON that matches a schema. Python then validates the *content*
(coverage, budgets, ids); when Claude's answer is rejected it is shown the reason and asked to correct it.
Every attempt (prompt, schema, response, verdict) is saved to the project so results can be reused and audited.
"""
import json
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from app.ai import claude_cli
from app.ai.link import ClaudeLink
from app.core.errors import AppError
from app.storage.file_storage import write_json_atomic

DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_EFFORT = "medium"
BACKOFF_BASE = 3.0  # seconds; module-level so tests can zero it
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Picture planning is the hardest judgement in the flow, so these steps never run below High, whatever Settings says.
STAGE_MIN_EFFORT = {"action_sequence": "high", "visual_plan": "high"}
EFFORT_RANK = ["low", "medium", "high", "xhigh", "max"]

Validate = Callable[[dict], None]  # raises ValueError("why") to have Claude correct its answer


@dataclass
class ClaudeResult:
    data: dict
    model: str
    effort: str
    elapsed_ms: int
    cost_usd: float
    attempts: int


class ClaudeRunner:
    def __init__(self, link: ClaudeLink) -> None:
        self.link = link

    def config(self, stage: Optional[str] = None) -> tuple[str, str]:
        """(model, effort) a stage will use: the Settings choice, raised to the stage's minimum effort if it has one."""
        s = self.link.settings
        effort = s.get("effort") or DEFAULT_EFFORT
        floor = STAGE_MIN_EFFORT.get(stage or "")
        if floor and effort in EFFORT_RANK and EFFORT_RANK.index(effort) < EFFORT_RANK.index(floor):
            effort = floor
        return s.get("model") or DEFAULT_MODEL, effort

    # ------------------------------------------------------------------ public
    def call(
        self, *, stage: str, prompt: str, schema: dict, validate: Optional[Validate] = None, images_dir: Optional[Path] = None,
        log_dir: Optional[Path] = None, timeout: float = 420.0, repair_attempts: int = 2, transient_retries: int = 2,
    ) -> ClaudeResult:
        mode = self.link.settings["mode"]
        if mode == "api":
            raise AppError("claude_mode_unsupported", "The editing pipeline needs Claude Code. Switch the Claude link to 'Claude Code on this computer' in Settings.", 409)
        if mode != "cli":
            raise AppError("claude_not_configured", "Claude is not linked. Link Claude Code in Settings first.", 409)
        exe = self.link.resolve_cli()
        if not exe:
            raise AppError("cli_not_found", "Claude Code was not found on this computer.", 409)

        model, effort = self.config(stage)
        current, last_error, total_ms, total_cost = prompt, "", 0, 0.0
        for attempt in range(1, repair_attempts + 2):
            started = time.monotonic()
            raw = self._invoke(exe, current, schema, images_dir, model, effort, timeout, transient_retries)
            elapsed = int((time.monotonic() - started) * 1000)
            total_ms += elapsed
            total_cost += float(raw.get("total_cost_usd") or 0.0)

            data = raw.get("structured_output")
            if not isinstance(data, dict):
                data = self._parse_text(raw.get("result"))
            problem = None
            if not isinstance(data, dict):
                problem = "The answer was not a JSON object that matches the schema."
            elif validate:
                try:
                    validate(data)
                except ValueError as e:
                    problem = str(e)
            self._log(log_dir, stage, attempt, model, effort, current, schema, raw, problem, elapsed, images_dir)
            if problem is None:
                return ClaudeResult(data=data, model=model, effort=effort, elapsed_ms=total_ms, cost_usd=round(total_cost, 4), attempts=attempt)
            last_error = problem
            current = f"{prompt}\n\n### CORRECTION NEEDED\nYour previous answer was rejected: {problem}\nReturn the complete corrected answer."
        raise AppError("claude_invalid_output", f"Claude's answer was not accepted after {repair_attempts + 1} attempts: {last_error}", 502, {"stage": stage, "reason": last_error})

    # ------------------------------------------------------------------ internals
    def _invoke(self, exe: str, prompt: str, schema: dict, images_dir: Optional[Path], model: str, effort: str, timeout: float, retries: int) -> dict:
        args = [
            exe, "-p", "--output-format", "json", "--model", model, "--effort", effort, "--no-session-persistence",
            "--disable-slash-commands", "--setting-sources", "", "--json-schema", json.dumps(schema),
        ]
        if images_dir:
            args += ["--tools", "Read", "--allowedTools", "Read", "--add-dir", str(images_dir)]
        else:
            args += ["--tools", ""]
        delay = BACKOFF_BASE
        for attempt in range(retries + 1):
            with tempfile.TemporaryDirectory(prefix="wae_claude_") as tmp:
                try:
                    proc = subprocess.run(
                        args, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                        cwd=str(images_dir) if images_dir else tmp, env=claude_cli.clean_env(), creationflags=NO_WINDOW,
                    )
                except subprocess.TimeoutExpired:
                    raise AppError("claude_timeout", f"Claude did not answer within {int(timeout)} seconds.", 504) from None
                except OSError as e:
                    raise AppError("claude_unavailable", f"Could not start Claude Code: {e}", 502) from e
            text = proc.stdout.strip()
            raw: dict[str, Any] = {}
            try:
                raw = json.loads(text[text.index("{"):])
            except (ValueError, json.JSONDecodeError):
                pass
            blob = f"{raw.get('result') or ''} {proc.stderr or ''} {text if not raw else ''}".lower()
            if raw and not raw.get("is_error"):
                return raw
            kind = self._classify(blob, raw)
            if kind == "transient" and attempt < retries:
                time.sleep(delay)
                delay *= 2
                continue
            self._raise_for(kind, raw, proc)
        raise AppError("claude_unavailable", "Claude Code did not answer.", 502)  # pragma: no cover

    @staticmethod
    def _classify(blob: str, raw: dict) -> str:
        if any(k in blob for k in ("usage limit", "limit reached", "rate limit", "quota", "credit balance", "too many requests")):
            return "usage_limit"
        if any(k in blob for k in ("not logged in", "/login", "invalid api key", "authentication", "please run claude")):
            return "not_logged_in"
        if "overloaded" in blob or raw.get("api_error_status") in (500, 502, 503, 529):
            return "transient"
        return "error"

    @staticmethod
    def _raise_for(kind: str, raw: dict, proc: subprocess.CompletedProcess) -> None:
        detail = (str(raw.get("result") or "") or proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()[:400]
        if kind == "usage_limit":
            reset = re.search(r"\|(\d{9,})", detail)
            raise AppError("claude_usage_limit", "Your Claude usage limit has been reached. Try again later.", 429, {"detail": detail, "resets_at_epoch": int(reset.group(1)) if reset else None})
        if kind == "not_logged_in":
            raise AppError("claude_not_logged_in", "Claude Code is not signed in. Open Claude Code and type /login.", 401)
        if kind == "transient":
            raise AppError("claude_overloaded", "Claude is overloaded right now. Try again in a moment.", 503, {"detail": detail})
        raise AppError("claude_error", f"Claude Code reported an error: {detail}", 502)

    @staticmethod
    def _parse_text(text: Any) -> Optional[dict]:
        if not isinstance(text, str):
            return None
        t = text.strip()
        t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
        try:
            data = json.loads(t[t.index("{"): t.rindex("}") + 1])
            return data if isinstance(data, dict) else None
        except ValueError:
            return None

    @staticmethod
    def _log(log_dir: Optional[Path], stage: str, attempt: int, model: str, effort: str, prompt: str, schema: dict, raw: dict,
             problem: Optional[str], elapsed_ms: int, images_dir: Optional[Path]) -> None:
        if not log_dir:
            return
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        try:
            write_json_atomic(Path(log_dir) / f"{stage}_{stamp}_a{attempt}.json", {
                "schema_version": 1, "stage": stage, "attempt": attempt, "model": model, "effort": effort, "elapsed_ms": elapsed_ms,
                "cost_usd": raw.get("total_cost_usd"), "images_dir": str(images_dir) if images_dir else None,
                "rejected_reason": problem, "prompt": prompt, "schema": schema, "response": raw,
            })
        except OSError:
            pass  # a full disk must not turn a good answer into a failure
