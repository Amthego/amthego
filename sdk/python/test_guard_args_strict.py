"""Corps JSON sans ambiguite (2026-12-10) : cle repetee, NaN, grand entier."""
import pytest

import amthe_guard as g


@pytest.mark.parametrize("body", [b'{"amount":80,"amount":8000}', b'{"a":{"x":1,"\\u0078":2}}',
                                  b'{"x":NaN}', b'{"x":Infinity}'])
def test_ambiguous_bodies_are_refused(body):
    with pytest.raises(ValueError):
        g.strict_json_loads(body)


def test_a_rounded_integer_never_gets_a_hash():
    with pytest.raises(g.ArgsError):
        g.canonical_args(g.strict_json_loads(b'{"order_id":9007199254740993}'))


def test_execute_refuses_a_repeated_key_before_anything_runs():
    guard = g.AmtheGuard("00" * 32)
    tok = g.AuthorizationToken(agent="bot", action="pay", request_id="r", issued_at=0, expires_at=1,
                               audit_hash="h", signature="00")
    ran = []
    with pytest.raises(g.Unauthorized) as e:
        guard.execute({"X-AMTHE-Authorization": g.encode_token(tok)}, b'{"amount":80,"amount":8000}', "pay",
                      lambda **a: ran.append(a))
    assert e.value.reason == "bad_body" and not ran


def test_the_shared_vectors_give_the_same_bytes_and_hash():
    import json
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "typescript" / "test" / "args_vectors.json"
    for v in json.loads(path.read_text(encoding="utf-8")):
        assert g.canonical_args(v["args"]).decode() == v["canonical"]
        assert g.args_sha256(v["args"]) == v["sha256"]


@pytest.mark.parametrize("body", [b'{"x":8e18}', b'{"x":1e21}', b'{"x":-1.7976931348623157e308}'])
def test_a_number_beyond_2_53_is_refused_however_written(body):
    with pytest.raises(g.ArgsError):
        g.canonical_args(g.strict_json_loads(body))


def test_2_53_itself_is_kept_as_an_integer():
    assert g.canonical_args({"x": 9007199254740992.0}) == b'{"x":9007199254740992}'


def test_a_line_break_cannot_move_a_signed_field():
    # The args hash of order 42 moved into audit_hash keeps the signed text;
    # a guard that allows unbound args must still refuse it (fuzzing, 2026-12-19).
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    h = g.args_sha256({"order_id": 42})
    import dataclasses
    tok = g.AuthorizationToken(agent="bot", action="refund_order", request_id="r1", issued_at=1000, expires_at=1060,
                               audit_hash="sha256:ab", signature="", amount="80", args_sha256=h)
    tok = dataclasses.replace(tok, signature=key.sign(tok.message()).hex())
    moved = dataclasses.replace(tok, audit_hash=f"sha256:ab\namount=80\nargs_sha256={h}", amount=None,
                                args_sha256=None)
    assert moved.message() == tok.message()
    guard = g.AmtheGuard(pub, clock=lambda: 1010, require_proof=False, require_args=False)
    with pytest.raises(g.Unauthorized) as e:
        guard.check(moved, "refund_order", agent="bot", call_args={"order_id": 43})
    assert e.value.reason == "bad_signature"
