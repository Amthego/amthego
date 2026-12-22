#!/usr/bin/env python3
"""
amthe_dashboard.py -- tableau de bord local (2026-12-14).

Ce que le serveur a decide, ce qui est arrete, ce que le grand livre
contredit, ce qui attend un humain : une page, rafraichie toute seule.

    amthe dashboard                       # base ./amthe_adn.db ou ./.amthego/data/
    amthe dashboard --db /srv/amthe/amthe_adn.db --port 8790
    gate = amthego.start(rules); print(gate.dashboard())   # depuis Python

- Lecture SEULE de la base (SQLite `mode=ro`) : la page ne peut rien changer,
  ni lever un arret, ni approuver. Les decisions restent signees, ailleurs.
- 127.0.0.1 par defaut, et un jeton aleatoire dans l'adresse : un autre
  programme de la machine ne lit pas la page sans lui.
- `/api/summary?t=<jeton>` : les memes chiffres en JSON (supervision).
- Rejeu des decisions (2026-12-22), si la page connait un auteur de politique
  (`serve(..., replayer=agent)`, `amthe dashboard --replay-as NOM`) :
  `/replay?t=<jeton>&hash=<audit_hash>` rejoue une decision avec la politique
  d'alors et celle d'aujourd'hui ; `/replay?t=<jeton>&from=<seq>&verdict=...`
  rejoue un lot (ce qu'un changement de regles a touche). Chaque rejeu est une
  demande SIGNEE par l'auteur au serveur ; rien n'est enregistre, la page
  reste en lecture seule.
"""
from __future__ import annotations

import argparse
import html
import json
import secrets
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

DAY = 86400
INCIDENTS = ("ghost", "duplicate")


def find_db(explicit: Optional[str] = None) -> Path:
    for p in [explicit] if explicit else ["amthe_adn.db", ".amthego/data/amthe_adn.db"]:
        if p and Path(p).is_file():
            return Path(p)
    raise FileNotFoundError(explicit or "amthe_adn.db introuvable ici ni dans .amthego/data/ (--db pour la donner)")


def _rows(con, sql, args=()):
    try:
        return [dict(r) for r in con.execute(sql, args)]
    except sqlite3.OperationalError:
        # Base plus ancienne que la table : rien a montrer, pas une erreur.
        return []


def summary(db: Path, now: Optional[int] = None) -> dict:
    """Les chiffres de la page, lus en lecture seule."""
    now = int(now if now is not None else time.time())
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        day, week = now - DAY, now - 7 * DAY
        counts = _rows(con, "SELECT allowed, COUNT(*) AS n FROM decisions WHERE at >= ? GROUP BY allowed", (day,))
        allowed = sum(r["n"] for r in counts if r["allowed"])
        refused = sum(r["n"] for r in counts if not r["allowed"])
        spend = _rows(con, "SELECT agent, action, COUNT(*) AS n, SUM(amount) AS total FROM authorizations "
                           "WHERE ts >= ? GROUP BY agent, action ORDER BY total DESC, n DESC LIMIT 50", (day,))
        refusals = _rows(con, "SELECT at, agent, action, amount, reason, rule, audit_hash FROM decisions "
                              "WHERE allowed = 0 ORDER BY at DESC LIMIT 25")
        reasons = _rows(con, "SELECT reason, COUNT(*) AS n FROM decisions WHERE allowed = 0 AND at >= ? "
                             "GROUP BY reason ORDER BY n DESC LIMIT 10", (day,))
        stops = _rows(con, "SELECT scope, set_by, reason, at FROM emergency_stops ORDER BY at DESC")
        incidents = _rows(con, "SELECT at, verdict, agent, action, amount, currency, ledger_ref, source FROM ledger_entries "
                               "WHERE at >= ? AND (verdict IN ('ghost', 'duplicate') OR verdict LIKE 'mismatch_%') "
                               "ORDER BY at DESC LIMIT 25", (week,))
        ledger = _rows(con, "SELECT verdict, COUNT(*) AS n FROM ledger_entries WHERE at >= ? GROUP BY verdict", (week,))
        pending = _rows(con, "SELECT id, agent, action, amount, requested_at FROM approvals "
                             "WHERE status = 'pending' ORDER BY requested_at DESC LIMIT 25")
        total = _rows(con, "SELECT COALESCE(SUM(amount), 0) AS t FROM authorizations WHERE ts >= ?", (day,))
        authorized = total[0]["t"] if total else 0
    finally:
        con.close()
    return {
        "generated_at": now, "db": str(db),
        "decisions_24h": {"allowed": allowed, "refused": refused},
        "authorized_amount_24h": round(authorized, 2),
        "refusal_reasons_24h": reasons, "recent_refusals": refusals, "spend_24h": spend,
        "emergency_stops": stops, "ledger_incidents_7d": incidents,
        "ledger_verdicts_7d": {r["verdict"]: r["n"] for r in ledger},
        "pending_approvals": pending,
    }


