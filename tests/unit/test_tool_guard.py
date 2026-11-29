from guardian_runtime.core.policy import AgentPolicy, ToolConfig
from guardian_runtime.guards.tool_guard import ToolGuard


def test_tool_guard_denies_by_default():
    decision = ToolGuard().check("shell.execute", {"command": "pwd"}, AgentPolicy(tools=ToolConfig()))
    assert decision.action == "deny"


def test_tool_guard_precedence_is_deny_then_approval_then_allow():
    policy = AgentPolicy(tools=ToolConfig(
        allowed=["filesystem.*"],
        approval_required=["filesystem.write"],
        denied=["filesystem.write"],
    ))
    assert ToolGuard().check("filesystem.write", {}, policy).action == "deny"
    assert ToolGuard().check("filesystem.read", {}, policy).action == "allow"


def test_tool_guard_validates_arguments():
    policy = AgentPolicy(tools=ToolConfig(
        allowed=["shell.execute"],
        argument_validation={"shell.execute": {"command": {"type": "string", "pattern": r"^git (diff|status)$"}}},
    ))
    guard = ToolGuard()
    assert guard.check("shell.execute", {"command": "git status"}, policy).action == "allow"
    denied = guard.check("shell.execute", {"command": "rm -rf /"}, policy)
    assert denied.action == "deny"
    assert denied.violations
