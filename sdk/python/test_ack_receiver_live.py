#!/usr/bin/env python3
"""L'accuse d'un `inform` est adresse a son expediteur (2026-12-22).

Avant, `receiver=` portait l'agent choisi par le routage (le dernier agent
`communication` inscrit, ou le mieux note) : alice recevait un accuse adresse
a bob. L'agent route est maintenant dit a part, dans `routed_to=`.
Contre le VRAI serveur ; saute si target/debug/amthe_parser n'est pas compile.
"""
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import pytest

SDK = Path(__file__).resolve().parent
REPO = SDK.parent.parent
BINARY = REPO / "target" / "debug" / "amthe_parser"
sys.path.insert(0, str(SDK))
PORT = 6571


@pytest.fixture(scope="module")
def server():
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    work = Path(tempfile.mkdtemp(prefix="amthe_ack_"))
    env = {**os.environ, "AMTHE_PORT": str(PORT), "AMTHE_REST_PORT": "9571", "AMTHE_KB_VERIFY": "off", "HOME": str(work)}
    env.pop("AMTHE_DEV_MODE", None)
    proc = subprocess.Popen([str(BINARY)], cwd=work, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(120):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=0.5).close()
            break
        except OSError:
            time.sleep(0.25)
    yield work
    proc.terminate()
    proc.wait(timeout=10)


def test_the_acknowledgement_of_an_inform_goes_to_its_sender(server, monkeypatch):
    monkeypatch.setenv("HOME", str(server))
    import amthe_llm_agent as m
    alice = m.AmtheAgent(f"alice_{uuid.uuid4().hex[:6]}", "none", port=PORT)
    bob = m.AmtheAgent(f"bob_{uuid.uuid4().hex[:6]}", "none", port=PORT)
    assert alice.register() and bob.register()
    r = alice.send_relations("server", [{"type": "STATE", "subject": "x", "object": "y"}])
    line = next(l for l in r.raw.splitlines() if l.startswith("INTENT_PAYLOAD ["))
    fields = dict(p.split("=", 1) for p in line[len("INTENT_PAYLOAD ["):-1].split(", "))
    assert fields["purpose"] == "acknowledgement"
    assert fields["receiver"] == alice.name
    assert fields["routed_to"] in (alice.name, bob.name)
