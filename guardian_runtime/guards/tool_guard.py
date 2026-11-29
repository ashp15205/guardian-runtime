"""Deterministic authorization for agent tool/action requests."""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from typing import Any

from guardian_runtime.core.policy import AgentPolicy, ArgRuleConfig


@dataclass(frozen=True)
class ToolDecision:
    """Policy decision returned before a tool is executed."""

    action: str  # allow | deny | approval_required
    tool: str
    reason: str
    violations: list[str] = field(default_factory=list)


class ToolGuard:
    """Evaluate tool names and arguments without invoking a model."""

    def check(self, tool: str, arguments: dict[str, Any], agent_policy: AgentPolicy) -> ToolDecision:
        config = agent_policy.tools
        if config is None:
            return ToolDecision("deny", tool, "No tool policy is configured")

        if self._matches(tool, config.denied):
            return ToolDecision("deny", tool, "Tool is explicitly denied")
        if self._matches(tool, config.approval_required):
            action, reason = "approval_required", "Tool requires explicit approval"
        elif self._matches(tool, config.allowed):
            action, reason = "allow", "Tool is explicitly allowed"
        else:
            action, reason = config.default_action, "Default tool policy applies"

        violations = self._validate_arguments(tool, arguments, config.argument_validation)
        if violations:
            return ToolDecision("deny", tool, "Tool arguments failed policy validation", violations)
        return ToolDecision(action, tool, reason)

    @staticmethod
    def _matches(tool: str, patterns: list[str]) -> bool:
        return any(fnmatch.fnmatchcase(tool, pattern) for pattern in patterns)

    @staticmethod
    def _validate_arguments(
        tool: str, arguments: dict[str, Any], rules: dict[str, dict[str, ArgRuleConfig]]
    ) -> list[str]:
        violations: list[str] = []
        selected = next((value for pattern, value in rules.items()
                         if fnmatch.fnmatchcase(tool, pattern)), None)
        if selected is None:
            return violations
        for name, rule in selected.items():
            if name not in arguments:
                violations.append(f"missing argument: {name}")
                continue
            value = arguments[name]
            if rule.type == "string" and not isinstance(value, str):
                violations.append(f"{name} must be a string")
            elif rule.type == "int" and (isinstance(value, bool) or not isinstance(value, int)):
                violations.append(f"{name} must be an integer")
            elif rule.type == "enum" and value not in (rule.values or []):
                violations.append(f"{name} must be one of {rule.values or []}")
            if rule.pattern and isinstance(value, str):
                try:
                    matched = re.fullmatch(rule.pattern, value) is not None
                except re.error:
                    violations.append(f"invalid policy regex for argument: {name}")
                    continue
                if not matched:
                    violations.append(f"{name} does not match the configured pattern")
        return violations
