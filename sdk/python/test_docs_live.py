#!/usr/bin/env python3
"""
test_docs_live.py -- les exemples de la documentation, executes contre le VRAI
serveur (2026-12-19).

Dans un fichier Markdown, un bloc de code precede de

    <!-- doctest: NOM [requires=module,module] -->

appartient au groupe NOM : les blocs d'un groupe sont mis bout a bout, dans
l'ordre, et executes une fois (```python avec python3, ```ts avec Node, types
retires). Un bloc ```text precede de

    <!-- doctest-output: NOM -->

donne la sortie attendue : chacune de ses lignes doit apparaitre dans la
sortie reelle, dans cet ordre (une ligne `...` en saute autant qu'il faut).

Chaque groupe tourne dans un dossier vide, avec un HOME a lui, le serveur de
target/debug et sans telechargement. Un module absent de `requires` fait
sauter le groupe (le nom du module est dans la raison du saut).

Si la doc et le logiciel ne disent plus la meme chose, ce test echoue.
Avec AMTHE_DOCTEST_STRICT=1 (la CI), rien ne saute : un module ou Node absent
fait echouer.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

SDK = Path(__file__).resolve().parent
ROOT = SDK.parent.parent
BINARY = ROOT / "target" / "debug" / "amthe_parser"
TS_DIST = ROOT / "sdk" / "typescript" / "dist" / "src" / "index.js"
DOCS = [ROOT / "README.md", ROOT / "docs" / "TUTORIAL.md", ROOT / "docs" / "INTEGRATIONS.md",
        ROOT / "docs" / "TROUBLESHOOTING.md"]

MARK = re.compile(r"^<!--\s*doctest(-output)?:\s*([\w.-]+)((?:\s+\w+=[\w.,-]+)*)\s*-->\s*$")
FENCE = re.compile(r"^```(\w*)\s*$")


def groups():
    """{(fichier, nom): {"lang", "code": [...], "output": [...], "requires": [...]}}"""
    found = {}
    for doc in DOCS:
        if not doc.exists():
            continue
        lines = doc.read_text().splitlines()
        i = 0
        while i < len(lines):
            m = MARK.match(lines[i])
            if not m:
                i += 1
                continue
            is_output, name, opts = bool(m.group(1)), m.group(2), m.group(3)
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            f = FENCE.match(lines[j]) if j < len(lines) else None
            assert f, f"{doc.name}:{i + 1}: a doctest marker must be followed by a code block"
            k = j + 1
            while not lines[k].startswith("```"):
                k += 1
            body = lines[j + 1:k]
            g = found.setdefault((doc.name, name), {"lang": None, "code": [], "output": [], "requires": [],
                                                    "line": i + 1})
            if is_output:
                g["output"] += body
            else:
                lang = {"python": "python", "py": "python", "ts": "ts", "typescript": "ts"}.get(f.group(1))
                assert lang, f"{doc.name}:{j + 1}: doctest blocks are python or ts, not {f.group(1)!r}"
                assert g["lang"] in (None, lang), f"{doc.name}: group {name} mixes languages"
                g["lang"] = lang
                g["code"].append("\n".join(body))
                for opt in opts.split():
                    key, _, val = opt.partition("=")
                    if key == "requires":
                        g["requires"] += val.split(",")
            i = k + 1
    return found


GROUPS = groups()


def test_the_docs_have_tested_examples():
    names = {n for _, n in GROUPS}
    assert {"tutorial", "tutorial-ts", "framework"} <= names, names
    for (doc, name), g in GROUPS.items():
        assert g["code"], f"{doc}: output without code for {name}"


def expect_in_order(expected, actual):
    """Chaque ligne attendue apparait, dans l'ordre ; `...` saute des lignes."""
    out = [ln.rstrip() for ln in actual.splitlines()]
    pos = 0
    for want in [ln.rstrip() for ln in expected]:
        if want in ("", "..."):
            continue
        while pos < len(out) and out[pos] != want:
            pos += 1
        if pos == len(out):
            return want
        pos += 1
    return None


STRICT = os.environ.get("AMTHE_DOCTEST_STRICT") == "1"


def skip(why):
    if STRICT:
        pytest.fail(f"AMTHE_DOCTEST_STRICT=1: {why}")
    pytest.skip(why)


@pytest.mark.parametrize("key", sorted(GROUPS), ids=lambda k: f"{k[0]}:{k[1]}")
def test_doc_example_runs_and_prints_what_the_doc_says(key):
    g = GROUPS[key]
    if not BINARY.exists():
        skip("cargo build --bin amthe_parser requis")
    for mod in g["requires"]:
        if importlib.util.find_spec(mod) is None:
            skip(f"module {mod} absent")
    work = Path(tempfile.mkdtemp(prefix="amthe_doc_"))
    (work / "home").mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("AMTHE")}
    env.update({"HOME": str(work / "home"), "AMTHE_BINARY": str(BINARY), "AMTHE_NO_DOWNLOAD": "1",
                "PYTHONPATH": str(SDK) + os.pathsep + env.get("PYTHONPATH", ""),
                "CREWAI_TRACING_ENABLED": "false", "CREWAI_DISABLE_TELEMETRY": "true", "OTEL_SDK_DISABLED": "true"})
    code = "\n\n".join(g["code"])
    if g["lang"] == "python":
        script = work / "example.py"
        script.write_text(code)
        cmd = [sys.executable, str(script)]
    else:
        node = shutil.which("node")
        if node is None or not TS_DIST.exists():
            skip("node et sdk/typescript/dist requis (npm run build)")
        script = work / "example.mts"
        script.write_text(code.replace('from "amthego"', f'from "{TS_DIST.as_uri()}"'))
        cmd = [node, "--experimental-strip-types", "--no-warnings", str(script)]
    try:
        r = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=240)
        assert r.returncode == 0, f"{key[0]}:{g['line']} exit {r.returncode}\n{r.stdout}\n{r.stderr}"
        missing = expect_in_order(g["output"], r.stdout)
        assert missing is None, f"{key[0]}:{g['line']}: line not printed: {missing!r}\n--- stdout ---\n{r.stdout}"
    finally:
        shutil.rmtree(work, ignore_errors=True)
