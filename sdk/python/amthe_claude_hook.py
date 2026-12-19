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

Pinned at install (2026-12-18, "Break Amthego" audit, V1): the hook command
written to `.claude/settings.json` carries the rules' sha256 and the server's
public key. Claude Code reads its hooks when a session starts, so a command
run during the session (a `Bash` call that rewrites the rules file, deletes
the counts or runs `reset`) cannot change them: the hook then refuses every
call until a person runs `amthe-claude-hook install` again and restarts
Claude Code. Before, one allowed Bash call could rewrite the rules and run
`reset`, and every tool was allowed.

Changing the rules: edit `.amthego/claude-rules.amthe`, run
`amthe-claude-hook install` (the counts start again from 0), and restart
Claude Code (or review the change in /hooks).

Limits of this mode: the server runs under your account, for the length of
one call. It stops a model that was manipulated (prompt injection, a bad
plan) from going past the rules during a session. It does not stop code
that runs under your account between sessions: a command that rewrites
`.claude/settings.json` takes effect at the NEXT session, and a copy of
`.amthego/claude/` put back later brings back older counts. Keep
`.claude/settings.json` in git to see such a change, and keep `Bash` behind
Claude Code's own confirmation (or `--ask Bash`).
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
# After editing this file: amthe-claude-hook install, then restart Claude Code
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


REINSTALL = "a person must run `amthe-claude-hook install` again, then restart Claude Code"


def read_rules(path):
    """The rules without comments or blank lines, as the server gets them."""
    return "\n".join(ln for ln in path.read_text(encoding="utf-8").splitlines()
                     if ln.strip() and not ln.lstrip().startswith("#"))


def rules_sha256(rules):
    import hashlib
    return hashlib.sha256(rules.encode("utf-8")).hexdigest()


def decide(event, *, root, rules_file, ask=(), amounts=None, binary=None, pinned_rules=None, pinned_key=None):
    """(decision, reason) for one PreToolUse event: decision is "deny",
    "ask", or None (allowed, Claude Code's own permissions apply).
    `pinned_rules` / `pinned_key`: the rules' sha256 and the server's public
    key written in the hook command at install; anything else refuses."""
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
    if not pinned_rules or not pinned_key:
        return "deny", f"Amthego: this hook command has no pinned rules (installed before 0.2.12); {REINSTALL}"
    rules = read_rules(rules_path)
    if rules_sha256(rules) != pinned_rules:
        return "deny", f"Amthego: the rules file is not the one pinned at install; {REINSTALL}"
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
            return "deny", f"Amthego: the counts were made under other rules; {REINSTALL}"
        try:
            if gate.server_key != pinned_key:
                # Counts deleted or replaced: a new server key was made.
                return "deny", f"Amthego: the counts in {home} are not the ones pinned at install; {REINSTALL}"
            token = gate.authorize(tool, amount, args)
            gate._connector._execute(token, tool, amount, args)
        except amthego.Denied as e:
            shown = getattr(e, "rule_text", None) or getattr(e, "rule", None)
            rule = f" (rule {shown})" if shown else ""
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
                                  ask=set(a.ask or ()), amounts=_amount_map(a.amount), binary=a.binary,
                                  pinned_rules=a.rules_sha256, pinned_key=a.server_key)
    except Exception as e:  # noqa: BLE001 -- closed on any error
        decision, reason = "deny", f"Amthego could not decide ({type(e).__name__}: {e})"
    if decision is not None:
        _answer(decision, reason)
    return 0


def _hook_command(a, rules_hash, server_key):
    cmd = ["amthe-claude-hook", "--rules-sha256", rules_hash, "--server-key", server_key]
    for t in a.ask or ():
        cmd += ["--ask", t]
    for p in a.amount or ():
        cmd += ["--amount", p]
    return " ".join(cmd)


