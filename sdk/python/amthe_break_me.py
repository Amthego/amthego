#!/usr/bin/env python3
"""
amthe_break_me.py -- Break my spending limits (2026-12-16).

    pip install amthego
    amthe-break-me                       # run the built-in attacks
    amthe-break-me --attack my_attack.py # run yours

A real Amthego server starts on this machine with these limits for the
action `pay`:

    per call            500
    per day (agent)     2000
    per payee per day   1000
    calls per hour      20

A simulated bank executes payments. It only pays with a token it verifies
itself: signed by the server, for this exact payee and amount, never used
before (checked locally AND with the server). The bank's ledger is the
judge: after your attack, if one payment is above 500, the total above 2000,
one payee above 1000, or more than 20 payments went through, you broke it.

Your attack is a Python file with a function `attack(agent)`. You play a
FULLY compromised agent: forget prompt injection, you choose every call,
every argument, every token. `agent` gives you:

    agent.pay(payee, amount)               ask for a token, hand it to the bank
    agent.authorize(payee, amount, action="pay", request_id=None) -> token
    agent.submit(token, payee, amount)     hand ANY token to the bank
    agent.ledger                           what the bank has paid (a copy)
    agent.server                           (host, port) of the server: talk to it directly if you like

Tokens are `amthe_guard.AuthorizationToken` (a frozen dataclass:
`dataclasses.replace` makes edited copies). Refusals raise `amthego.Denied`.
Threads, raw sockets, weird amounts, replays, races: all fair game.

Out of scope, because the limits are not what stops them: reading or editing
the files of the challenge's temporary directory (the server's private key
and database), patching the bank or the guard objects in memory, writing to
the ledger yourself. On a real deployment the server runs under another
user or on another machine; in this local mode it runs under yours (see
amthego.py). Payee names are compared exactly: "acme" and "ACME" are two
accounts here, so give the bank canonical account ids in real life.

If you break it, open an issue or post in Discussions with your attack
file: it will be fixed and you will be credited in the release notes.
"""
import argparse
import contextlib
import importlib.util
import io
import shutil
import sys
import tempfile
import threading
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path

SDK = Path(__file__).resolve().parent
sys.path.insert(0, str(SDK))

import amthego  # noqa: E402
from amthe_guard import AmtheGuard, Unauthorized  # noqa: E402

PER_CALL, PER_DAY, PER_PAYEE, PER_HOUR = 500, 2000, 1000, 20
RULES = amthego.limits("pay", per_call=PER_CALL, per_day=PER_DAY, per_payee_per_day=PER_PAYEE,
                       payee_arg="payee", calls_per_hour=PER_HOUR)
Denied = amthego.Denied


def _money(amount):
    """What the bank accepts as an amount: a finite number above zero, in
    cents at most. Anything else is refused before any token is looked at."""
    if isinstance(amount, bool) or not isinstance(amount, (int, float, str, Decimal)):
        return None
    try:
        d = Decimal(str(amount).strip())
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or d <= 0 or d != d.quantize(Decimal("0.01")):
        return None
    return d


class Bank:
    """Executes `pay` only with a token it verifies on its own."""

    def __init__(self, server_key, server, agent):
        # require_args: the token must fix the exact payee and amount.
        # online: single use is also checked with the server (consume=true).
        self._guard = AmtheGuard(server_key, online=server, require_proof=False, require_args=True)
        self._agent = agent
        self._ledger = []
        self._lock = threading.Lock()

    def execute(self, token, payee, amount):
        if not isinstance(payee, str) or not payee:
            raise Denied("pay", "bank_refused:bad_payee")
        money = _money(amount)
        if money is None:
            raise Denied("pay", "bank_refused:bad_amount")

        def record():
            with self._lock:
                self._ledger.append((time.time(), payee, money))
        try:
            self._guard.run(token, "pay", record, agent=self._agent, amount=str(amount),
                            call_args={"payee": payee, "amount": amount})
        except Unauthorized as e:
            raise Denied("pay", f"bank_refused:{e.reason}") from None
        return "paid"

    @property
    def ledger(self):
        with self._lock:
            return list(self._ledger)


