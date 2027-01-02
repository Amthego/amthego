"""Documents du banc de l'arbre v2.

design()   : 23 documents qui ont servi a concevoir le format ;
held_out() : 25 autres, gardes de cote, mesures une seule fois avec la version finale.

Les sources publiques sont telechargees une fois dans un dossier de cache (AMTHE_BENCH_CACHE), jamais copiees dans le
depot : certaines nomment des personnes. L'empreinte est celle du jour de la mesure (2027-01-01) ; une source qui a
change depuis est signalee, et ses chiffres changent avec elle."""
import datetime as dt
import hashlib
import json
import os
import random
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "scripts"), str(REPO / "sdk" / "python")]
import nested_benchmark as nb  # noqa: E402

CACHE = Path(os.environ.get("AMTHE_BENCH_CACHE", Path.home() / ".cache" / "amthe_tree_v2_bench"))
_RAW = "https://raw.githubusercontent.com/"
_SIMD, _VEGA = _RAW + "simdjson/simdjson-data/master/jsonexamples/", _RAW + "vega/vega-datasets/main/data/"
_GLTF = _RAW + "KhronosGroup/glTF-Sample-Assets/main/Models/"
SOURCES = {
    "apache_builds": (_SIMD + "apache_builds.json", "f8e3422ac7d3c355"),
    "barley": (_VEGA + "barley.json", "800faf5a0524e214"),
    "cars": (_VEGA + "cars.json", "f686a53678b21f42"),
    "citm": (_SIMD + "citm_catalog.json", "a73e7a883f6ea8de"),
    "countries": (_RAW + "mledoze/countries/master/countries.json", "4c986eb85d414980"),
    "countries_cities": (_RAW + "datasets/geo-countries/main/datapackage.json", "d69e0aa91ede3dd7"),
    "earthquakes": (_VEGA + "earthquakes.json", "a42702a83ffbae67"),
    "eslint": (_RAW + "eslint/eslint/main/package.json", "8448c46ddf009ed9"),
    "flights": (_VEGA + "flights-2k.json", "41de5f0e4177ae3a"),
    "github_events": (_SIMD + "github_events.json", "c9eebb2cf2d46649"),
    "gltf_duck": (_GLTF + "Duck/glTF/Duck.gltf", "98009069c87b165d"),
    "gltf_robot": (_GLTF + "BrainStem/glTF/BrainStem.gltf", "8fc99ed74161aa79"),
    "gsoc": (_SIMD + "gsoc-2018.json", "72f1ef4898d88049"),
    "instruments": (_SIMD + "instruments.json", "f3069235d4e2695d"),
    "mcp_tool": (_RAW + "github/github-mcp-server/main/pkg/github/__toolsnaps__/create_pull_request.snap", "30b11d9262aeaffe"),
    "miserables": (_VEGA + "miserables.json", "8141048828e66a53"),
    "movies": (_VEGA + "movies.json", "e63c499759e3b07b"),
    "npm_koa": ("https://registry.npmjs.org/koa", "543bccd7677fd855"),
    "npm_search": ("https://registry.npmjs.org/-/v1/search?text=json&size=30", "5b1ee122ef8c1bfd"),
    "openapi_petstore": (_RAW + "OAI/learn.openapis.org/main/examples/v3.0/petstore-expanded.json", "f6bfb72631c05ce8"),
    "package_react": (_RAW + "facebook/react/main/package.json", "c038ce1aff9bf2b4"),
    "penguins": (_VEGA + "penguins.json", "0facf769609f1205"),
    "pokedex": (_RAW + "Biuni/PokemonGO-Pokedex/master/pokedex.json", "513ef32eb3000caa"),
    "pypi_numpy": ("https://pypi.org/pypi/numpy/json", "3cc249e6c73f1c8e"),
    "random": (_SIMD + "random.json", "61a3544f2bc987b7"),
    "tiled": (_RAW + "photonstorm/phaser3-examples/master/public/assets/tilemaps/maps/desert.json", "3f37ecab37d315ad"),
    "toon_github": (_RAW + "toon-format/toon/main/benchmarks/data/github-repos.json", "d038c1a4436a3c0c"),
    "twitter": (_SIMD + "twitter.json", "30721e496a8d73cf"),
    "unemployment": (_VEGA + "unemployment-across-industries.json", "c12e32b5b8bf66d5"),
    "update_center": (_SIMD + "update-center.json", "e7b6a037bfdb5abd")}


def load(name):
    """Une source publique, telechargee si elle n'est pas deja en cache."""
    url, want = SOURCES[name]
    path = CACHE / f"{name}.json"
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url, timeout=60) as r:
            path.write_bytes(r.read())
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest()[:16] != want:
        print(f"attention : {name} a change depuis la mesure publiee ({url})", file=sys.stderr)
    return json.loads(data)


def local(name):
    return json.loads((REPO / "scripts" / "real_data" / f"{name}.json").read_text(encoding="utf-8"))


def first(d, n):
    return dict(list(d.items())[:n])


def invoices(n=30):
    r = random.Random(1)
    names = ["Félix", "Zoé", "Benoît", "Maïka", "Hélène", "Loïc", "Anaïs", "Jérôme"]
    towns = ["Lévis", "Montréal", "Québec", "Trois-Rivières", "Gaspé", "Saint-Jérôme"]
    out = []
    for i in range(n):
        due = round(r.uniform(20, 900), 2)
        out.append({"numéro": 1000 + i, "référence": f"F-{1000 + i}", "prénom": r.choice(names), "ville": r.choice(towns),
                    "montant dû": due, "payée": r.random() < .8, "devise": "CAD",
                    "échéance": str(dt.date(2026, 11, 1) + dt.timedelta(days=i % 28))})
    return {"factures": out}


