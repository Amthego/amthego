"""Sonde red team 4 : meme request_id envoye en parallele a un seul serveur."""
import io, sys, threading, uuid
from contextlib import redirect_stdout
sys.path.insert(0, "/home/user/amthego/sdk/python")
import os
from test_competitor_gaps_live import start

proc, work, port = start({"AMTHE_EXECUTORS": "gate_*"})
os.environ["HOME"] = str(work)
import amthe_llm_agent as m
try:
    def make(p):
        with redirect_stdout(io.StringIO()):
            a = m.AmtheAgent(f"{p}_{uuid.uuid4().hex[:8]}", "none", port=port); assert a.register()
        return a
    owner = make("owner"); bot = make("bot")
    with redirect_stdout(io.StringIO()):
        owner.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "pay_invoice", "modality": "MAY"}])
    for trial in range(5):
        tokens = {}; N = 12; barrier = threading.Barrier(N); ok, denied, err = [], [], []
        rid = f"RACE-{trial}"
        def go():
            barrier.wait()
            try:
                t = bot.authorize("pay_invoice", amount=499, request_id=rid)
                ok.append(t.audit_hash); tokens[t.audit_hash] = t
            except m.ActionDenied as e:
                denied.append(e.value.reason if hasattr(e, "value") else e.reason)
            except Exception as e:
                err.append(repr(e)[:120])
        ths = [threading.Thread(target=go) for _ in range(N)]
        [t.start() for t in ths]; [t.join() for t in ths]
        from amthe_guard import AmtheGuard
        key = (work / "amthe_adn.db.server_key.pub").read_text().strip()
        g = AmtheGuard(key, require_proof=False, require_args=False, online=("127.0.0.1", port))
        paid = []
        for h in ok:
            tok = tokens[h]
            g = AmtheGuard(key, require_proof=False, require_args=False, online=("127.0.0.1", port))
            try:
                g.run(tok, "pay_invoice", lambda: paid.append(rid), amount=499)
            except Exception as e:
                print("   refus garde:", type(e).__name__, str(e)[:150], file=sys.__stderr__, flush=True)
        print(f"   paiements executes pour {rid}: {len(paid)}", file=sys.__stderr__, flush=True)
        print(f"essai {trial}: jetons={len(ok)} distincts={len(set(ok))} refus={sorted(set(denied))} erreurs={err[:2]}", file=sys.__stderr__, flush=True)
finally:
    proc.terminate(); proc.wait(timeout=15)
