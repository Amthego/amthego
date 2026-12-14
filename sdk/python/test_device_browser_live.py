"""La page `docs/device_approve.html` avec une vraie pile WebAuthn
(Chromium et une cle FIDO2 virtuelle, `scripts/device_browser.js`), contre le
vrai serveur : inscription par deux auteurs, puis un oui avec la pression."""

import functools
import http.server
import json
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from test_device_live import mk, server  # noqa: F401  (fixtures)

REPO = Path(__file__).resolve().parent.parent.parent


@pytest.fixture(scope="module")
def page():
    if not shutil.which("node"):
        pytest.skip("node requis")
    if subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode != 0:
        pytest.skip("playwright (node) requis")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(REPO / "docs"))
    handler.log_message = lambda *a: None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    drv = subprocess.Popen(["node", str(REPO / "scripts" / "device_browser.js"), f"http://localhost:{port}/device_approve.html"],
                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def ask(**cmd):
        drv.stdin.write(json.dumps(cmd) + "\n")
        drv.stdin.flush()
        return json.loads(drv.stdout.readline())
    yield ask, f"http://localhost:{port}"
    drv.stdin.close()
    drv.wait(timeout=20)
    httpd.shutdown()


def test_the_browser_page_registers_a_real_webauthn_key_and_approves_with_it(server, mk, page):  # noqa: F811
    import amthe_llm_agent as m
    ask, origin = page
    owner, owner2, bot, human = mk("owner"), mk("owner"), mk("bot"), mk("human")
    key = (server / "amthe_adn.db.server_key.pub").read_text()
    rel = [{"type": "PERFORM", "subject": bot.name, "object": "wire_transfer", "modality": "MAY", "amount_at_most": "500"}]
    owner.publish_policy(rel, key)
    owner2.publish_policy(rel, key)

    reg = ask(cmd="register", approver=human.name)
    assert "error" not in reg, reg
    assert reg["rp_id"] == "localhost" and reg["origin"] == origin and reg["alg"] == "es256"
    owner.enroll_device(**reg)
    assert owner2.enroll_device(**reg)["state"] == "on"

    args = {"to_iban": "NL91 ABNA 0417 1643 00", "amount": 75}
    with pytest.raises(m.ApprovalRequired) as e:
        bot.authorize("wire_transfer", amount=75, args=args)
    aid = e.value.approval_id
    h = [r for r in human.pending_approvals() if r["approval_id"] == aid][0]["args_sha256"]
    wrong = ask(cmd="press", approval_id=aid, args_sha256="0" * 64)
    with pytest.raises(m.ControlDenied) as d:
        human.approve(aid, device=wrong)
    assert d.value.reason == "device_wrong_challenge"
    assert human.approve(aid, device=ask(cmd="press", approval_id=aid, args_sha256=h))
    assert bot.authorize("wire_transfer", amount=75, args=args, approval_id=aid)
