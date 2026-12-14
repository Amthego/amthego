#!/usr/bin/env python3
"""
amthe_ledger.py -- relais du grand livre (2026-12-14, docs/GRAND_LIVRE_SPEC.md).

Un recu d'execution dit ce que l'EXECUTANT affirme. Le grand livre (Stripe,
la banque, la base de production) dit ce qui s'est VRAIMENT passe. Ce relais
recoit les webhooks signes du prestataire, verifie leur signature, et les
transmet au serveur AMTHE sous sa propre cle (`purpose=ledger_entry`). Le
serveur compare au jeton et rend un verdict signe : verified, ghost,
duplicate, mismatch_amount, mismatch_payee, mismatch_currency,
mismatch_action, mismatch_receipt ou reversed. Un incident arrete l'agent
par defaut.

Cote executant, joindre le jeton au paiement :

    stripe.PaymentIntent.create(amount=49900, currency="eur",
        metadata=amthe_ledger.stripe_metadata(token, payee_arg="iban", payee=iban))

Cote relais (un processus a part, avec sa cle, nomme dans
AMTHE_LEDGER_SOURCES ; ni l'agent ni l'executant) :

    amthe ledger-relay --name ledger_stripe --port 8787 --action pay_invoice
    # secret du webhook : STRIPE_WEBHOOK_SECRET (jamais en argument)

Pour un grand livre maison, le meme schema de signature qu'avec Stripe sur
un JSON simple (`generic_entry`), en-tete `X-Amthe-Ledger-Signature`.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

META_TOKEN = "amthe_audit_hash"
META_ACTION = "amthe_action"
META_PAYEE_ARG = "amthe_payee_arg"
META_PAYEE = "amthe_payee"

# Devises sans decimales, et a trois decimales (montants Stripe en unites mineures).
ZERO_DECIMAL = {"bif", "clp", "djf", "gnf", "jpy", "kmf", "krw", "mga", "pyg", "rwf", "ugx", "vnd", "vuv", "xaf", "xof", "xpf"}
THREE_DECIMAL = {"bhd", "jod", "kwd", "omr", "tnd"}


class SignatureError(ValueError):
    """Webhook refuse : signature absente, fausse ou trop ancienne."""


def stripe_metadata(token, action: Optional[str] = None, payee_arg: Optional[str] = None,
                    payee: Optional[str] = None) -> dict:
    """Metadonnees a joindre au paiement chez le prestataire : le jeton (son
    `audit_hash`), et facultativement l'action et le beneficiaire, pour que
    le relais puisse les rapporter tels que le prestataire les a vus."""
    m = {META_TOKEN: getattr(token, "audit_hash", token)}
    act = action or getattr(token, "action", None)
    if act:
        m[META_ACTION] = act
    if payee is not None:
        m[META_PAYEE_ARG] = payee_arg or "payee"
        m[META_PAYEE] = str(payee)
    return m


def verify_signature(body: bytes, header: Optional[str], secret: str, tolerance: int = 300,
                     now: Optional[float] = None) -> None:
    """Schema de Stripe : `t=<secondes>,v1=<hmac-sha256 hex de "t.corps">`,
    plusieurs `v1` permis (rotation du secret). Leve SignatureError."""
    if not header or not secret:
        raise SignatureError("signature_missing")
    parts = [p.split("=", 1) for p in header.split(",") if "=" in p]
    ts = next((v for k, v in parts if k.strip() == "t"), None)
    sigs = [v.strip() for k, v in parts if k.strip() == "v1"]
    if ts is None or not ts.strip().isdigit() or not sigs:
        raise SignatureError("signature_malformed")
    expected = hmac.new(secret.encode(), ts.strip().encode() + b"." + body, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, s) for s in sigs):
        raise SignatureError("signature_invalid")
    if abs((now if now is not None else time.time()) - int(ts)) > tolerance:
        raise SignatureError("signature_too_old")


def sign(body: bytes, secret: str, ts: Optional[int] = None) -> str:
    """En-tete de signature pour `body` (tests, grand livre maison)."""
    t = int(ts if ts is not None else time.time())
    return f"t={t},v1=" + hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()


def _major(amount, currency: str) -> float:
    c = (currency or "").lower()
    div = 1 if c in ZERO_DECIMAL else 1000 if c in THREE_DECIMAL else 100
    return int(amount) / div


def stripe_entry(event: dict, default_action: Optional[str] = None) -> Optional[dict]:
    """Evenement Stripe -> entree du grand livre (arguments de
    `AmtheAgent.report_ledger`), ou None si l'evenement ne dit pas qu'un
    mouvement a eu lieu ou echoue."""
    kind = event.get("type", "")
    obj = (event.get("data") or {}).get("object") or {}
    meta = obj.get("metadata") or {}
    currency = obj.get("currency") or ""
    if kind == "payment_intent.succeeded":
        status, amount = "settled", obj.get("amount_received", obj.get("amount"))
    elif kind == "payment_intent.payment_failed":
        status, amount = "failed", None
    elif kind == "charge.refunded":
        status, amount = "reversed", obj.get("amount_refunded")
    elif kind in ("transfer.created", "payout.paid"):
        status, amount = "settled", obj.get("amount")
    elif kind in ("transfer.reversed", "payout.failed"):
        status, amount = ("reversed" if kind == "transfer.reversed" else "failed"), obj.get("amount")
    else:
        return None
    action = meta.get(META_ACTION) or default_action
    if not action or not obj.get("id"):
        return None
    entry = {"ledger_ref": f"stripe:{obj['id']}" if status != "reversed" else f"stripe:{event.get('id', obj['id'])}",
             "action": action, "status": status, "token": meta.get(META_TOKEN) or None,
             "amount": None if amount is None else _major(amount, currency),
             "currency": currency.upper() or None}
    payee = meta.get(META_PAYEE) or (obj.get("destination") if kind.startswith("transfer.") else None)
    if payee:
        entry["payee_arg"] = meta.get(META_PAYEE_ARG) or "payee"
        entry["payee"] = payee
    return entry


def generic_entry(event: dict, default_action: Optional[str] = None) -> Optional[dict]:
    """Grand livre maison : JSON `{"ref", "status", "audit_hash", "action",
    "amount", "currency", "payee_arg", "payee"}`, montant en unites
    principales."""
    if not event.get("ref") or event.get("status") not in ("settled", "failed", "reversed"):
        return None
    action = event.get("action") or default_action
    if not action:
        return None
    e = {"ledger_ref": str(event["ref"]), "action": action, "status": event["status"],
         "token": event.get("audit_hash") or None, "amount": event.get("amount"),
         "currency": event.get("currency")}
    if event.get("payee") is not None:
        e["payee_arg"], e["payee"] = event.get("payee_arg") or "payee", str(event["payee"])
    return e


class LedgerRelay:
    """Verifie un webhook, le traduit, le transmet sous la cle de `agent`
    (un AmtheAgent nomme dans AMTHE_LEDGER_SOURCES). `ghosts=False` : un
    mouvement sans jeton n'est pas rapporte (compte partage avec des humains ;
    preferez un compte dedie aux agents, ou tout mouvement compte)."""

    def __init__(self, agent, secret: str, default_action: Optional[str] = None, kind: str = "stripe",
                 ghosts: bool = True, server_key: Optional[str] = None, tolerance: int = 300):
        self.agent, self.secret, self.default_action = agent, secret, default_action
        self.kind, self.ghosts, self.server_key, self.tolerance = kind, ghosts, server_key, tolerance

    def handle(self, body: bytes, headers) -> tuple[int, dict]:
        header = headers.get("Stripe-Signature") if self.kind == "stripe" else headers.get("X-Amthe-Ledger-Signature")
        try:
            verify_signature(body, header, self.secret, self.tolerance)
            event = json.loads(body)
        except SignatureError as e:
            return 400, {"error": str(e)}
        except ValueError:
            return 400, {"error": "invalid_json"}
        entry = (stripe_entry if self.kind == "stripe" else generic_entry)(event, self.default_action)
        if entry is None:
            return 200, {"ignored": True}
        if entry["token"] is None and entry["status"] != "reversed" and not self.ghosts:
            return 200, {"ignored": True, "why": "no_token"}
        import amthe_llm_agent as m
        try:
            out = self.agent.report_ledger(entry.pop("ledger_ref"), entry.pop("action"), entry.pop("status"),
                                           server_key=self.server_key, **entry)
        except m.ControlDenied as e:
            # Renvoi du meme webhook : deja inscrit, rien a refaire.
            if e.reason == "ledger_entry_exists":
                return 200, {"duplicate_delivery": True}
            return 500, {"error": e.reason}
        return 200, {"verdict": out.get("verdict"), "entry_hash": out.get("entry_hash")}

    def serve(self, host: str = "127.0.0.1", port: int = 8787, path: str = "/webhook"):
        relay = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                if self.path.split("?")[0] != path:
                    self.send_error(404)
                    return
                n = int(self.headers.get("Content-Length") or 0)
                if n > 1_000_000:
                    self.send_error(413)
                    return
                code, out = relay.handle(self.rfile.read(n), self.headers)
                data = json.dumps(out).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer((host, port), H)
        return srv


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="amthe ledger-relay", description=__doc__.split("\n\n")[0])
    ap.add_argument("--name", required=True, help="nom de la source (dans AMTHE_LEDGER_SOURCES)")
    ap.add_argument("--kind", choices=["stripe", "generic"], default="stripe")
    ap.add_argument("--action", help="action par defaut si le paiement ne la porte pas")
    ap.add_argument("--secret-env", default="STRIPE_WEBHOOK_SECRET", help="variable qui contient le secret du webhook")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--server-port", type=int, default=int(os.environ.get("AMTHE_PORT", "7777")))
    ap.add_argument("--no-ghosts", action="store_true", help="ignorer les mouvements sans jeton")
    a = ap.parse_args(argv)
    secret = os.environ.get(a.secret_env, "")
    if not secret:
        print(f"secret absent : definissez {a.secret_env}", file=sys.stderr)
        return 2
    import amthe_llm_agent as m
    agent = m.AmtheAgent(a.name, "none", port=a.server_port)
    if not agent.register():
        print("enregistrement aupres du serveur refuse", file=sys.stderr)
        return 1
    srv = LedgerRelay(agent, secret, a.action, a.kind, ghosts=not a.no_ghosts).serve(a.host, a.port)
    print(f"relais du grand livre sur http://{a.host}:{a.port}/webhook (source {a.name})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
