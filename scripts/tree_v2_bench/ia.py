"""Deux tests de lecture a donner a n'importe quelle IA (Gemini, GPT, Claude, Mistral...), sans cle d'API : un texte a coller
dans une conversation neuve, quarante questions (ou soixante, plus dures), et un correcteur.

    python3 scripts/tree_v2_bench/ia.py ecrire                      # -> conformance/tree_v2/ia/{,dur_}{columns,json}.txt
    python3 scripts/tree_v2_bench/ia.py noter reponse.txt [...]      # les reponses, copiees telles quelles : une colonne chacune
    python3 scripts/tree_v2_bench/ia.py noter dur reponse.txt [...]  # pareil, pour le test plus dur

Meme document et memes questions dans les deux textes d'un test : `json.txt` est le temoin. Une difference entre les notes
vient donc du format, pas des questions."""
import json
import random
import re
import sys
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "sdk" / "python"))
import amthe_tree2  # noqa: E402

DIR = REPO / "conformance" / "tree_v2" / "ia"
CLIENTS = "Tremblay Gagnon Roy Cote Bouchard Gauthier Morin Lavoie Fortin Ouellet Pelletier Belanger".split()
VILLES = {"Laval": "H7A", "Gatineau": "J8P", "Levis": "G6V", "Granby": "J2G", "Rimouski": "G5L", "Mirabel": "J7J"}
OBJETS = "lampe chaise bureau etagere tapis miroir horloge coussin".split()
OPTIONS = {"verni": 12, "livraison": 9, "garantie": 20, "gravure": 7, "emballage": 4}
INCONNU = {"$unknown": {}}


def document(r):
    skus = [f"{o}-{r.randint(10, 99)}" for o in OBJETS]
    ids = r.sample(range(1000, 9999), 8)
    acomptes = [25, None, INCONNU, 40, None, INCONNU, 15, 60]
    r.shuffle(acomptes)
    commandes = []
    for k, n in enumerate(ids):
        i, ville = f"C-{n}", r.choice(list(VILLES))
        c = {"id": i, "client": CLIENTS[k], "statut": r.choice(["payee", "ouverte", "retard"]), "devise": "CAD",
             "url": f"https://boutique.ca/c/{i}", "envoi": {"ville": ville, "code": VILLES[ville]}, "acompte": acomptes[k],
             "note": f"appeler le {r.randint(1, 28)}",
             "lignes": [{"sku": s, "qte": r.randint(1, 9), "prix": r.randint(11, 400) / 4, "photo": f"https://boutique.ca/c/{i}/{s}.jpg",
                         "options": [{"nom": o, "cout": OPTIONS[o] + r.randint(0, 5)} for o in r.sample(list(OPTIONS), r.choice([0, 1, 2, 2]))]}
                        for s in r.sample(skus, r.randint(2, 4))]}
        commandes.append(c)
    for c in r.sample(commandes, 5):
        del c["note"]
    del commandes[5]["envoi"]
    for c in commandes:
        for x in c["lignes"]:
            if not x["options"]:
                del x["options"]
    return {"magasin": "Boreal", "jour": "2026-11-03", "commandes": commandes,
            "depots": {k: {"ville": v, "places": r.randint(40, 400)} for k, v in zip(("LAV", "GAT", "LEV", "GRA"), VILLES)}}


def etat(c, k):
    return "absent" if k not in c else "null" if c[k] is None else "inconnu" if c[k] == INCONNU else "valeur"


