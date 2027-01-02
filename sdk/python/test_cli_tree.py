#!/usr/bin/env python3
"""test_cli_tree.py -- `amthe tree encode|decode|validate|guide` (2026-11-29),
sans serveur : l'arbre indente utilisable depuis n'importe quel langage."""
import json
import sys
from pathlib import Path

import pytest

SDK = Path(__file__).resolve().parent
sys.path.insert(0, str(SDK))
import amthe_cli  # noqa: E402

DOC = {"orders": [{"id": "o1", "note": "a b", "lines": [{"item": "gpu", "qty": 2}, {"item": "ssd", "qty": 1}]}]}


def run(capsys, *argv):
    code = amthe_cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_encode_then_decode_is_lossless(tmp_path, capsys):
    (tmp_path / "d.json").write_text(json.dumps(DOC))
    code, tree, _ = run(capsys, "tree", "encode", str(tmp_path / "d.json"))
    assert code == 0 and tree.startswith("@orders[1]: id note")
    (tmp_path / "t.txt").write_text(tree)
    code, out, _ = run(capsys, "tree", "decode", str(tmp_path / "t.txt"), "--compact")
    assert code == 0 and json.loads(out) == DOC


def test_a_forgotten_header_is_supplied_or_explained(tmp_path, capsys):
    (tmp_path / "d.json").write_text(json.dumps(DOC))
    (tmp_path / "t.txt").write_text('@orders: id note\no1 "a b"\n  gpu 2\n  ssd 1\n')
    code, out, err = run(capsys, "tree", "decode", str(tmp_path / "t.txt"), "--headers-from", str(tmp_path / "d.json"))
    assert code == 0 and json.loads(out) == DOC and "en-tete absent" in err
    code, _, err = run(capsys, "tree", "decode", str(tmp_path / "t.txt"))
    assert code == 1 and "header line is missing" in err and "Demo" in err


def test_validate_with_a_json_schema(tmp_path, capsys):
    pytest.importorskip("jsonschema")
    (tmp_path / "t.txt").write_text("@orders: id\n@lines^orders: item qty\no1\n  gpu 2\n")
    schema = {"type": "object", "properties": {"orders": {"type": "array", "items": {"type": "object", "properties": {
        "lines": {"type": "array", "items": {"type": "object", "properties": {"qty": {"type": "integer", "maximum": 1}}}}}}}}}
    (tmp_path / "s.json").write_text(json.dumps(schema))
    code, _, err = run(capsys, "tree", "validate", str(tmp_path / "t.txt"), "--schema", str(tmp_path / "s.json"))
    assert code == 1 and "/orders/0/lines/0/qty" in err
    schema["properties"]["orders"]["items"]["properties"]["lines"]["items"]["properties"]["qty"]["maximum"] = 5
    (tmp_path / "s.json").write_text(json.dumps(schema))
    code, out, _ = run(capsys, "tree", "validate", str(tmp_path / "t.txt"), "--schema", str(tmp_path / "s.json"))
    assert code == 0 and "valide" in out


def test_guide(tmp_path, capsys):
    code, out, _ = run(capsys, "tree", "guide")
    assert code == 0 and "Demo" in out
    (tmp_path / "d.json").write_text(json.dumps(DOC))
    code, out, _ = run(capsys, "tree", "guide", "--sample", str(tmp_path / "d.json"))
    assert code == 0 and "@lines^orders: item qty" in out


def test_the_v2_tree_goes_both_ways(tmp_path, capsys):
    """`--v2` ecrit l'arbre v2, `decode` le reconnait seul, `guide --v2` explique ce qu'il emploie (2027-01-02)."""
    doc = {"orders": [{"id": f"o{i}", "url": f"https://x.io/o{i}", "country": "CA", "qty": i, "size": 10 + i, "mass": 20 + i} for i in range(4)]}
    (tmp_path / "d.json").write_text(json.dumps(doc))
    code, tree, _ = run(capsys, "tree", "encode", "--v2", str(tmp_path / "d.json"))
    assert code == 0 and tree.startswith("@orders[4] url=https://x.io/{id} country=CA id qty size mass\no0 0 10 20\n")
    (tmp_path / "t.amthe").write_text(tree)
    code, out, _ = run(capsys, "tree", "decode", str(tmp_path / "t.amthe"), "--compact")
    assert code == 0 and json.loads(out) == doc
    code, out, _ = run(capsys, "tree", "guide", "--v2", "--sample", str(tmp_path / "t.amthe"))
    assert code == 0 and "`{id}`" in out and "parent" not in out
    code, out, _ = run(capsys, "tree", "encode", "--v2", "--level", "names", str(tmp_path / "d.json"))
    assert code == 0 and out.startswith("@orders[4] url=https://x.io/{id} id country qty\no0 CA 0 size=10 mass=20\n")


def test_a_tree_and_its_json_have_the_same_hash(tmp_path, capsys):
    """`amthe tree hash` : l'empreinte des donnees, pas du texte (2027-01-02)."""
    doc = {"orders": [{"id": f"o{i}", "url": f"https://x.io/o{i}", "country": "CA", "total": i + .5} for i in range(5)]}
    (tmp_path / "d.json").write_text(json.dumps(doc, indent=2))
    found = {run(capsys, "tree", "hash", str(tmp_path / "d.json"))[1]}
    for how in ((), ("--v2",), ("--v2", "--level", "names"), ("--v2", "--level", "max")):
        (tmp_path / "t.amthe").write_text(run(capsys, "tree", "encode", *how, str(tmp_path / "d.json"))[1])
        found.add(run(capsys, "tree", "hash", str(tmp_path / "t.amthe"))[1])
    assert len(found) == 1 and len(found.pop().strip()) == 64
    for text, why in (('{"a": 9007199254740993}', "hors de la plage"), ('{"a": 1, "a": 2}', "repetee"), ("@a[2] x\n1", "rows announced")):
        (tmp_path / "bad").write_text(text)
        code, out, err = run(capsys, "tree", "hash", str(tmp_path / "bad"))
        assert code and not out and why in err


@pytest.mark.parametrize("version", [(), ("--v2",)])
def test_a_cut_tree_is_refused_when_the_end_line_is_demanded(tmp_path, capsys, version):
    """`--end` exige la derniere ligne @end. Sans elle, un arbre v2 coupe entre deux tables se lit, et il manque une table."""
    doc = {"orders": DOC["orders"], "users": [{"id": "u1", "age": 3}, {"id": "u2", "age": 4}]}
    (tmp_path / "d.json").write_text(json.dumps(doc))
    tree = run(capsys, "tree", "encode", str(tmp_path / "d.json"), *version)[1].strip("\n")
    tree = tree if tree.endswith("\n@end") else tree + "\n@end"
    file = tmp_path / "t.txt"
    for text in (tree, tree + " users=2 orders=1", tree + "\n\n"):
        file.write_text(text)
        code, out, _ = run(capsys, "tree", "decode", str(file), "--end")
        assert code == 0 and json.loads(out) == doc
    file.write_text(tree[:tree.index("\n@users")] if version else tree[:-5])
    assert json.loads(run(capsys, "tree", "decode", str(file))[1]) == ({"orders": doc["orders"]} if version else doc)
    code, out, err = run(capsys, "tree", "decode", str(file), "--end")
    assert code == 1 and out == "" and "@end" in err
