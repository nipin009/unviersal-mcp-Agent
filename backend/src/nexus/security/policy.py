"""Tool risk classification and approval policy.

Risk is derived from MCP tool annotations (per the MCP spec, a tool that is not read-only is
assumed destructive unless it says otherwise), then refined by name heuristics for outbound
communication, then overridden by rules in config/policy.yaml (first match wins).
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from nexus.mcp.hub import ToolSpec


class Risk(StrEnum):
    READ = "read"
    WRITE = "write"
    DESTRUCTIVE = "destructive"
    EXTERNAL_COMM = "external_comm"


class Approval(StrEnum):
    AUTO = "auto"  # run without asking
    ASK = "ask"  # ask the user (may be remembered for the session)
    ALWAYS = "always"  # ask every single time
    DENY = "deny"  # never run


# Tools whose effect leaves the system on the user's behalf (email, chat, publishing...).
_EXTERNAL = re.compile(
    r"(^|_)(send|reply|forward|post|publish|share|invite|message|comment|tweet|notify)(_|$)",
    re.IGNORECASE,
)


class Rule(BaseModel):
    server: str = "*"
    tool: str | list[str] = "*"  # one glob or a list of globs
    risk: Risk | None = None
    approval: Approval | None = None
    reason: str = ""


class PolicyConfig(BaseModel):
    defaults: dict[Risk, Approval] = Field(
        default_factory=lambda: {
            Risk.READ: Approval.AUTO,
            Risk.WRITE: Approval.ASK,
            Risk.DESTRUCTIVE: Approval.ALWAYS,
            Risk.EXTERNAL_COMM: Approval.ALWAYS,
        }
    )
    rules: list[Rule] = Field(default_factory=list)


@dataclass(frozen=True)
class Decision:
    risk: Risk
    approval: Approval
    reason: str

    @property
    def needs_approval(self) -> bool:
        return self.approval in (Approval.ASK, Approval.ALWAYS)

    def as_dict(self) -> dict[str, Any]:
        return {"risk": self.risk.value, "approval": self.approval.value, "reason": self.reason}


def classify(spec: ToolSpec) -> tuple[Risk, str]:
    a = spec.annotations
    if a is not None and a.read_only_hint:
        return Risk.READ, "annotated read-only"
    if _EXTERNAL.search(spec.name):
        return Risk.EXTERNAL_COMM, "sends or publishes on the user's behalf"
    if a is not None and a.destructive_hint is False:
        return Risk.WRITE, "annotated non-destructive write"
    if a is None:
        return Risk.DESTRUCTIVE, "no annotations (assumed destructive per MCP spec)"
    return Risk.DESTRUCTIVE, "annotated destructive (or not marked non-destructive)"


class PolicyEngine:
    def __init__(self, config: PolicyConfig | None = None) -> None:
        self.config = config or PolicyConfig()

    @classmethod
    def from_file(cls, path: Path) -> PolicyEngine:
        if not path.exists():
            return cls()
        data = yaml.safe_load(path.read_text()) or {}
        return cls(PolicyConfig.model_validate(data))

    def decide(self, spec: ToolSpec) -> Decision:
        risk, reason = classify(spec)
        for rule in self.config.rules:
            patterns = [rule.tool] if isinstance(rule.tool, str) else rule.tool
            if fnmatch.fnmatchcase(spec.server, rule.server) and any(
                fnmatch.fnmatchcase(spec.name, p) for p in patterns
            ):
                risk = rule.risk or risk
                approval = rule.approval or self.config.defaults.get(risk, Approval.ALWAYS)
                return Decision(risk, approval, rule.reason or f"policy rule ({reason})")
        return Decision(risk, self.config.defaults.get(risk, Approval.ALWAYS), reason)
