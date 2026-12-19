#!/usr/bin/env python3
"""
test_docs_links.py -- chaque lien relatif de la documentation mene quelque
part (2026-12-19) : le fichier existe, et l'ancre `#...` est un titre de ce
fichier, calculee comme GitHub la calcule.

Fichiers verifies : le README, AGENTS.md et toutes les pages de docs/
(l'historique compris). Les liens http(s) ne sont pas suivis : ce test tourne
sans reseau.
"""
import re
import unicodedata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PAGES = [ROOT / "README.md", ROOT / "AGENTS.md", *sorted((ROOT / "docs").glob("*.md")),
         *sorted((ROOT / "docs" / "releases").glob("*.md"))]
LINK = re.compile(r"(?<!!)\[(?:[^\[\]]|\[[^\]]*\])*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCE = re.compile(r"^(```|~~~)")


def slug(title: str) -> str:
    """L'ancre que GitHub donne a un titre."""
    t = re.sub(r"<[^>]+>", "", title)                  # balises HTML
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)     # [texte](lien) -> texte
    t = t.strip().lower()
    out = []
    for ch in t:
        cat = unicodedata.category(ch)
        if ch in "-_ " or cat[0] in "LN" or cat == "Mn":
            out.append("-" if ch == " " else ch)
    return "".join(out)


def anchors(path: Path) -> set:
    seen, found, fenced = {}, set(), False
    for line in path.read_text(encoding="utf-8").splitlines():
        if FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        m = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if m:
            base = slug(m.group(2))
            n = seen.get(base, 0)
            seen[base] = n + 1
            found.add(base if n == 0 else f"{base}-{n}")
        for a in re.findall(r'<a\s+(?:name|id)="([^"]+)"', line):
            found.add(a)
    return found


def links(path: Path):
    fenced = False
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        line = re.sub(r"`[^`]*`", "", line)            # code en ligne
        for target in LINK.findall(line):
            yield n, target


@pytest.mark.parametrize("page", PAGES, ids=lambda p: str(p.relative_to(ROOT)))
def test_every_relative_link_resolves(page):
    broken = []
    for n, target in links(page):
        if re.match(r"^[a-z][a-z0-9+.-]*:", target):     # http:, https:, mailto:...
            continue
        file_part, _, anchor = target.partition("#")
        dest = (page.parent / file_part).resolve() if file_part else page
        if not dest.exists():
            broken.append(f"line {n}: {target} (no such file)")
            continue
        if anchor and dest.suffix == ".md" and anchor not in anchors(dest):
            broken.append(f"line {n}: {target} (no such heading)")
    assert not broken, "\n".join(broken)


def test_slugs_match_github():
    assert slug("7.12 OAuth bridge (added 2026-12-06)") == "712-oauth-bridge-added-2026-12-06"
    assert slug("E. SQL, a shell command or an HTTP API") == "e-sql-a-shell-command-or-an-http-api"
    assert slug("Plafonds cumulés — spécification") == "plafonds-cumulés--spécification"


# ------------------------------------------------------------ commandes
USER_DOCS = [ROOT / "README.md", *(ROOT / "docs" / n for n in (
    "TUTORIAL.md", "INTEGRATIONS.md", "TROUBLESHOOTING.md", "QUICKSTART.md", "REFERENCE.md", "ARCHITECTURE_EN.md"))]


def code_spans(text):
    """Le code des pages : blocs ``` et `en ligne`."""
    fenced, out = False, []
    for line in text.splitlines():
        if FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            out.append(line)
        else:
            out += re.findall(r"`([^`]+)`", line)
    return out


def test_every_command_the_docs_name_exists():
    """`amthe-xxx` est une commande du paquet, `amthe xxx [yyy]` une
    sous-commande de amthe_cli : une doc ne peut pas citer une commande qui
    n'existe pas (ou plus)."""
    import argparse
    import sys
    import tomllib
    sys.path.insert(0, str(ROOT / "sdk" / "python"))
    import amthe_cli
    scripts = set(tomllib.loads((ROOT / "sdk" / "python" / "pyproject.toml").read_text())["project"]["scripts"])
    top = next(a for a in amthe_cli.parser()._actions if isinstance(a, argparse._SubParsersAction))
    subs = {name: {n for a in p._actions if isinstance(a, argparse._SubParsersAction) for n in a.choices}
            for name, p in top.choices.items()}
    subs.update({name: set() for name in amthe_cli.PASSTHROUGH})
    bad = []
    for doc in USER_DOCS:
        for code in code_spans(doc.read_text(encoding="utf-8")):
            # `docker compose exec [-T] amthe amthe demo` : le premier `amthe` est le service.
            code = re.sub(r"exec (-T )?amthe ", "exec ", code)
            for cmd in re.findall(r"(?<![\w/.-])(amthe-[a-z0-9-]+)", code):
                if re.search(r"-v\d+$", cmd):          # chaines signees (amthe-authz-v1...), pas des commandes
                    continue
                if cmd not in scripts:
                    bad.append(f"{doc.name}: {cmd}")
            for first, second in re.findall(r"(?<![\w/.-])amthe ([a-z][a-z0-9-]*)(?: ([a-z][a-z0-9-]*))?", code):
                if first not in subs:
                    bad.append(f"{doc.name}: amthe {first}")
                elif subs[first] and second and second not in subs[first]:
                    bad.append(f"{doc.name}: amthe {first} {second}")
    assert not bad, "\n".join(sorted(set(bad)))


def test_every_package_has_the_same_version():
    """Une release publie tout a la meme version (2026-12-19) : PyPI, npm,
    Maven Central, le registre MCP. Le module Go prend l'etiquette de la
    release. Une version oubliee ici publierait un paquet sous un vieux numero."""
    import json
    import re
    import tomllib
    py = tomllib.loads((ROOT / "sdk" / "python" / "pyproject.toml").read_text())["project"]["version"]
    npm = json.loads((ROOT / "sdk" / "typescript" / "package.json").read_text())["version"]
    pom = (ROOT / "sdk" / "java" / "pom.xml").read_text()
    java = re.search(r"<artifactId>amthego</artifactId>\s*<version>([^<]+)</version>", pom).group(1)
    server = json.loads((ROOT / "server.json").read_text())
    ts_server = re.search(r'SERVER_VERSION = "([^"]+)"', (ROOT / "sdk" / "typescript" / "src" / "quick.ts").read_text()).group(1)
    found = {"pyproject": py, "package.json": npm, "pom.xml": java, "server.json": server["version"],
             "server.json packages": server["packages"][0]["version"], "quick.ts SERVER_VERSION": ts_server}
    assert set(found.values()) == {py}, found


def test_sdk_folders_carry_their_own_license():
    """Le serveur est sous BUSL ; les SDK sous Apache-2.0. pkg.go.dev et les
    archives Maven lisent la licence du dossier du module : sans elle, ils
    prendraient celle de la racine (et pkg.go.dev cacherait la doc)."""
    apache = (ROOT / "LICENSE-APACHE").read_text()
    for d in ("go", "java"):
        assert (ROOT / "sdk" / d / "LICENSE").read_text() == apache, d