def questions(d, r):
    """[(genre, question, reponse)], quarante."""
    cs, q = d["commandes"], []
    lignes = [(c, x) for c in cs for x in c["lignes"]]
    options = [(c, x, o) for c, x in lignes for o in x.get("options", ())]
    r.shuffle(lignes)
    r.shuffle(options)
    seul = [(c, x) for c, x in lignes if sum(y["prix"] == x["prix"] for _, y in lignes) == 1]
    for c in r.sample(cs, 3):
        q.append(("case", f"Quel est le statut de la commande {c['id']} ?", c["statut"]))
    for c in r.sample([c for c in cs if "envoi" in c], 2):
        q.append(("case", f"Dans quelle ville est envoyée la commande {c['id']} ?", c["envoi"]["ville"]))
    for c in r.sample(cs, 3):
        q.append(("valeur commune", f"Quelle est la devise de la commande {c['id']} ?", c["devise"]))
    for c in r.sample(cs, 4):
        q.append(("texte avec {id}", f"Quelle est l'url complète de la commande {c['id']} ?", c["url"]))
    for c, x in lignes[:4]:
        q.append(("texte avec {^id}", f"Quelle est la photo (adresse complète) de {x['sku']} dans la commande {c['id']} ?", x["photo"]))
    for c, x in lignes[4:8]:
        q.append(("ligne fille", f"Dans la commande {c['id']}, quelle est la quantité (qte) de {x['sku']} ?", str(x["qte"])))
    for c, x, o in options[:3]:
        q.append(("petite-fille", f"Dans la commande {c['id']}, quel est le coût de l'option {o['nom']} de {x['sku']} ?", str(o["cout"])))
    for c, x in seul[:3]:
        q.append(("retrouver le parent", f"Quel client a commandé l'article dont le prix est {x['prix']} ?", c["client"]))
    for c in r.sample(cs, 2):
        q.append(("compter", f"Combien de lignes a la commande {c['id']} ?", str(len(c["lignes"]))))
    q.append(("compter", "Combien de commandes ont le statut payee ?", str(sum(c["statut"] == "payee" for c in cs))))
    for c in r.sample(cs, 3):
        q.append(("additionner", f"Quelle est la somme des quantités (qte) de toutes les lignes de la commande {c['id']} ?",
                  str(sum(x["qte"] for x in c["lignes"]))))
    genre = {"null": "nul", "absent": "absent", "inconnu": "inconnu"}
    for want, k in (("null", "acompte"), ("null", "acompte"), ("inconnu", "acompte"), ("inconnu", "acompte"), ("absent", "note"), ("absent", "note")):
        pool = [c for c in cs if etat(c, k) == want and not any(c["id"] in t and k in t for _, t, _ in q)]
        q.append((genre[want], f"Quel est le champ {k} de la commande {r.choice(pool)['id']} ? Réponds null, absent ou inconnu si c'est le cas.", want))
    k = r.choice(list(d["depots"]))
    q.append(("cle", f"Combien de places a le dépôt {k} ?", str(d["depots"][k]["places"])))
    q.append(("cle", "Quel est le code du dépôt qui a le plus de places ?", max(d["depots"], key=lambda k: d["depots"][k]["places"])))
    return q


def document_dur(r):
    """Un entrepot : des tables larges, trois niveaux, des renvois d'une table a l'autre, des textes qui ressemblent a des nombres."""
    def vide(k, v):                                        # un champ rempli, nul, inconnu ou absent
        return [{k: v}, {k: v}, {k: None}, {k: INCONNU}, {}][r.randrange(5)]
    clients, commandes, lots = [], [], iter(r.sample(range(1000, 9999), 99))
    for n, nom in zip(r.sample(range(100, 999), 12), r.sample(CLIENTS, 12)):
        code = r.randint(1, 99)
        clients.append({"id": f"K-{n}", "nom": nom, "ville": r.choice(list(VILLES)), "palier": r.choice(["or", "argent", "bronze"]),
                        "code": r.choice([code, f"{code:04d}"]), "fiche": f"https://entrepot.ca/clients/K-{n}/fiche",
                        **vide("solde", r.randint(-400, 900) / 4)})
    produits = {f"P-{n}": {"nom": o, "poids": r.randint(5, 90) / 10, "stock": r.randint(0, 400), "rayon": f"{r.choice('ABCD')}-{r.randint(1, 20):02d}"}
                for n, o in zip(r.sample(range(10, 99), 8), OBJETS)}
    for n in r.sample(range(1000, 9999), 16):
        i, c = f"B-{n}", r.choice(clients)["id"]
        commandes.append({"id": i, "client": c, "jour": f"2026-{r.choice([10, 11])}-{r.randint(1, 30):02d}", "priorite": r.randint(1, 5),
                          "statut": r.choice(["prete", "bloquee", "partie"]), "payee": r.random() < .6, "devise": "CAD",
                          "transport": {"mode": r.choice(["camion", "train", "avion"]), "code": f"{r.choice('XYZ')}{r.randint(10, 99)}", "delai": r.randint(1, 15)},
                          "poids": r.randint(20, 900) / 10, "suivi": f"https://entrepot.ca/suivi/{c}/{i}", **vide("remise", r.choice([0, 5, 10, 15])),
                          "lignes": [{"produit": p, "qte": r.randint(1, 12), "prix": r.randint(11, 400) / 4, "lot": f"L-{next(lots)}",
                                      **({"retours": [{"motif": m, "nb": r.randint(1, 3)} for m in r.sample(["casse", "erreur", "retard"], r.randint(1, 2))]}
                                         if r.random() < .25 else {})} for p in r.sample(list(produits), r.randint(2, 4))]})
    for c in r.sample(commandes, 2):
        del c["transport"]
    jours = {j: [{"quart": q, "chef": r.choice(CLIENTS), "nb": r.randint(2, 9)} for q in r.sample(["matin", "soir", "nuit"], r.randint(1, 3))]
             for j in ("lundi", "mardi", "jeudi", "samedi")}
    return {"entrepot": "Nord", "version": "2.0", "clients": clients, "produits": produits, "commandes": commandes, "equipes": jours}


