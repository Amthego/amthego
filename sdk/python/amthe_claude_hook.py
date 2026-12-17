#!/usr/bin/env python3
"""
amthe_claude_hook.py (`amthe-claude-hook`) -- Amthego as a Claude Code hook (2026-12-17).

Claude Code runs a PreToolUse hook before each tool call. This one asks a
local Amthego server first: the tool call is an action (its name is the
tool's name, `Bash`, `mcp__stripe__create_refund`...), its input is bound to
the token, and the rules are counted by the server, not by the model.

    pip install amthego
    amthe-claude-hook install             # in the project folder

`install` writes `.amthego/claude-rules.amthe` (if missing) and adds the hook
to `.claude/settings.json`. Rules, one per line, as for `amthego.start()`:

    MAY Bash count_at_most=200 count_window_secs=3600
    MAY mcp__stripe__create_refund <=100 total<=500 window=86400

With `--amount mcp__stripe__create_refund=amount`, the `amount` field of the
tool input is the amount the caps count.

What the hook answers Claude Code:
  - refused by the rules: `deny`, with the reason (Claude sees it);
  - allowed, and the tool is listed with `--ask`: `ask` (you confirm);
  - allowed: nothing, so Claude Code's own permissions still apply. The hook
    never widens what Claude Code allows.
Any error (server missing, rules changed, bad input) refuses.

Only the tools the hook's matcher names go through it (`--matcher`, default
`Bash|Write|Edit|mcp__.*`). A tool it matches with no rule is refused: the
server denies by default.

Changing the rules: the counts are kept in `.amthego/claude/`. After you edit
the rules file, run `amthe-claude-hook reset` (the counts start again from 0).

Limits of this mode: the server runs under your account, for the length of
one call. It stops a model that was manipulated (prompt injection, a bad
plan) from going past the rules; it does not stop code that can edit
`.amthego/` or `.claude/settings.json`. Add both to Claude Code's deny rules
for Edit and Write if the model must not touch them.
"""
import argparse
import contextlib
import io
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

RULES_FILE = Path(".amthego") / "claude-rules.amthe"
HOME = Path(".amthego") / "claude"
AGENT = "claude_code"
DEFAULT_MATCHER = "Bash|Write|Edit|mcp__.*"
DEFAULT_RULES = """\
# Amthego rules for Claude Code: one per line, `MAY <tool> <conditions>`.
# A tool the hook sees with no rule here is refused.
# After editing this file: amthe-claude-hook reset
MAY Bash count_at_most=300 count_window_secs=3600
MAY Write count_at_most=200 count_window_secs=3600
MAY Edit count_at_most=500 count_window_secs=3600
# An MCP payment tool, with caps on the `amount` field:
#   MAY mcp__stripe__create_refund <=100 total<=500 window=86400
#   and install with --amount mcp__stripe__create_refund=amount
"""


def _answer(decision, reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": reason,
    }}))


