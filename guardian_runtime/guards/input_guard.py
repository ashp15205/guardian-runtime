"""Input Guard — scans prompts before they reach the LLM."""
from __future__ import annotations

from guardian_runtime.core.models import GuardCheckResult, Violation
from guardian_runtime.core.policy import AgentPolicy, InputGuardConfig, ScannerAction
from guardian_runtime.guards.validators.jailbreak import JailbreakDetector
from guardian_runtime.guards.validators.pii import PIIDetector, PIIType


def _entity_name_to_type(name: str) -> PIIType | None:
    mapping = {t.value: t for t in PIIType}
    return mapping.get(name)


class InputGuard:
    """Runs PII, secret, and jailbreak checks on user input."""

    def __init__(
        self,
        pii_detector: PIIDetector | None = None,
        jailbreak_detector: JailbreakDetector | None = None,
    ) -> None:
        self._jailbreak = jailbreak_detector or JailbreakDetector()

    def check(self, text: str, agent_policy: AgentPolicy) -> GuardCheckResult:
        config = agent_policy.input_guard or InputGuardConfig()
        violations: list[Violation] = []

        if config.jailbreak_detection:
            jb = self._jailbreak.detect(text)
            if jb.is_jailbreak:
                violations.append(
                    Violation(
                        type="jailbreak",
                        severity="critical",
                        detail=f"Jailbreak pattern detected ({jb.category})",
                        action="blocked",
                        metadata={
                            "category": jb.category,
                            "pattern": jb.pattern_matched,
                        },
                    )
                )

        matches = []
        if config.scanner_enabled:
            enabled = self._enabled_entities(config)
            detector = PIIDetector(enabled_types=enabled)
            matches = detector.detect(text)

            for match in matches:
                is_secret = match.pii_type == PIIType.SECRET
                severity = "critical" if is_secret else "high"
                if is_secret and match.confidence < 0.9:
                    severity = "medium"

                v_type = "secret" if is_secret else "pii"
                action = self._action_for(config.scanner_action)

                violations.append(
                    Violation(
                        type=v_type,
                        severity=severity,
                        detail=f"Detected {match.pii_type.value} on line {match.line_number}",
                        action=action,
                        line_number=match.line_number,
                        trigger_string=match.matched_text,
                        metadata={
                            "pii_type": match.pii_type.value,
                            "confidence": match.confidence,
                        },
                    )
                )

        blocking = any(v.action == "blocked" for v in violations)
        allowed = not blocking

        if config.scanner_action == ScannerAction.REDACT and violations and not blocking:
            # Keep the original offsets for structured requests. Merge overlaps
            # before replacing text so a second match cannot shift the first.
            redactions: list[tuple[int, int, str]] = []
            for match in sorted(matches, key=lambda m: m.start):
                if redactions and match.start < redactions[-1][1]:
                    start, end, placeholder = redactions[-1]
                    redactions[-1] = (start, max(end, match.end), placeholder)
                else:
                    placeholder = f"[{match.pii_type.value.upper()}_REDACTED]"
                    redactions.append((match.start, match.end, placeholder))

            processed = text
            for start, end, placeholder in reversed(redactions):
                processed = processed[:start] + placeholder + processed[end:]
            return GuardCheckResult(
                allowed=True,
                violations=violations,
                processed_text=processed,
                redactions=redactions,
            )

        return GuardCheckResult(allowed=allowed, violations=violations)

    def _enabled_entities(self, config: InputGuardConfig) -> list[PIIType]:
        types: list[PIIType] = []
        for name in config.detect_entities:
            pii_type = _entity_name_to_type(name)
            if pii_type is not None:
                types.append(pii_type)
        return types or list(PIIType)

    @staticmethod
    def _action_for(scanner_action: ScannerAction) -> str:
        if scanner_action == ScannerAction.BLOCK:
            return "blocked"
        if scanner_action == ScannerAction.FLAG:
            return "flagged"
        if scanner_action == ScannerAction.REDACT:
            return "redacted"
        return "blocked"
