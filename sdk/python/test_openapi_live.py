#!/usr/bin/env python3
"""
test_openapi_live.py -- docs/openapi.yaml contre le code et contre le VRAI
serveur (2026-12-19).

Trois verifications, pour que la description de l'API ne puisse pas mentir :
1. le document est un OpenAPI 3.1 valide, et chaque exemple respecte son
   propre schema ;
2. il decrit exactement les routes du routeur (src/server/rest_api.rs) : une
   route ajoutee ou retiree sans le document fait echouer ce test ;
3. chaque reponse reelle du serveur (routes de lecture, /v1/message dans tous
   ses cas, erreurs) respecte le schema documente pour son code HTTP.

Saute si target/debug/amthe_parser n'est pas compile.
"""
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")
jsonschema = pytest.importorskip("jsonschema")

SDK = Path(__file__).resolve().parent
ROOT = SDK.parent.parent
SPEC_PATH = ROOT / "docs" / "openapi.yaml"
ROUTER = ROOT / "src" / "server" / "rest_api.rs"
BINARY = ROOT / "target" / "debug" / "amthe_parser"
sys.path.insert(0, str(SDK))
import amthe_signing  # noqa: E402

SPEC = yaml.safe_load(SPEC_PATH.read_text())
PORT, REST = 5858, 8888


def schema(s):
    """Un schema du document, avec ses $ref resolues dans le document."""
    from referencing import Registry, Resource
    from referencing.jsonschema import DRAFT202012
    reg = Registry().with_resource("urn:openapi", Resource(contents=SPEC, specification=DRAFT202012))
    s = json.loads(json.dumps(s).replace('"#/components', '"urn:openapi#/components'))
    return jsonschema.Draft202012Validator(s, registry=reg, format_checker=jsonschema.FormatChecker())


def response_schema(path, method, status, ctype="application/json"):
    op = SPEC["paths"][path][method]
    r = op["responses"][str(status)]
    if "$ref" in r:
        r = SPEC["components"]["responses"][r["$ref"].rsplit("/", 1)[1]]
    return r["content"][ctype]["schema"]


def check(path, method, status, body, ctype="application/json"):
    errors = sorted(schema(response_schema(path, method, status, ctype)).iter_errors(body), key=str)
    assert not errors, f"{method.upper()} {path} {status}: " + "; ".join(e.message for e in errors[:5])


# ------------------------------------------------------------ document seul
def test_the_document_is_valid_openapi_3_1():
    validator = pytest.importorskip("openapi_spec_validator")
    validator.validate(SPEC)
    assert SPEC["openapi"].startswith("3.1")


def test_every_example_matches_its_schema():
    seen = 0
    for path, ops in SPEC["paths"].items():
        for method, op in ops.items():
            body = op.get("requestBody", {}).get("content", {}).get("application/json")
            if body:
                for name, ex in body.get("examples", {}).items():
                    errs = list(schema(body["schema"]).iter_errors(ex["value"]))
                    assert not errs, f"request example {name}: {errs[0].message}"
                    seen += 1
            for status, r in op["responses"].items():
                if "$ref" in r:
                    r = SPEC["components"]["responses"][r["$ref"].rsplit("/", 1)[1]]
                for ctype, c in r.get("content", {}).items():
                    exs = [("example", c["example"])] if "example" in c else []
                    exs += [(k, v["value"]) for k, v in c.get("examples", {}).items()]
                    for name, value in exs:
                        errs = list(schema(c["schema"]).iter_errors(value))
                        assert not errs, f"{path} {status} {name}: {errs[0].message}"
                        seen += 1
    assert seen >= 10


def test_the_signed_examples_really_verify():
    """Les exemples de requete signes le sont vraiment : un lecteur peut les
    rejouer contre un serveur neuf."""
    exs = SPEC["paths"]["/v1/message"]["post"]["requestBody"]["content"]["application/json"]["examples"]
    for name in ("register", "actionRequest"):
        msg = exs[name]["value"]
        assert amthe_signing.verify_signature(msg, msg["meta"]["public_key"], msg["intent"]["signature"]), name