def game_scene(n=40):
    r = random.Random(2)
    out = []
    for i in range(n):
        k = r.choice(["ennemi", "coffre", "porte", "pnj", "lumiere"])
        e = {"id": f"{k}_{i}", "type": k,
             "position": {"x": round(r.uniform(-50, 50), 2), "y": 0, "z": round(r.uniform(-50, 50), 2)}}
        if k == "ennemi":
            e |= {"pv": r.randint(10, 200), "arme": r.choice(["épée", "arc", "hache"]),
                  "etat": r.choice(["patrouille", "attaque", "repos"])}
        elif k == "coffre":
            e |= {"verrouille": r.random() < .5,
                  "butin": [r.choice(["or", "potion", "clé", "gemme"]) for _ in range(r.randint(1, 3))]}
        elif k == "porte":
            e |= {"ouverte": r.random() < .5, "cle": r.choice([None, "cle_rouge", "cle_bleue"])}
        elif k == "pnj":
            e |= {"nom": r.choice(["Maître Bo", "Dame Ines", "Le Forgeron"]),
                  "dialogue": r.choice(["Bienvenue, voyageur !", "Je n'ai plus de fer.", "Méfie-toi de la forêt."])}
        else:
            e |= {"couleur": r.choice(["#ffcc88", "#88ccff"]), "intensite": round(r.uniform(.2, 3), 1)}
        out.append(e)
    return {"scene": "village", "version": 3, "entites": out}


def logs(n=40):
    r = random.Random(3)
    t, out = dt.datetime(2026, 12, 3, 14), []
    for _ in range(n):
        t += dt.timedelta(milliseconds=r.randint(5, 4000))
        level = r.choices(["INFO", "WARN", "ERROR"], [8, 2, 1])[0]
        e = {"timestamp": t.isoformat(timespec="milliseconds") + "Z", "level": level,
             "service": r.choice(["api-gateway", "billing", "auth"]), "env": "production",
             "message": r.choice(["Request completed", "Cache miss for key user:%d" % r.randint(1, 999),
                                  "Connection reset by peer", "Retrying upstream call"]), "duration_ms": r.randint(1, 900)}
        if level == "ERROR":
            e["error"] = {"code": r.choice(["E_TIMEOUT", "E_CONN"]), "retryable": r.random() < .5}
        out.append(e)
    return out


def design():
    tw, ci, eq, mi, np = (load(x) for x in ("twitter", "citm", "earthquakes", "miserables", "npm_search"))
    return {
        "toon_github": load("toon_github")[:25], "films": load("movies")[:40],
        "twitter": {"statuses": tw["statuses"][:6], "search_metadata": tw["search_metadata"]},
        "github_events": load("github_events")[:12],
        "apache_jobs": {"nodeName": "", "jobs": load("apache_builds")["jobs"][:50]},
        "miserables": {"nodes": mi["nodes"][:30], "links": mi["links"][:60]},
        "seismes": {"type": "FeatureCollection", "metadata": eq["metadata"], "features": eq["features"][:20]},
        "pokedex": {"pokemon": load("pokedex")["pokemon"][:20]},
        "npm_search": {"objects": np["objects"][:12], "total": np["total"]},
        "gltf_duck": load("gltf_duck"), "openapi": load("openapi_petstore"), "outil_mcp": load("mcp_tool"),
        "citm": {"areaNames": first(ci["areaNames"], 15), "events": first(ci["events"], 15), "performances": ci["performances"][:5]},
        "crates_serde": local("crates_serde"), "npm_react": local("npm_react"), "pypi_flask": local("pypi_flask"),
        "wd_paris": local("wd_paris"), "factures_fr": invoices(), "scene_jeu": game_scene(), "journaux": logs(),
        "commandes": nb.gen("commandes", 12, 3), "organisation": nb.gen("organisation", 8, 3),
        "contrats": nb.gen("contrats", 8, 3)}


def held_out():
    koa, np, uc, bot = (load(x) for x in ("npm_koa", "pypi_numpy", "update_center", "gltf_robot"))
    return {
        "voitures": load("cars")[:40], "manchots": load("penguins")[:40], "vols": load("flights")[:60],
        "orge": load("barley")[:50], "chomage": load("unemployment")[:50],
        "personnes": {"result": load("random")["result"][:20], "total": 1000}, "pays": load("countries")[:6],
        "jenkins": {"id": uc["id"], "plugins": first(uc["plugins"], 15)}, "gsoc": first(load("gsoc"), 12),
        "instruments": {"instruments": load("instruments")["instruments"][:8]},
        "npm_koa": {"name": "koa", "dist-tags": koa["dist-tags"], "versions": dict(list(koa["versions"].items())[-5:])},
        "pypi_numpy": {"info": {k: v for k, v in np["info"].items() if k != "description"}, "urls": np["urls"][:8]},
        "gltf_robot": {"nodes": bot["nodes"], "accessors": bot["accessors"][:40], "materials": bot.get("materials", [])[:10]},
        "carte_tiled": load("tiled"), "package_react": load("package_react"), "eslint": load("eslint"),
        "datapackage": load("countries_cities"),
        **{n: local(n) for n in ("crates_tokio", "crates_rand", "npm_axios", "npm_express", "npm_lodash", "pypi_django",
                                 "pypi_requests", "wd_adams")}}


PARTS = {"design": design, "held_out": held_out}
