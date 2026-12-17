#!/usr/bin/env python3
"""
test_claude_hook_live.py -- the Claude Code PreToolUse hook
(amthe_claude_hook.py, 2026-12-17) against the real server.

The hook must refuse what the rules do not allow, count caps across calls
(each call is a new process), ask when told to, stay silent when allowed (so
Claude Code's own permissions still apply), and refuse on any error.
Skipped if target/debug/amthe_parser is not built.
"""
import io
import json
import sys
from pathlib import Path

import pytest

SDK = Path(__file__).resolve().parent
sys.path.insert(0, str(SDK))
import amthe_claude_hook as h  # noqa: E402

BINARY = SDK.parent.parent / "target" / "debug" / "amthe_parser"


@pytest.fixture
def project(tmp_path):
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    rules = tmp_path / h.RULES_FILE
    rules.parent.mkdir(parents=True)
    rules.write_text("# comment\n"
                     "MAY Bash count_at_most=2 count_window_secs=3600\n"
                     "MAY Write count_at_most=10 count_window_secs=3600\n"
                     "MAY mcp__pay__refund <=100 total<=150 window=86400\n")
    return tmp_path


def hook(project, monkeypatch, event, *extra):
    """Run the hook as Claude Code does: JSON on stdin, JSON (or nothing) out."""
    monkeypatch.setattr(sys, "stdin", io.StringIO(event if isinstance(event, str) else json.dumps(event)))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    assert h.main(["--project", str(project), "--binary", str(BINARY), *extra]) == 0
    text = out.getvalue().strip()
    if not text:
        return None, None
    o = json.loads(text)["hookSpecificOutput"]
    assert o["hookEventName"] == "PreToolUse"
    return o["permissionDecision"], o["permissionDecisionReason"]


def bash(cmd):
    return {"tool_name": "Bash", "tool_input": {"command": cmd}}


def test_allowed_is_silent_and_the_count_holds_across_calls(project, monkeypatch):
    assert hook(project, monkeypatch, bash("ls")) == (None, None)
    assert hook(project, monkeypatch, bash("pwd")) == (None, None)
    decision, reason = hook(project, monkeypatch, bash("whoami"))
    assert decision == "deny" and "conditions_not_met" in reason


def test_a_tool_without_a_rule_is_refused(project, monkeypatch):
    decision, reason = hook(project, monkeypatch, {"tool_name": "Edit", "tool_input": {"file_path": "x"}})
    assert decision == "deny" and "default_deny" in reason


def test_ask_after_the_rules_allow(project, monkeypatch):
    ev = {"tool_name": "Write", "tool_input": {"file_path": "a", "content": "b"}}
    assert hook(project, monkeypatch, ev, "--ask", "Write")[0] == "ask"
    # --ask never turns a refusal into a question
    assert hook(project, monkeypatch, {"tool_name": "Edit", "tool_input": {}}, "--ask", "Edit")[0] == "deny"


def test_amount_caps_per_call_and_in_total(project, monkeypatch):
    amt = ("--amount", "mcp__pay__refund=amount")
    refund = lambda n: {"tool_name": "mcp__pay__refund", "tool_input": {"amount": n, "order": "o1"}}  # noqa: E731
    assert hook(project, monkeypatch, refund(500), *amt)[0] == "deny"      # over 100 per call
    assert hook(project, monkeypatch, refund(90), *amt) == (None, None)
    assert hook(project, monkeypatch, refund(90), *amt)[0] == "deny"       # 180 over 150 in total
    assert hook(project, monkeypatch, refund(60), *amt) == (None, None)    # 150 fits
    missing = {"tool_name": "mcp__pay__refund", "tool_input": {"order": "o1"}}
    assert hook(project, monkeypatch, missing, *amt)[0] == "deny"
    assert hook(project, monkeypatch, refund(True), *amt)[0] == "deny"


@pytest.mark.parametrize("event", [
    "not json",
    {"tool_name": "Bash"},
    {"tool_name": "Bash", "tool_input": "ls"},
    {"tool_name": "two words", "tool_input": {}},
    {"tool_input": {}},
])
def test_anything_unreadable_is_refused(project, monkeypatch, event):
    assert hook(project, monkeypatch, event)[0] == "deny"


def test_changed_rules_refuse_until_reset(project, monkeypatch):
    assert hook(project, monkeypatch, bash("ls")) == (None, None)
    rules = project / h.RULES_FILE
    rules.write_text(rules.read_text() + "# only a comment\n")
    assert hook(project, monkeypatch, bash("ls")) == (None, None)        # comments are not rules
    rules.write_text(rules.read_text() + "MAY Edit count_at_most=1 count_window_secs=60\n")
    decision, reason = hook(project, monkeypatch, bash("ls"))
    assert decision == "deny" and "reset" in reason
    assert h.main(["--project", str(project), "reset"]) == 0
    assert hook(project, monkeypatch, bash("ls")) == (None, None)


def test_no_rules_file_refuses(tmp_path, monkeypatch):
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    assert hook(tmp_path, monkeypatch, bash("ls"))[0] == "deny"


def test_install_writes_rules_hook_and_deny_rules_once(tmp_path, monkeypatch):
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"permissions": {"deny": ["Bash(rm:*)"]},
                                    "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
                                        {"type": "command", "command": "my-own-hook"}]}]}}))
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    args = ["--project", str(tmp_path), "--binary", str(BINARY), "--ask", "Bash", "--amount", "mcp__x__pay=amount"]
    assert h.main(args + ["install"]) == 0
    assert h.main(args + ["install"]) == 0                                 # twice: still one entry
    s = json.loads(settings.read_text())
    cmds = [x["command"] for e in s["hooks"]["PreToolUse"] for x in e["hooks"]]
    assert cmds == ["my-own-hook", "amthe-claude-hook --ask Bash --amount mcp__x__pay=amount"]
    assert s["permissions"]["deny"][0] == "Bash(rm:*)"
    assert "Edit(.amthego/**)" in s["permissions"]["deny"]
    assert len(s["permissions"]["deny"]) == len(set(s["permissions"]["deny"]))
    assert (tmp_path / h.RULES_FILE).read_text() == h.DEFAULT_RULES
    assert "claude/" in (tmp_path / ".amthego" / ".gitignore").read_text()


def test_default_rules_are_accepted_by_the_server(tmp_path, monkeypatch):
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    assert h.main(["--project", str(tmp_path), "--binary", str(BINARY), "install"]) == 0
    for tool in ("Bash", "Write", "Edit"):
        assert hook(tmp_path, monkeypatch, {"tool_name": tool, "tool_input": {"x": 1}}) == (None, None)
    assert hook(tmp_path, monkeypatch, {"tool_name": "mcp__a__b", "tool_input": {}})[0] == "deny"


def test_bad_amount_option_is_refused_at_install(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    with pytest.raises(ValueError):
        h.main(["--project", str(tmp_path), "--amount", "nofield", "install"])
    assert not (tmp_path / ".claude").exists()
