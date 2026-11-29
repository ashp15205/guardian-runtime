"""Regression coverage for policy integrity and deterministic cost limits."""
from __future__ import annotations

from pathlib import Path

import pytest

from guardian_runtime.core.engine import GuardianRuntimeEngine
from guardian_runtime.core.policy import CostConfig, Policy, PolicyValidationError, load_policy
from guardian_runtime.logging.local import LocalLogger
from guardian_runtime.providers.base import ProviderResult


class _Provider:
    name = "openai"

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, model, messages, **kwargs):
        self.calls += 1
        return ProviderResult(content="ok", raw_response={"ok": True}, input_tokens=2, output_tokens=1)


class _Storage:
    def __init__(self, daily: float = 0.0, monthly: float = 0.0) -> None:
        self.daily = daily
        self.monthly = monthly

    def get_daily_spend(self):
        return self.daily

    def get_monthly_spend(self):
        return self.monthly

    def increment_usage(self):
        return 1

    def add_spend(self, amount):
        self.daily += amount
        self.monthly += amount
        return self.daily


@pytest.mark.parametrize("policy_path", sorted(Path("policies").glob("*.yaml")))
def test_bundled_policies_are_strictly_valid(policy_path: Path):
    assert load_policy(policy_path).name


def test_unknown_policy_field_is_rejected(tmp_path: Path):
    policy_path = tmp_path / "invalid.yaml"
    policy_path.write_text("agents:\n  default:\n    input_guard:\n      pii_detection: true\n")

    with pytest.raises(PolicyValidationError, match="pii_detection"):
        load_policy(policy_path)


def test_monthly_budget_blocks_before_provider_call(tmp_path: Path):
    provider = _Provider()
    policy = Policy(agents={"default": {"cost": CostConfig(monthly_budget=1.0)}})
    engine = GuardianRuntimeEngine(
        policy, storage=_Storage(monthly=1.0), logger=LocalLogger(tmp_path / "logs"), providers={"openai": provider}
    )

    response = engine.complete(messages=[{"role": "user", "content": "hello"}], raise_on_block=False)

    assert response.blocked is True
    assert response.violations[0].metadata["period"] == "monthly_budget"
    assert provider.calls == 0


def test_session_budget_blocks_before_provider_call(tmp_path: Path):
    provider = _Provider()
    policy = Policy(agents={"default": {"cost": CostConfig(per_session_limit=0.5)}})
    engine = GuardianRuntimeEngine(
        policy, storage=_Storage(), logger=LocalLogger(tmp_path / "logs"), providers={"openai": provider}
    )
    engine._session_spend["session-1"] = 0.5

    response = engine.complete(
        messages=[{"role": "user", "content": "hello"}], session_id="session-1", raise_on_block=False
    )

    assert response.blocked is True
    assert response.violations[0].type == "session_budget_exceeded"
    assert provider.calls == 0
