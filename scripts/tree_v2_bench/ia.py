"""Un test de lecture a donner a n'importe quelle IA (Gemini, GPT, Claude, Mistral...), sans cle d'API : un fichier a joindre
ou a coller dans une conversation neuve, quarante questions, et un correcteur.

    python3 scripts/tree_v2_bench/ia.py ecrire                  # -> conformance/tree_v2/ia/{columns,json}.txt
    python3 scripts/tree_v2_bench/ia.py noter reponse.txt [...]  # les reponses, copiees telles quelles : une colonne chacune

Meme document et memes questions dans les deux fichiers : `json.txt` est le temoin. Une difference entre les notes vient donc
du format, pas des questions."""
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


def texte(d, q, forme):
    if forme == "json":
        nom, data = "JSON", json.dumps(d, ensure_ascii=False, separators=(",", ":"))
    else:
        data = amthe_tree2.encode_tree_v2(d, forme)
        assert json.dumps(amthe_tree2.decode_tree_v2(data), sort_keys=True) == json.dumps(d, sort_keys=True)
        nom, data = "AMTHE", amthe_tree2.tree_v2_guide(data) + "\n\n" + data
    inconnu = '{"$unknown":{}}' if forme == "json" else "?"
    return (f"Test de lecture ({nom}). Réponds aux {len(q)} questions avec les données ci-dessous.\n"
            f"Réponds par {len(q)} lignes « numéro. réponse », la valeur seule, sans explication. N'écris pas de code et n'utilise pas d'outil.\n"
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
    """[(genre, question, attendu, repondu ou None, juste ?)] : une ligne « numero. reponse » par question."""
    dit = {int(m[1]): m[2] for m in re.finditer(r"^\W*(\d{1,2})\s*[.):\-–]+\**\s*(.*)$", reponse, re.M)}
    return [(genre, t, want, dit.get(i), i in dit and propre(dit[i]) == propre(want)) for i, (genre, t, want) in enumerate(q, 1)]


def le_test():
    """Le document et ses quarante questions : toujours les memes."""
    r = random.Random(2027)
    d = document(r)
    q = questions(d, r)
    assert len(q) == 40, len(q)
    return d, q


def main():
    d, q = le_test()
    if sys.argv[1] == "ecrire":
        for forme in ("columns", "json"):
            (DIR / f"{forme}.txt").write_text(texte(d, q, forme), encoding="utf-8")
            print(DIR / f"{forme}.txt", len(texte(d, q, forme)), "caractères")
        return
    notes = {f: noter(Path(f).read_text(encoding="utf-8"), q) for f in sys.argv[2:]}
    print(" " * 24 + "  ".join(Path(f).stem[:16].rjust(16) for f in notes))
    for genre in [*dict.fromkeys(g for g, *_ in q), "TOTAL"]:
        x = [[ok for g, *_, ok in n if genre in (g, "TOTAL")] for n in notes.values()]
        print(f"{genre:24}" + "  ".join(f"{sum(oks)}/{len(oks)}".rjust(16) for oks in x))
    for f, n in notes.items():
        for i, (_, t, want, got, ok) in enumerate(n, 1):
            if not ok:
                print(f"{Path(f).stem} {i}. {t}\n    attendu : {want} ; répondu : {got or 'rien'}")


if __name__ == "__main__":
    main()