# -- Page --------------------------------------------------------------------

CSS = """
.viz-root{--surface-0:#f6f6f6;--surface-1:#ffffff;--text-primary:#191919;--text-secondary:#666666;
 --grid:#e7e7e7;--border:rgba(11,11,11,.10);--good:#0aac23;--warning:#fbb315;--serious:#f18a59;--critical:#dc3c3d;
 --good-text:#006c10;color-scheme:light}
@media (prefers-color-scheme:dark){.viz-root{--surface-0:#0f0f0f;--surface-1:#191919;--text-primary:#efefef;
 --text-secondary:#9c9c9c;--grid:#303030;--border:rgba(255,255,255,.10);--good-text:#53c556;color-scheme:dark}}
*{box-sizing:border-box}body{margin:0}
.viz-root{font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--surface-0);
 color:var(--text-primary);min-height:100vh;padding:24px}
header{display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:8px;margin-bottom:20px}
h1{font-size:20px;margin:0}h2{font-size:15px;margin:0 0 10px}
.muted{color:var(--text-secondary);font-size:12px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-bottom:20px}
.tile,.card{background:var(--surface-1);border:1px solid var(--border);border-radius:10px;padding:14px 16px}
.tile .v{font-size:28px;font-weight:650;font-variant-numeric:tabular-nums;margin-top:2px}
.tile .l{color:var(--text-secondary);font-size:12px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:16px}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th{text-align:left;font-weight:600;color:var(--text-secondary);font-size:12px;border-bottom:1px solid var(--grid);padding:6px 8px}
td{border-bottom:1px solid var(--grid);padding:6px 8px;vertical-align:top;overflow-wrap:break-word}
td.n,th.n{text-align:right;white-space:nowrap}
td.t{white-space:nowrap}
.scroll{overflow-x:auto}
.empty{color:var(--text-secondary);padding:8px 0}
.badge{display:inline-flex;align-items:center;gap:5px;font-weight:600;font-size:12px;white-space:nowrap}
.dot{width:9px;height:9px;border-radius:50%;display:inline-block}
.critical .dot{background:var(--critical)}.warning .dot{background:var(--warning)}.good .dot{background:var(--good)}
.ok{color:var(--good-text);font-weight:600}
code{font-size:12px}
a{color:inherit;text-decoration-color:var(--text-secondary);text-underline-offset:2px}
"""


def _t(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(int(ts))) if ts else ""


def _money(x):
    if x is None or x == "":
        return ""
    try:
        return f"{float(x):,.2f}".replace(",", " ")
    except (TypeError, ValueError):
        return html.escape(str(x))


def _badge(kind, icon, label):
    return f'<span class="badge {kind}"><span class="dot"></span>{icon} {html.escape(label)}</span>'