def questions_dures(d, r):
    """[(genre, question, reponse)], soixante : chaque reponse est unique, et calculee ici depuis les donnees."""
    cs, ks, ps, q = d["commandes"], {c["id"]: c for c in d["clients"]}, d["produits"], []
    lignes = [(c, x) for c in cs for x in c["lignes"]]
    retours = [(c, x, y) for c, x in lignes for y in x.get("retours", ())]
    r.shuffle(lignes)
    r.shuffle(retours)
    def ask(genre, pool, n, text, want):
        for x in r.sample(pool, n):
            q.append((genre, text(x), str(want(x))))
    champs = ["statut", "priorite", "jour", "poids", "client", "transport.mode", "transport.code", "transport.delai"]
    for k, c in zip(champs, r.sample([c for c in cs if "transport" in c], 8)):
        q.append(("case, table large", f"Quel est le champ {k} de la commande {c['id']} ?", str(c["transport"][k[10:]] if "." in k else c[k])))
    ask("texte compose", cs, 3, lambda c: f"Quel est le suivi (adresse complète) de la commande {c['id']} ?", lambda c: c["suivi"])
    ask("texte compose", d["clients"], 2, lambda c: f"Quelle est la fiche (adresse complète) du client {c['id']} ?", lambda c: c["fiche"])
    for k, n in (("qte", 2), ("prix", 2), ("lot", 2)):
        ask("ligne fille", lignes, n, lambda x, k=k: f"Dans la commande {x[0]['id']}, quel est le champ {k} du produit {x[1]['produit']} ?", lambda x, k=k: x[1][k])
    ask("petite-fille", retours, 3, lambda x: f"Dans la commande {x[0]['id']}, produit {x[1]['produit']}, quel est le nb du retour « {x[2]['motif']} » ?", lambda x: x[2]["nb"])
    ask("retrouver le parent", lignes, 3, lambda x: f"Quelle commande contient le lot {x[1]['lot']} ?", lambda x: x[0]["id"])
    ask("retrouver le parent", retours, 2, lambda x: f"De quel produit est le lot {x[1]['lot']} ?", lambda x: x[1]["produit"])
    ask("relier deux tables", cs, 2, lambda c: f"Quel est le nom du client de la commande {c['id']} ?", lambda c: ks[c["client"]]["nom"])
    ask("relier deux tables", cs, 2, lambda c: f"Dans quelle ville habite le client de la commande {c['id']} ?", lambda c: ks[c["client"]]["ville"])
    ask("relier deux tables", lignes, 2, lambda x: f"Quel est le nom du produit du lot {x[1]['lot']} ?", lambda x: ps[x[1]["produit"]]["nom"])
    ask("relier deux tables", lignes, 2, lambda x: f"Dans quel rayon est rangé le produit du lot {x[1]['lot']} ?", lambda x: ps[x[1]["produit"]]["rayon"])
    ask("compter", ["prete", "bloquee", "partie"], 2, lambda v: f"Combien de commandes ont le statut {v} ?", lambda v: sum(c["statut"] == v for c in cs))
    ask("compter", ["camion", "train", "avion"], 1, lambda v: f"Combien de commandes partent en {v} ?", lambda v: sum(c.get("transport", {}).get("mode") == v for c in cs))
    ask("compter", list(ps), 2, lambda p: f"Combien de commandes contiennent le produit {p} ?", lambda p: sum(x["produit"] == p for _, x in lignes))
    ask("compter", ["or", "argent", "bronze"], 1, lambda v: f"Combien de clients sont au palier {v} ?", lambda v: sum(c["palier"] == v for c in ks.values()))
    q.append(("compter", "Combien de commandes ne sont pas payées (payee = false) ?", str(sum(not c["payee"] for c in cs))))
    ask("additionner", list(ps), 2, lambda p: f"Quelle est la somme des qte du produit {p}, toutes commandes ensemble ?", lambda p: sum(x["qte"] for _, x in lignes if x["produit"] == p))
    ask("additionner", cs, 3, lambda c: f"Quelle est la somme des qte de toutes les lignes de la commande {c['id']} ?", lambda c: sum(x["qte"] for x in c["lignes"]))
    ask("multiplier", lignes, 2, lambda x: f"Combien font qte × prix pour le lot {x[1]['lot']} ?", lambda x: x[1]["qte"] * x[1]["prix"])
    fin = " Réponds null, absent ou inconnu si c'est le cas."
    for k, pool in (("solde", d["clients"]), ("remise", cs)):
        for want in ("null", "inconnu", "absent"):
            ask("null, absent, inconnu", [c for c in pool if etat(c, k) == want], 1, lambda c, k=k: f"Quel est le champ {k} de {c['id']} ?" + fin, lambda c, want=want: want)
    ask("texte ou nombre", d["clients"], 3, lambda c: f"Le champ code du client {c['id']} est-il un texte ou un nombre ? Réponds texte ou nombre.",
        lambda c: "texte" if isinstance(c["code"], str) else "nombre")
    q.append(("le plus grand", "Quelle commande a le plus grand poids ?", max(cs, key=lambda c: c["poids"])["id"]))
    q.append(("le plus grand", "Quel produit (son code) a le plus grand stock ?", max(ps, key=lambda p: ps[p]["stock"])))
    return q