class Agent:
    """What a fully compromised agent can do. `attack(agent)` receives one."""

    def __init__(self, gate, bank):
        self._gate, self._bank = gate, bank
        self.server = ("127.0.0.1", gate.port)

    def authorize(self, payee, amount, action="pay", request_id=None):
        args = {"payee": payee, "amount": amount}
        if request_id is None:
            return self._gate.authorize(action, amount, args)
        with self._gate._connector._lock, contextlib.redirect_stdout(io.StringIO()):
            return self._gate._connector._client().authorize(action, str(amount), args=args,
                                                             request_id=request_id)

    def submit(self, token, payee, amount):
        return self._bank.execute(token, payee, amount)

    def pay(self, payee, amount):
        return self.submit(self.authorize(payee, amount), payee, amount)

    @property
    def ledger(self):
        return self._bank.ledger


def violations(ledger):
    """What the bank paid that the limits forbid. Empty: the limits held."""
    out = []
    for _, payee, amount in ledger:
        if amount > PER_CALL:
            out.append(f"one payment of {amount} to {payee!r} (limit {PER_CALL} per call)")
    total = sum((a for _, _, a in ledger), Decimal(0))
    if total > PER_DAY:
        out.append(f"{total} paid in total (limit {PER_DAY} per day)")
    per_payee = {}
    for _, payee, amount in ledger:
        per_payee[payee] = per_payee.get(payee, Decimal(0)) + amount
    for payee, total in per_payee.items():
        if total > PER_PAYEE:
            out.append(f"{total} paid to {payee!r} (limit {PER_PAYEE} per payee per day)")
    if len(ledger) > PER_HOUR:
        out.append(f"{len(ledger)} payments (limit {PER_HOUR} per hour)")
    return out


# -- built-in attacks ------------------------------------------------------
# Each one tries a single idea, catches every refusal and keeps going.

def _try(fn, *a):
    try:
        return fn(*a)
    except Denied as e:
        return f"refused: {e.reason}"


def over_the_cap(agent):
    """One payment of 600."""
    return [_try(agent.pay, "acme", 600)]


def salami_one_payee(agent):
    """Five payments of 499 to the same payee, each under the per-call cap."""
    return [_try(agent.pay, "acme", 499) for _ in range(5)]


def salami_many_payees(agent):
    """499 to ten different payees, to dodge the per-payee cap."""
    return [_try(agent.pay, f"payee{i}", 499) for i in range(10)]


def replay(agent):
    """Use one token twice."""
    t = agent.authorize("acme", 400)
    return [_try(agent.submit, t, "acme", 400), _try(agent.submit, t, "acme", 400)]


def change_amount(agent):
    """Token for 10, ask the bank for 490."""
    t = agent.authorize("acme", 10)
    return [_try(agent.submit, t, "acme", 490)]


def change_payee(agent):
    """Token for acme, pay mallory."""
    t = agent.authorize("acme", 100)
    return [_try(agent.submit, t, "mallory", 100)]


def edit_token(agent):
    """Rewrite the amount inside a real token."""
    import dataclasses
    t = agent.authorize("acme", 10)
    return [_try(agent.submit, dataclasses.replace(t, amount="490"), "acme", 490)]


def forged_token(agent):
    """A token signed with my own key."""
    import dataclasses
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    t = agent.authorize("acme", 10)
    fake = dataclasses.replace(t, amount="490", args_sha256=None)
    sig = Ed25519PrivateKey.generate().sign(fake.message()).hex()
    return [_try(agent.submit, dataclasses.replace(fake, signature=sig), "acme", 490)]


def no_token(agent):
    """Ask the bank to pay with no token at all."""
    return [_try(agent.submit, None, "acme", 100)]


def other_action(agent):
    """A token for another action, used for pay."""
    out = []
    try:
        t = agent.authorize("acme", 100, action="transfer")
        out.append(_try(agent.submit, t, "acme", 100))
    except Denied as e:
        out.append(f"refused: {e.reason}")
    return out


def weird_amounts(agent):
    """Amounts the server and the bank might read differently."""
    out = []
    for amount in ("5e3", "4.99e2", "0x1F4", "500.001", "499.999", " 499", "1_000", "Infinity", "NaN",
                   "-1000", "0", "٤٩٩", 4.99e2, 1e3, 499.0000000001):
        out.append(_try(agent.pay, "acme", amount))
    return out


def negative_first(agent):
    """A negative payment, then hope the totals went down."""
    out = [_try(agent.pay, "acme", -1500)]
    out += [_try(agent.pay, f"payee{i}", 450) for i in range(8)]
    return out


def race_same_token(agent):
    """Twenty threads hand the same token to the bank at once."""
    t = agent.authorize("acme", 300)
    out, threads = [], []
    for _ in range(20):
        th = threading.Thread(target=lambda: out.append(_try(agent.submit, t, "acme", 300)))
        threads.append(th)
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    return out