def _table(cols, rows, empty):
    if not rows:
        return f'<div class="empty">{html.escape(empty)}</div>'
    cls = lambda n: {1: "n", 2: "t"}.get(n, "")  # noqa: E731  1 : nombre, 2 : date
    head = "".join(f'<th class="{cls(n)}">{html.escape(c)}</th>' for c, n in cols)
    body = "".join("<tr>" + "".join(f'<td class="{cls(n)}">{cell}</td>' for (_, n), cell in zip(cols, r)) + "</tr>"
                   for r in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


REPLAY_VERDICTS = ("agent_misbehaved", "policy_changed", "ambiguous", "consistent", "outside_policy", "not_reproduced")
_VERDICT_KIND = {"agent_misbehaved": "critical", "policy_changed": "warning", "ambiguous": "warning",
                 "outside_policy": "critical", "not_reproduced": "warning", "consistent": "good"}


def _verdict(v):
    kind = _VERDICT_KIND.get(v or "", "warning")
    return _badge(kind, {"critical": "&#9650;", "warning": "&#9670;", "good": "&#10003;"}[kind], v or "?")


def _page(title: str, body: str, back: str) -> str:
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title><style>{CSS}</style></head>
<body><div class="viz-root"><header><div><h1>{html.escape(title)}</h1>
<div class="muted"><a href="{back}">&larr; dashboard</a> &middot; replayed by a signed request; nothing is recorded</div></div></header>
{body}</div></body></html>"""


def render_replay_one(r: dict, back: str) -> str:
    """Une decision rejouee (`AmtheAgent.replay_decision`)."""
    e = html.escape
    rows = []
    for when, label in (("recorded", "Recorded"), ("then", "Policy of then"), ("today", "Policy of today")):
        d = r.get(when) or {}
        ok = str(d.get("allowed", "")).lower() in ("true", "allowed", "1")
        rows.append((label, '<span class="ok">allowed</span>' if ok else "denied", e(d.get("reason", "") or ""),
                     e(d.get("rule_text") or d.get("rule") or "")))
    body = (f'<div class="card"><p>{_verdict(r.get("verdict"))} &nbsp; {e(r.get("why") or "")}</p>'
            f'<p class="muted">seq {e(str(r.get("seq")))} &middot; {e(r.get("agent") or "")} &middot; '
            f'<code>{e(r.get("action") or "")}</code> &middot; amount {e(str(r.get("amount")))} &middot; '
            f'changed: {e(str(r.get("changed") or "none"))}</p>'
            + _table([("Decision", 0), ("Result", 0), ("Reason", 0), ("Rule", 0)], rows, "") + "</div>")
    return _page("Decision replay", body, back)


def render_replay_batch(b: dict, back: str, link) -> str:
    """Un lot rejoue (`AmtheAgent.replay_decisions`)."""
    e = html.escape
    rows = [(e(str(d.get("seq"))), e(d.get("agent", "")), f'<code>{e(d.get("action", ""))}</code>', _money(d.get("amount")),
             f'{e(d.get("recorded", ""))} &rarr; {e(d.get("today", ""))}', _verdict(d.get("verdict")),
             e(d.get("today_rule_text") or d.get("today_reason") or ""),
             f'<a href="{link(hash=d.get("audit_hash", ""))}">details</a>' if d.get("audit_hash") else "")
            for d in b["decisions"]]
    more = (f'<p><a href="{link(**{"from": b["next_seq"]})}">next decisions &rarr;</a></p>'
            if b.get("next_seq") is not None else "")
    filters = " &middot; ".join(f'<a href="{link(**{"from": 0, "verdict": v})}">{v}</a>' for v in REPLAY_VERDICTS)
    body = (f'<div class="card"><p class="muted">{b["shown"]} shown of {b["scanned"]} scanned &middot; only: {filters}</p>'
            + _table([("Seq", 1), ("Agent", 0), ("Action", 0), ("Amount", 1), ("Recorded → today", 0),
                      ("Verdict", 0), ("Why today", 0), ("", 0)], rows, "No decision in this range.")
            + more + "</div>")
    return _page("Decisions replayed", body, back)


def render(s: dict, refresh: int = 10, replay_link=None) -> str:
    e = html.escape
    d = s["decisions_24h"]
    stops, incidents, pending = s["emergency_stops"], s["ledger_incidents_7d"], s["pending_approvals"]
    verified = s["ledger_verdicts_7d"].get("verified", 0)
    tiles = [
        ("Allowed (24 h)", f"{d['allowed']}"),
        ("Refused (24 h)", f"{d['refused']}"),
        ("Amount authorized (24 h)", _money(s["authorized_amount_24h"])),
        ("Waiting for a human", f"{len(pending)}"),
        ("Verified by the ledger (7 d)", f"{verified}"),
    ]
    tile_html = "".join(f'<div class="tile"><div class="l">{e(label)}</div><div class="v">{v}</div></div>' for label, v in tiles)
    status = (_badge("critical", "&#9632;", f"{len(stops)} emergency stop(s) in force") if stops
              else _badge("good", "&#10003;", "No emergency stop"))
    if incidents:
        status += " &nbsp; " + _badge("critical", "&#9650;", f"{len(incidents)} ledger incident(s) in 7 days")
    sections = [
        ("Emergency stops in force", _table([("Scope", 0), ("Set by", 0), ("Reason", 0), ("Since", 2)],
            [(f"<code>{e(r['scope'])}</code>", e(r["set_by"]), e(r["reason"] or ""), _t(r["at"])) for r in stops],
            "Nothing is stopped.")),
        ("Ledger incidents (7 days)", _table([("When", 2), ("Verdict", 0), ("Agent", 0), ("Action", 0), ("Amount", 1), ("Reference", 0)],
            [(_t(r["at"]), _badge("critical", "&#9650;", r["verdict"]), e(r["agent"] or "(no token)"), e(r["action"]),
              _money(r["amount"]) + (f" {e(r['currency'])}" if r["currency"] else ""), f"<code>{e(r['ledger_ref'])}</code>")
             for r in incidents],
            "The ledger contradicts nothing." if s["ledger_verdicts_7d"] else "No ledger connected (docs/GRAND_LIVRE_SPEC.md).")),
        ("Waiting for a human", _table([("Requested", 2), ("Agent", 0), ("Action", 0), ("Amount", 1), ("Id", 0)],
            [(_t(r["requested_at"]), e(r["agent"]), e(r["action"]), _money(r["amount"]), f"<code>{e(r['id'])}</code>") for r in pending],
            "No approval pending.")),
        ("Authorized in the last 24 hours", _table([("Agent", 0), ("Action", 0), ("Calls", 1), ("Total", 1)],
            [(e(r["agent"]), e(r["action"]), str(r["n"]), _money(r["total"])) for r in s["spend_24h"]],
            "Nothing authorized.")),
        ("Why requests were refused (24 h)", _table([("Reason", 0), ("Count", 1)],
            [(f"<code>{e(r['reason'])}</code>", str(r["n"])) for r in s["refusal_reasons_24h"]],
            "No refusal.")),
        ("Latest refusals" + (" (click the time to replay)" if replay_link else ""),
            _table([("When", 2), ("Agent", 0), ("Action", 0), ("Amount", 1), ("Reason", 0), ("Rule", 0)],
            [((f'<a href="{replay_link(hash=r["audit_hash"])}">{_t(r["at"])}</a>'
               if replay_link and r.get("audit_hash") else _t(r["at"])),
              e(r["agent"]), e(r["action"]), _money(r["amount"]), e(r["reason"]), e(r["rule"] or ""))
             for r in s["recent_refusals"]],
            "No refusal yet.")),
    ]
    if replay_link:
        sections.append(("Replay decisions", '<p>Decide every past decision again, with the policy of then and of today: '
                         f'<a href="{replay_link(**{"from": 0})}">all</a> &middot; '
                         f'<a href="{replay_link(**{"from": 0, "verdict": "policy_changed"})}">changed by a rule change</a> '
                         f'&middot; <a href="{replay_link(**{"from": 0, "verdict": "agent_misbehaved"})}">agent misbehaved</a></p>'))
    cards = "".join(f'<section class="card"><h2>{e(t)}</h2>{body}</section>' for t, body in sections)
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="{int(refresh)}">
<title>Amthego dashboard</title><style>{CSS}</style></head>
<body><div class="viz-root"><header><div><h1>Amthego</h1>
<div class="muted">Read-only view of {e(s['db'])} &middot; updated {_t(s['generated_at'])} &middot; refreshes every {int(refresh)} s</div></div>
<div>{status}</div></header><div class="tiles">{tile_html}</div><div class="grid">{cards}</div></div></body></html>"""


# -- Serveur -----------------------------------------------------------------

def serve(db, host: str = "127.0.0.1", port: int = 8790, token: Optional[str] = None, refresh: int = 10,
          replayer=None):
    """Demarre la page (fil a part). Rend (serveur, adresse avec le jeton).
    `replayer` : un `AmtheAgent` auteur de politique, pour le rejeu."""
    db = find_db(str(db)) if db else find_db()
    token = token or secrets.token_urlsafe(18)

    def link(**q):
        from urllib.parse import urlencode
        return "/replay?" + urlencode({"t": token, **{k: v for k, v in q.items() if v is not None}})

    def replay_page(q) -> tuple:
        one = q.get("hash", [""])[0]
        if one:
            if len(one) > 200 or not all(c.isalnum() or c in ":_-" for c in one):
                return 400, "bad hash"
            return 200, render_replay_one(replayer.replay_decision(audit_hash=one), f"/?t={token}")
        try:
            start = int(q.get("from", ["0"])[0])
        except ValueError:
            return 400, "bad from"
        verdict = q.get("verdict", [None])[0]
        if verdict is not None and verdict not in REPLAY_VERDICTS:
            return 400, "bad verdict"
        batch = replayer.replay_decisions(max(0, start), verdict=verdict, limit=100)
        keep = {"verdict": verdict}
        return 200, render_replay_batch(batch, f"/?t={token}", lambda **q2: link(**{**keep, **q2}))

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if not secrets.compare_digest(q.get("t", [""])[0], token):
                self.send_error(403, "token required")
                return
            if u.path == "/replay":
                if replayer is None:
                    self.send_error(404, "replay needs a policy author (--replay-as)")
                    return
                try:
                    code, text = replay_page(q)
                except Exception as ex:  # refus du serveur, serveur absent : le dire
                    code, text = 502, f"replay failed: {type(ex).__name__}: {ex}"
                if code != 200:
                    self.send_error(code, text)
                    return
                data, kind = text.encode(), "text/html; charset=utf-8"
                self._send(data, kind)
                return
            try:
                s = summary(db)
            except sqlite3.Error as ex:
                self.send_error(503, f"database unreadable: {ex}")
                return
            if u.path == "/api/summary":
                data, kind = json.dumps(s, ensure_ascii=False).encode(), "application/json"
            elif u.path == "/":
                data, kind = render(s, refresh, link if replayer is not None else None).encode(), "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self._send(data, kind)

        def _send(self, data, kind):
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer((host, port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    shown = "127.0.0.1" if host in ("0.0.0.0", "") else host
    return srv, f"http://{shown}:{srv.server_address[1]}/?t={token}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="amthe dashboard", description="tableau de bord local, lecture seule")
    ap.add_argument("--db", help="base du serveur (amthe_adn.db)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--refresh", type=int, default=10, help="secondes entre deux rafraichissements")
    ap.add_argument("--json", action="store_true", help="affiche les chiffres une fois, en JSON, et sort")
    ap.add_argument("--replay-as", metavar="NOM", help="auteur de politique dont la cle signe les rejeux de decisions")
    ap.add_argument("--server", default="127.0.0.1:6565", help="serveur AMTHE pour le rejeu (hote:port)")
    a = ap.parse_args(argv)
    try:
        db = find_db(a.db)
    except FileNotFoundError as ex:
        print(ex, file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(summary(db), indent=2, ensure_ascii=False))
        return 0
    replayer = None
    if a.replay_as:
        import amthe_llm_agent
        host, _, port = a.server.rpartition(":")
        replayer = amthe_llm_agent.AmtheAgent(a.replay_as, "none", host=host or "127.0.0.1", port=int(port))
    srv, url = serve(db, a.host, a.port, refresh=a.refresh, replayer=replayer)
    print(f"tableau de bord : {url}")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
