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