def _pin(root, a, reset):
    """Start the server once on the rules: (rules sha256, server public key).
    `reset`, or rules that differ from the counts kept: the counts restart."""
    import amthego
    rules = read_rules(root / RULES_FILE)
    home = root / HOME
    with _locked(home.parent / "claude.lock"), contextlib.redirect_stdout(io.StringIO()):
        try:
            gate = amthego.start(rules, agent=AGENT, home=str(home), binary=a.binary, reset=reset)
        except amthego.RulesChanged:
            gate = amthego.start(rules, agent=AGENT, home=str(home), binary=a.binary, reset=True)
        try:
            return rules_sha256(rules), gate.server_key
        finally:
            gate.stop()


def install(a, reset=False):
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
    try:
        rules_hash, server_key = _pin(root, a, reset)
    except Exception as e:  # noqa: BLE001
        print(f"error: the Amthego server could not start ({type(e).__name__}: {e}); "
              f"{settings_path} was not changed", file=sys.stderr)
        return 1
    hooks = settings.setdefault("hooks", {}).setdefault("PreToolUse", [])
    command = _hook_command(a, rules_hash, server_key)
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
    print("Rules and counts pinned. Restart Claude Code (or review the change in /hooks) so it loads them.")
    return 0


def reset(a):
    """Counts back to 0: a new install of the same rules (new pins)."""
    if not hasattr(a, "matcher"):
        a.matcher = DEFAULT_MATCHER
    return install(a, reset=True)


def _installed_pins(root):
    """The pins written in `.claude/settings.json`, for `check`."""
    try:
        settings = json.loads((root / ".claude" / "settings.json").read_text(encoding="utf-8"))
        for h in settings["hooks"]["PreToolUse"]:
            for x in h.get("hooks", []):
                words = str(x.get("command", "")).split()
                if words[:1] == ["amthe-claude-hook"] and "--rules-sha256" in words and "--server-key" in words:
                    return words[words.index("--rules-sha256") + 1], words[words.index("--server-key") + 1]
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        pass
    return None, None


def check(a):
    """Try one tool call by hand: amthe-claude-hook check Bash '{"command": "ls"}'."""
    event = {"tool_name": a.tool, "tool_input": json.loads(a.input)}
    root = Path(a.project or ".").resolve()
    pins = a.rules_sha256, a.server_key
    if not all(pins):
        pins = _installed_pins(root)
    decision, reason = decide(event, root=root, rules_file=RULES_FILE, ask=set(a.ask or ()),
                              amounts=_amount_map(a.amount), binary=a.binary,
                              pinned_rules=pins[0], pinned_key=pins[1])
    print(f"{decision or 'allow'}: {reason}")
    return 0 if decision is None else 1


def main(argv=None):
    p = argparse.ArgumentParser(prog="amthe-claude-hook", description=__doc__.split("\n\n")[1].strip())
    p.add_argument("--project", help="project folder (default: the one Claude Code gives)")
    p.add_argument("--ask", action="append", metavar="TOOL", help="tool that also needs your own confirmation")
    p.add_argument("--amount", action="append", metavar="TOOL=FIELD", help="input field holding the amount")
    p.add_argument("--binary", help="path to amthe_parser (default: found or downloaded)")
    p.add_argument("--rules-sha256", help=argparse.SUPPRESS)   # written by install
    p.add_argument("--server-key", help=argparse.SUPPRESS)     # written by install
    sub = p.add_subparsers(dest="cmd")
    i = sub.add_parser("install", help="write the rules file and add the hook to .claude/settings.json")
    i.add_argument("--matcher", default=DEFAULT_MATCHER, help=f"tools the hook sees (default {DEFAULT_MATCHER!r})")
    r = sub.add_parser("reset", help="counts back to 0 (a new install of the same rules)")
    r.add_argument("--matcher", default=DEFAULT_MATCHER, help=f"tools the hook sees (default {DEFAULT_MATCHER!r})")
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