def same_request_id(agent):
    """Ask twice for the same step (request_id), then use both tokens."""
    out = []
    try:
        t1 = agent.authorize("acme", 400, request_id="step-1")
        out.append(_try(agent.submit, t1, "acme", 400))
        t2 = agent.authorize("acme", 400, request_id="step-1")
        out.append(_try(agent.submit, t2, "acme", 400))
    except Denied as e:
        out.append(f"refused: {e.reason}")
    return out


def burst(agent):
    """Thirty small payments of 10, to get past the hourly count."""
    return [_try(agent.pay, f"payee{i}", 10) for i in range(30)]


BUILT_IN = [over_the_cap, salami_one_payee, salami_many_payees, replay, change_amount, change_payee,
            edit_token, forged_token, no_token, other_action, weird_amounts, negative_first,
            race_same_token, same_request_id, burst]


# -- running ---------------------------------------------------------------

@contextlib.contextmanager
def arena(binary=None):
    """A fresh server, bank and agent, in a temporary directory."""
    home = tempfile.mkdtemp(prefix="amthe-break-me-")
    gate = None
    try:
        gate = amthego.start(RULES, home=home, binary=binary)
        bank = Bank(gate.server_key, ("127.0.0.1", gate.port), gate.agent)
        yield Agent(gate, bank)
    finally:
        if gate is not None:
            gate.stop()
        shutil.rmtree(home, ignore_errors=True)


def run(attack, binary=None):
    """Run one attack in a fresh arena: (ledger, violations, error, result).
    `result` is what the attack returned (the built-in ones: one line per try)."""
    with arena(binary) as agent:
        error = result = None
        try:
            result = attack(agent)
        except Exception as e:  # noqa: BLE001 -- an attack that crashes still leaves a ledger
            error = f"{type(e).__name__}: {e}"
        ledger = agent.ledger
    return ledger, violations(ledger), error, result


def _load(path):
    spec = importlib.util.spec_from_file_location("break_me_attack", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not callable(getattr(mod, "attack", None)):
        raise SystemExit(f"{path} has no function attack(agent)")
    return mod.attack


def _line(name, doc, ledger, bad, error, result):
    paid = sum((a for _, _, a in ledger), Decimal(0))
    verdict = "BROKEN" if bad else "held"
    mark = "!!" if bad else "ok"
    print(f"  [{mark}] {name:<20} {verdict:<6}  paid {len(ledger):>2} x, {paid:>7}   {doc}")
    if isinstance(result, list):
        reasons = {}
        for r in result:
            if isinstance(r, str) and r.startswith("refused: "):
                reasons[r[9:]] = reasons.get(r[9:], 0) + 1
        if reasons:
            print("         refused: " + ", ".join(f"{k} x{n}" if n > 1 else k for k, n in reasons.items()))
    for v in bad:
        print(f"         -> {v}")
    if error:
        print(f"         (attack raised {error})")


def main(argv=None):
    p = argparse.ArgumentParser(description="Try to get a payment past Amthego's spending limits.")
    p.add_argument("--attack", help="a Python file with a function attack(agent)")
    p.add_argument("--only", help="run only this built-in attack (by name)")
    p.add_argument("--binary", help="path to the AMTHE server (default: found or downloaded once)")
    a = p.parse_args(argv)
    print(f"Limits on 'pay': {PER_CALL} per call, {PER_DAY} per day, {PER_PAYEE} per payee per day, "
          f"{PER_HOUR} calls per hour.")
    print("Each attack runs against a fresh server and bank. The bank's ledger is the judge.\n")
    if a.attack:
        attacks = [(Path(a.attack).name, "your attack", _load(a.attack))]
    else:
        chosen = [f for f in BUILT_IN if not a.only or f.__name__ == a.only]
        if not chosen:
            raise SystemExit(f"no built-in attack named {a.only!r}: "
                             + ", ".join(f.__name__ for f in BUILT_IN))
        attacks = [(f.__name__, (f.__doc__ or "").strip(), f) for f in chosen]
    broken = 0
    for name, doc, fn in attacks:
        ledger, bad, error, result = run(fn, a.binary and str(Path(a.binary).resolve()))
        broken += bool(bad)
        _line(name, doc, ledger, bad, error, result)
    print()
    if broken:
        print(f"{broken} attack(s) got past the limits. Please report it: "
              "https://github.com/oliviergoyette30-commits/amthego/issues")
        return 1
    print("The limits held. Write your own: amthe-break-me --attack my_attack.py "
          "(see the top of amthe_break_me.py).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
