"""Detect trials whose harness exited cleanly but never got to work.

The season runner trusts a zero exit plus an oracle score. Some harnesses
report a fatal setup failure on their own output and still exit zero, so the
oracle then scores the untouched repository. This check reads a trial's
retained native output and names that failure.

Every rule anchors on a line the harness itself writes (its own error event or
log line), never on free text, because task data can quote the same words: the
task-064 fixtures contain ``HTTP 401`` and transcripts that read them are real
work.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

AUTHENTICATION_UNAVAILABLE = "authentication_unavailable"
TOOL_RUNNER_UNAVAILABLE = "harness_tool_runner_unavailable"
WORKSPACE_REFUSED = "workspace_refused_by_harness_sandbox"

CODEX_TOOL_ITEM_TYPES = frozenset(
    {
        "command_execution",
        "file_change",
        "mcp_tool_call",
        "dynamic_tool_call",
        "web_search",
        "computer_action",
    }
)

NATIVE_OUTPUT_FILES = ("stdout.raw", "stderr.raw")

# Hermes prints the provider's rejection as a bare final line and exits 0.
_EXPIRED_TOKEN_LINE = re.compile(r"^HTTP 401: .*token is expired", re.IGNORECASE)
_CODE_MODE_FAILURE = "failed to spawn code-mode host"
_NANOBOT_GUARD_ABORT = "blocked by workspace/safety guard; aborting turn"
_NANOBOT_TOOL_CALL = re.compile(r"nanobot\.agent\.loop:before_execute_tools:\d+ - Tool call: (\w+)\(")
_NANOBOT_WRITE_TOOLS = frozenset({"write_file", "edit_file"})
_MAX_EVIDENCE_TEXT = 240


@dataclass(frozen=True)
class TrialHealthIssue:
    """A named reason a trial cannot count, with the line that proves it."""

    reason: str
    detail: str
    file: str
    line: int
    text: str

    def as_dict(self) -> dict[str, object]:
        return {
            "invalid_reason": self.reason,
            "detail": self.detail,
            "file": self.file,
            "line": self.line,
            "text": self.text,
        }


def assess_trial_health(harness_id: str, native_dir: Path) -> TrialHealthIssue | None:
    """Return the first harness-reported setup failure, or ``None``."""

    for name in NATIVE_OUTPUT_FILES:
        path = native_dir / name
        if not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        for check in (_expired_sign_in, _codex_runner_unavailable, _nanobot_workspace_refused):
            issue = check(harness_id, name, lines)
            if issue is not None:
                return issue
    return None


def _expired_sign_in(harness_id: str, name: str, lines: list[str]) -> TrialHealthIssue | None:
    for number, line in enumerate(lines, 1):
        if _EXPIRED_TOKEN_LINE.match(line.strip()):
            return _issue(AUTHENTICATION_UNAVAILABLE, "sign-in token expired", name, number, line)
    return None


def _codex_runner_unavailable(
    harness_id: str, name: str, lines: list[str]
) -> TrialHealthIssue | None:
    if harness_id != "codex":
        return None
    failure: tuple[int, str] | None = None
    for number, line in enumerate(lines, 1):
        event = _json_object(line)
        if event is None:
            continue
        item = event.get("item")
        if not isinstance(item, dict):
            continue
        if event.get("type") == "item.started" and item.get("type") in CODEX_TOOL_ITEM_TYPES:
            # A harness that reached a tool did work despite the warning.
            return None
        if (
            failure is None
            and event.get("type") == "item.completed"
            and item.get("type") == "error"
            and _CODE_MODE_FAILURE in str(item.get("message", ""))
        ):
            failure = (number, line)
    if failure is None:
        return None
    return _issue(
        TOOL_RUNNER_UNAVAILABLE,
        "command runner failed to start; no tool call was made",
        name,
        *failure,
    )


def _nanobot_workspace_refused(
    harness_id: str, name: str, lines: list[str]
) -> TrialHealthIssue | None:
    if harness_id != "nanobot":
        return None
    for number, line in enumerate(lines, 1):
        call = _NANOBOT_TOOL_CALL.search(line)
        if call and call.group(1) in _NANOBOT_WRITE_TOOLS:
            # The refusal after a write ends a run that already produced work.
            return None
        if "nanobot.agent.runner" in line and _NANOBOT_GUARD_ABORT in line:
            return _issue(
                WORKSPACE_REFUSED,
                "harness sandbox refused the task folder and ended the turn before any file was written",
                name,
                number,
                line,
            )
    return None


def _json_object(line: str) -> dict[str, object] | None:
    if not line.startswith("{"):
        return None
    try:
        value = json.loads(line)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _issue(reason: str, detail: str, name: str, number: int, line: str) -> TrialHealthIssue:
    text = line.strip()
    if len(text) > _MAX_EVIDENCE_TEXT:
        text = text[:_MAX_EVIDENCE_TEXT] + "…"
    return TrialHealthIssue(reason, detail, name, number, text)