@contextlib.contextmanager
def _locked(path):
    """One hook at a time per project: Claude Code may run tools in parallel,
    and two servers must not share one database."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as f:
        if os.name == "nt":
            import msvcrt
            import time
            while True:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)


def _amount_map(pairs):
    out = {}
    for p in pairs or []:
        tool, sep, field = p.partition("=")
        if not sep or not tool or not field:
            raise ValueError(f"--amount takes tool=field, got {p!r}")
        out[tool] = field
    return out


def decide(event, *, root, rules_file, ask=(), amounts=None, binary=None):
    """(decision, reason) for one PreToolUse event: decision is "deny",
    "ask", or None (allowed, Claude Code's own permissions apply)."""
    import amthego
    tool = event.get("tool_name")
    args = event.get("tool_input")
    if not isinstance(tool, str) or not tool or any(c.isspace() for c in tool):
        return "deny", f"Amthego: unreadable tool name {tool!r}"
    if not isinstance(args, dict):
        return "deny", "Amthego: unreadable tool input"
    rules_path = root / rules_file
    if not rules_path.is_file():
        return "deny", f"Amthego: no rules file at {rules_path} (run amthe-claude-hook install)"
    rules = "\n".join(ln for ln in rules_path.read_text(encoding="utf-8").splitlines()
                      if ln.strip() and not ln.lstrip().startswith("#"))
    amount = None
    field = (amounts or {}).get(tool)
    if field is not None:
        v = args.get(field)
        if v is None or isinstance(v, bool) or not isinstance(v, (int, float, str)):
            return "deny", f"Amthego: {tool} needs a number in {field!r}"
        amount = str(v)
    home = root / HOME
    with _locked(home.parent / "claude.lock"):
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                gate = amthego.start(rules, agent=AGENT, home=str(home), binary=binary)
        except amthego.RulesChanged:
            return "deny", "Amthego: the rules file changed; run `amthe-claude-hook reset` (counts start again)"
        try:
            token = gate.authorize(tool, amount, args)
            gate._connector._execute(token, tool, amount, args)
        except amthego.Denied as e:
            rule = f" (rule {e.rule})" if getattr(e, "rule", None) else ""
            return "deny", f"Amthego refused {tool}: {e.reason}{rule}"
        finally:
            gate.stop()
    if tool in ask:
        return "ask", f"Amthego allowed {tool}; you asked to confirm it yourself"
    return None, "allowed"


def run_hook(a):
    try:
        event = json.loads(sys.stdin.read() or "{}")
        # The project root, not the folder the model has `cd`-ed into.
        root = Path(a.project or os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or ".")
        decision, reason = decide(event, root=root.resolve(), rules_file=RULES_FILE,
                                  ask=set(a.ask or ()), amounts=_amount_map(a.amount), binary=a.binary)
    except Exception as e:  # noqa: BLE001 -- closed on any error
        decision, reason = "deny", f"Amthego could not decide ({type(e).__name__}: {e})"
    if decision is not None:
        _answer(decision, reason)
    return 0


def _hook_command(a):
    cmd = ["amthe-claude-hook"]
    for t in a.ask or ():
        cmd += ["--ask", t]
    for p in a.amount or ():
        cmd += ["--amount", p]
    return " ".join(cmd)


def install(a):
    root = Path(a.project or ".").resolve()
    _amount_map(a.amount)  # check the syntax before writing anything
    rules = root / RULES_FILE
    if not rules.exists():
        rules.parent.mkdir(parents=True, exist_ok=True)
        rules.write_text(DEFAULT_RULES, encoding="utf-8")
        print(f"rules written: {rules}")
    else:
        print(f"rules kept: {rules}")
    ignore = rules.parent / ".gitignore"
    if not ignore.exists():
        # The rules file can be shared; the server's private key and counts not.
        ignore.write_text("# created by amthego\nclaude/\nclaude.lock\n")
    settings_path = root / ".claude" / "settings.json"
    settings = {}
    if settings_path.is_file():
        settings = json.loads(settings_path.read_text(encoding="utf-8") or "{}")
    hooks = settings.setdefault("hooks", {}).setdefault("PreToolUse", [])
    command = _hook_command(a)
    # Replace an earlier Amthego entry rather than add a second one.
    hooks[:] = [h for h in hooks
                if not any(str(x.get("command", "")).startswith("amthe-claude-hook") for x in h.get("hooks", []))]
    hooks.append({"matcher": a.matcher, "hooks": [{"type": "command", "command": command, "timeout": 30}]})
    deny = settings.setdefault("permissions", {}).setdefault("deny", [])
    for rule in ("Edit(.amthego/**)", "Write(.amthego/**)", "Edit(.claude/settings.json)", "Write(.claude/settings.json)"):
        if rule not in deny:
            deny.append(rule)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    print(f"hook added: {settings_path} (matcher {a.matcher!r}, command {command!r})")
    try:
        import amthe_bin
        amthe_bin.server_binary(a.binary)
    except Exception as e:  # noqa: BLE001
        print(f"warning: the Amthego server is not available yet ({e}); the hook will refuse until it is")
    print("Restart Claude Code (or run /hooks) so it loads the hook.")
    return 0


def reset(a):
    import shutil
    root = Path(a.project or ".").resolve()
    home = root / HOME
    with _locked(home.parent / "claude.lock"):
        shutil.rmtree(home, ignore_errors=True)
    print(f"counts cleared: {home} (the next tool call loads the rules again)")
    return 0


def check(a):
    """Try one tool call by hand: amthe-claude-hook check Bash '{"command": "ls"}'."""
    event = {"tool_name": a.tool, "tool_input": json.loads(a.input)}
    root = Path(a.project or ".").resolve()
    decision, reason = decide(event, root=root, rules_file=RULES_FILE, ask=set(a.ask or ()),
                              amounts=_amount_map(a.amount), binary=a.binary)
    print(f"{decision or 'allow'}: {reason}")
    return 0 if decision is None else 1


def main(argv=None):
    p = argparse.ArgumentParser(prog="amthe-claude-hook", description=__doc__.split("\n\n")[1].strip())
    p.add_argument("--project", help="project folder (default: the one Claude Code gives)")
    p.add_argument("--ask", action="append", metavar="TOOL", help="tool that also needs your own confirmation")
    p.add_argument("--amount", action="append", metavar="TOOL=FIELD", help="input field holding the amount")
    p.add_argument("--binary", help="path to amthe_parser (default: found or downloaded)")
    sub = p.add_subparsers(dest="cmd")
    i = sub.add_parser("install", help="write the rules file and add the hook to .claude/settings.json")
    i.add_argument("--matcher", default=DEFAULT_MATCHER, help=f"tools the hook sees (default {DEFAULT_MATCHER!r})")
    sub.add_parser("reset", help="clear the counts after editing the rules")
    c = sub.add_parser("check", help="try one tool call by hand")
    c.add_argument("tool")
    c.add_argument("input", nargs="?", default="{}")
    a = p.parse_args(argv)
    if a.cmd == "install":
        return install(a)
    if a.cmd == "reset":
        return reset(a)
    if a.cmd == "check":
        return check(a)
    return run_hook(a)


if __name__ == "__main__":
    sys.exit(main())
