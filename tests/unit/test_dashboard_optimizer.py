"""Unit tests for dashboard optimizer savings stats and endpoint."""
from fastapi.testclient import TestClient

from guardian_runtime.dashboard.server import _compute_optimizer_stats, create_dashboard_app


def test_compute_optimizer_stats_inactive():
    stats = _compute_optimizer_stats([{"event": "allowed", "metadata": {}}])
    assert stats["active"] is False
    assert stats["total_runs"] == 0
    assert stats["total_tokens_saved"] == 0
    assert stats["total_cost_saved"] == 0.0
    assert stats["actions_breakdown"] == {}


def test_compute_optimizer_stats_active():
    records = [
        {
            "event": "optimizer_savings",
            "metadata": {
                "tokens_saved": 120,
                "estimated_cost_saved": 0.00018,
                "actions_taken": ["whitespace_normalization", "system_prompt_deduplication"],
            },
        },
        {
            "event": "optimizer_savings",
            "metadata": {
                "tokens_saved": 80,
                "estimated_cost_saved": 0.00012,
                "actions_taken": ["whitespace_normalization"],
            },
        },
    ]
    stats = _compute_optimizer_stats(records)
    assert stats["active"] is True
    assert stats["total_runs"] == 2
    assert stats["total_tokens_saved"] == 200
    assert stats["total_cost_saved"] == 0.0003
    assert stats["actions_breakdown"] == {
        "whitespace_normalization": 2,
        "system_prompt_deduplication": 1,
    }


def test_api_optimizer_stats_endpoint(monkeypatch):
    monkeypatch.setattr(
        "guardian_runtime.dashboard.server._read_all_logs",
        lambda: [
            {
                "event": "optimizer_savings",
                "metadata": {
                    "tokens_saved": 50,
                    "estimated_cost_saved": 0.00005,
                    "actions_taken": ["history_trimming"],
                },
            }
        ],
    )
    client = TestClient(create_dashboard_app())
    resp = client.get("/api/optimizer-stats")
    assert resp.status_code == 200
    data = resp.json()
    assert data["active"] is True
    assert data["total_tokens_saved"] == 50
    assert data["actions_breakdown"] == {"history_trimming": 1}