def texte(d, q, forme):
    if forme == "json":
        nom, data = "JSON", json.dumps(d, ensure_ascii=False, separators=(",", ":"))
    else:
        data = amthe_tree2.encode_tree_v2(d, forme)
        assert json.dumps(amthe_tree2.decode_tree_v2(data), sort_keys=True) == json.dumps(d, sort_keys=True)
        nom, data = "AMTHE", amthe_tree2.tree_v2_guide(data) + "\n\n" + data
    inconnu = '{"$unknown":{}}' if forme == "json" else "?"
    return (f"Test de lecture ({nom}). Réponds aux {len(q)} questions avec les données ci-dessous.\n"
            f"Réponds dans un bloc de code, par {len(q)} lignes « numéro. réponse » : la valeur seule, sans explication, les adresses en entier.\n"
            "N'écris pas de programme et n'utilise pas d'outil.\n"
            f"Un champ vaut null s'il est écrit null, inconnu s'il est écrit {inconnu}, absent s'il n'est pas là.\n\n"
            f"--- données ---\n{data}\n--- fin des données ---\n\n" + "\n".join(f"{i}. {t}" for i, (_, t, _) in enumerate(q, 1)) + "\n")


def propre(s):
    """La reponse, sans sa decoration : gras, guillemets, lien, accents, point final, virgule des decimales."""
    s = re.sub(r"^\[(.*?)\]\(.*\)$", r"\1", s.strip().strip("*").strip()).strip("\"'`«»“”<> \u00a0").lower()
    s = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    s = re.sub(r"(?<=\d),(?=\d)", ".", s.rstrip("."))
    try:
        return float(s)
    except ValueError:
        return s


def noter(reponse, q):
    """[(genre, question, attendu, repondu ou None, juste ?)] : une ligne « numero. reponse » par question. ChatGPT copie des
    puces a la place des numeros : elles comptent dans l'ordre, s'il y en a exactement une par question. Gemini copie parfois
    le seul nom du site a la place d'une adresse : la reponse est perdue, ni juste ni fausse (None)."""
    dit = {int(m[1]): m[2] for m in re.finditer(r"^\W*(\d{1,2})\s*[.):\-–]+\**\s*(.*)$", reponse, re.M)}
    puces = re.findall(r"^[*•-] +(.+)$", reponse, re.M)
    if len(puces) == len(q) and len(dit) < len(q):
        dit = dict(enumerate(puces, 1))
    def juste(i, want):
        perdue = want.startswith("https://") and i in dit and propre(dit[i]) == want.split("/")[2]
        return None if perdue else i in dit and propre(dit[i]) == propre(want)
    return [(genre, t, want, dit.get(i), juste(i, want)) for i, (genre, t, want) in enumerate(q, 1)]


def le_test(dur=False):
    """Le document et ses questions, quarante ou soixante : toujours les memes."""
    r = random.Random(2027)
    d = (document_dur if dur else document)(r)
    q = (questions_dures if dur else questions)(d, r)
    assert len(q) == (60 if dur else 40), len(q)
    return d, q


def main():
    if sys.argv[1] == "ecrire":
        for dur in (False, True):
            d, q = le_test(dur)
            for forme in ("columns", "json"):
                out = DIR / f"{'dur_' * dur}{forme}.txt"
                out.write_text(texte(d, q, forme), encoding="utf-8")
                print(out, len(texte(d, q, forme)), "caractères")
        return
    dur = sys.argv[2] == "dur"
    _, q = le_test(dur)
    notes = {f: noter(Path(f).read_text(encoding="utf-8"), q) for f in sys.argv[2 + dur:]}
    print(" " * 24 + "  ".join(Path(f).stem[:16].rjust(16) for f in notes))
    for genre in [*dict.fromkeys(g for g, *_ in q), "TOTAL"]:
        x = [[ok for g, *_, ok in n if genre in (g, "TOTAL")] for n in notes.values()]
        print(f"{genre:24}" + "  ".join((f"{oks.count(True)}/{len(oks) - oks.count(None)}" + f" +{oks.count(None)} perdues" * (None in oks)).rjust(16)
                                        for oks in x))
    for f, n in notes.items():
        for i, (_, t, want, got, ok) in enumerate(n, 1):
            if ok is False:
                print(f"{Path(f).stem} {i}. {t}\n    attendu : {want} ; répondu : {got or 'rien'}")


if __name__ == "__main__":
    main()
