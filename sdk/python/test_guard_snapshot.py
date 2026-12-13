# SPDX-License-Identifier: Apache-2.0
"""Objet reference fige (2026-12-13) : empreintes `$resolved`, sans serveur.
Le chemin complet (jeton, preuve, service HTTP) est dans test_signed_call_live.py."""
import pytest

import amthe_guard as g

BOOK = {"F-12": {"iban": "FR76", "amount": "80.00"}}


def test_the_hash_depends_on_type_and_content_not_key_order():
    assert g.snapshot_sha256({"a": 1, "b": 2}) == g.snapshot_sha256({"b": 2, "a": 1})
    assert len({g.snapshot_sha256(v) for v in (b"80", "80", 80, [80])}) == 4
    assert g.snapshot_sha256({"iban": "FR76"}) != g.snapshot_sha256({"iban": "GB33"})


def test_with_then_verify_round_trips_and_strips_the_key():
    args = g.with_snapshots({"invoice_id": "F-12"}, {"invoice_id": BOOK.__getitem__})
    assert set(args) == {"invoice_id", "$resolved"}
    assert g.verify_snapshots(args, {"invoice_id": BOOK.__getitem__}) == {"invoice_id": "F-12"}


@pytest.mark.parametrize("mutate,reason", [
    (lambda a: a.pop("$resolved"), "snapshot_missing:invoice_id"),
    (lambda a: a["$resolved"].pop("invoice_id"), "snapshot_missing:invoice_id"),
    (lambda a: a["$resolved"].update(other="x"), "snapshot_unexpected:other"),
    (lambda a: a.update({"$resolved": ["x"]}), "snapshot_malformed"),
    (lambda a: a["$resolved"].update(invoice_id="0" * 64), "snapshot_changed:invoice_id"),
    (lambda a: a.update(invoice_id="F-99"), "snapshot_unavailable:invoice_id"),
    (lambda a: a.pop("invoice_id"), "snapshot_arg_missing:invoice_id"),
])
def test_every_mismatch_is_refused(mutate, reason):
    args = g.with_snapshots({"invoice_id": "F-12"}, {"invoice_id": BOOK.__getitem__})
    args = {k: (dict(v) if isinstance(v, dict) else v) for k, v in args.items()}
    mutate(args)
    with pytest.raises(g.Unauthorized) as e:
        g.verify_snapshots(args, {"invoice_id": BOOK.__getitem__})
    assert e.value.reason == reason


def test_the_reserved_key_cannot_be_set_by_hand():
    with pytest.raises(ValueError):
        g.with_snapshots({"invoice_id": "F-12", "$resolved": {}}, {"invoice_id": BOOK.__getitem__})


def test_run_without_call_args_cannot_check_anything():
    guard = g.AmtheGuard("00" * 32)
    with pytest.raises(ValueError):
        guard.run(None, "pay", lambda: None, resolvers={"invoice_id": BOOK.__getitem__})