def test_the_document_lists_exactly_the_routes_of_the_router():
    src = ROUTER.read_text()
    routes = {re.sub(r":(\w+)", r"{\1}", r) for r in re.findall(r'\.route\(\s*"([^"]+)"', src)}
    # Servie par la couche d'authentification (require_token), pas par le routeur.
    assert '"/v1/dashboard/session"' in src
    routes.add("/v1/dashboard/session")
    documented = set(SPEC["paths"])
    assert routes == documented, f"undocumented: {sorted(routes - documented)}; gone: {sorted(documented - routes)}"


def test_open_routes_match_the_server():
    """Ce que le document dit public est exactement ce que le serveur laisse
    passer sans jeton."""
    src = ROUTER.read_text()
    open_in_code = set(re.search(r'matches!\(path\.as_str\(\), ([^)]*)\)', src).group(1).replace('"', "").split(" | "))
    open_in_doc = {p for p, ops in SPEC["paths"].items() for op in ops.values() if op.get("security") == []}
    assert open_in_code == open_in_doc


# ------------------------------------------------------------ en direct
@pytest.fixture(scope="module")
def server():
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    work = Path(tempfile.mkdtemp(prefix="amthe_openapi_"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("AMTHE_")}
    env.update({"AMTHE_PORT": str(PORT), "AMTHE_REST_PORT": str(REST), "AMTHE_KB_VERIFY": "off",
                "AMTHE_ACTION_DEFAULT": "deny"})
    proc = subprocess.Popen([str(BINARY)], cwd=work, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(160):
        try:
            socket.create_connection(("127.0.0.1", REST), timeout=0.5).close()
            break
        except OSError:
            time.sleep(0.25)
    else:
        proc.terminate()
        pytest.fail("API REST injoignable")
    yield (work / "amthe_adn.db.rest_token").read_text().strip()
    proc.terminate()
    proc.wait(timeout=15)


def http(method, path, body=None, token=None, ctype="application/json"):
    headers = {"Content-Type": ctype} if (body is not None and ctype) else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{REST}{path}", data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


READS = ["/", "/health", "/.well-known/jwks.json", "/v1/dashboard.json", "/audit/stats", "/deontic/executions",
         "/graphify/export", "/graphify/stats", "/graphify/filter", "/graphify/search?q=a",
         "/graphify/traverse?start=a", "/wai/dictionaries", "/wai/dictionaries/latest", "/wai/stats",
         "/calibration/agents", "/calibration/agents/nobody", "/audit/no_such_case"]


def test_every_read_route_answers_as_documented(server):
    for url in READS:
        path = url.split("?")[0]
        tmpl = {"/calibration/agents/nobody": "/calibration/agents/{agent_name}",
                "/audit/no_such_case": "/audit/{case_id}"}.get(path, path)
        status, headers, raw = http("get", url, token=server)
        assert str(status) in SPEC["paths"][tmpl]["get"]["responses"], f"{url}: undocumented status {status}"
        check(tmpl, "get", status, json.loads(raw))
    status, _, raw = http("post", "/audit/query?limit=5", token=server)
    check("/audit/query", "post", status, json.loads(raw))
    assert status == 200


def test_missing_parameters_give_the_documented_400(server):
    for url, tmpl in (("/graphify/search", "/graphify/search"), ("/graphify/traverse", "/graphify/traverse")):
        status, _, raw = http("get", url, token=server)
        assert status == 400
        check(tmpl, "get", 400, json.loads(raw))


def test_routes_marked_secured_refuse_without_the_token(server):
    for path, ops in SPEC["paths"].items():
        for method, op in ops.items():
            if op.get("security") == [] or path == "/v1/dashboard":
                continue
            url = path.replace("{case_id}", "x").replace("{agent_name}", "x")
            status, _, raw = http(method, url, body=b"" if method == "post" else None, ctype=None)
            assert status == 401, f"{method.upper()} {path} without token: {status}"
            check(path, method, 401, json.loads(raw))


def test_dashboard_html_login_session_and_replica(server):
    status, headers, raw = http("get", "/v1/dashboard")
    assert status == 200 and headers["Content-Type"].startswith("text/html") and b"#token=" in raw
    status, headers, _ = http("post", "/v1/dashboard/session", token=server)
    assert status == 204 and "HttpOnly" in headers["Set-Cookie"]
    status, headers, raw = http("get", "/v1/replica/snapshot", token=server)
    assert status == 200 and headers["Content-Type"] == "application/vnd.sqlite3" and raw.startswith(b"SQLite format 3")


class Agent:
    def __init__(self):
        _, self.pub, self.priv = amthe_signing.generate_keypair()
        self.name = f"oa_{uuid.uuid4().hex[:8]}"

    def message(self, purpose, relations=(), **intent):
        m = {"version": "v5.0.0", "mode": "A",
             "meta": {"encoder": self.name, "produced_by": self.name, "public_key": self.pub},
             "intent": {"purpose": purpose, "sender": self.name, "receiver": "server", **intent}}
        if relations:
            m["relations"] = list(relations)
        m["intent"]["signature"] = amthe_signing.sign_intent(m, self.priv)
        return m


def send(msg):
    """Envoie un message deja conforme au schema de requete documente."""
    errs = list(schema(SPEC["paths"]["/v1/message"]["post"]["requestBody"]["content"]["application/json"]["schema"])
                .iter_errors(msg))
    assert not errs, errs[0].message
    status, _, raw = http("post", "/v1/message", msg)
    body = json.loads(raw)
    check("/v1/message", "post", status, body)
    return status, body


def test_v1_message_answers_match_the_document_in_every_case(server):
    a = Agent()
    assert send(a.message("agent_register", name=a.name, capabilities="communication"))[1]["intent"]["purpose"] \
        == "agent_register_ack"
    _, r = send(a.message("inform", [{"type": "PERFORM", "subject": a.name, "object": "refund_order",
                                      "modality": "MAY", "amount_at_most": "100"}]))
    assert r["intent"]["purpose"] == "acknowledgement"

    _, ok = send(a.message("action_request", action="refund_order", amount="80", request_id=uuid.uuid4().hex))
    assert ok["intent"]["decision"] == "allowed" and len(ok["intent"]["authorization"]) == 128
    assert [b["block"] for b in ok["blocks"]] == ["META", "INTENT_PAYLOAD", "AUDIT"]
    assert ok["raw"].rstrip().endswith("---END---")

    _, over = send(a.message("action_request", action="refund_order", amount="500", request_id=uuid.uuid4().hex))
    assert (over["intent"]["decision"], over["intent"]["reason"]) == ("denied", "conditions_not_met")
    assert over["intent"]["rule_text"] == "MAY refund_order <=100"
    _, none = send(a.message("action_request", action="delete_account", request_id=uuid.uuid4().hex))
    assert none["intent"]["reason"] == "default_deny_no_explicit_permission" and "rule_text" not in none["intent"]

    forged = a.message("action_request", action="refund_order", amount="80", request_id=uuid.uuid4().hex)
    forged["intent"]["amount"] = "90"
    _, r = send(forged)
    assert r["intent"]["purpose"] == "signature_rejected" and r["meta"]["status"] == "error"

    def status_of(nonce, proof=True):
        intent = {"purpose": "token_status", "sender": "guard", "receiver": "server",
                  "audit_hash": ok["intent"]["audit_hash"], "nonce": nonce, "consume": "true"}
        if proof:
            intent["token_proof"] = hashlib.sha256(ok["intent"]["authorization"].encode()).hexdigest()
        return send({"version": "v5.0.0", "mode": "A", "meta": {"encoder": "guard", "produced_by": "guard"},
                     "intent": intent})[1]["intent"]
    assert status_of("n_openapi_0", proof=False)["status"] == "proof_required"
    assert status_of("n_openapi_1")["status"] == "valid"
    assert status_of("n_openapi_2")["status"] == "used"


def test_v1_message_http_errors_match_the_document(server):
    status, _, raw = http("post", "/v1/message", b"not json")
    assert status == 400
    check("/v1/message", "post", 400, raw.decode(), "text/plain")
    for bad in ([1], {"meta": {}, "intent": {}, "extra": "x"},
                Agent().message("inform", note="x") | {"version": "5"},
                {"meta": {"encoder": "a", "produced_by": "a"}, "intent": {"purpose": "inform", "sender": "a",
                                                                          "receiver": "server", "n": 3}}):
        status, _, raw = http("post", "/v1/message", bad)
        assert status == 400, bad
        body = json.loads(raw)
        check("/v1/message", "post", 400, body)
        assert body["error"] == "message_refuse"
    status, _, _ = http("post", "/v1/message", b"{}", ctype=None)
    assert status == 415 and "415" in SPEC["paths"]["/v1/message"]["post"]["responses"]
