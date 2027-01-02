#!/usr/bin/env python3
"""
amthe_mcp_proxy.py -- AMTHE devant n'importe quel serveur MCP (2026-11-25).

Le proxy se place entre un client MCP (Claude Desktop, Claude Code, ...) et
un serveur MCP existant, qu'il lance lui-meme. Tout passe tel quel, sauf les
appels d'outils (`tools/call`) : avant chacun, le proxy demande au serveur
AMTHE une autorisation signee (`action_request`, action = nom de l'outil). Un
refus ne parvient jamais au serveur MCP : le client recoit une reponse
d'erreur d'outil (`isError: true`) avec la raison et la regle.

  - Ferme par defaut : serveur AMTHE injoignable, reponse illisible, jeton
    invalide -> l'outil n'est pas appele.
  - Avec la cle publique du serveur (`--server-key` ou
    AMTHE_SERVER_PUBLIC_KEY), chaque autorisation doit porter un jeton signe
    par cette cle, pour CET outil, CET agent et CE montant, jamais deja
    utilise (`AmtheGuard`). Un faux serveur ne peut donc pas autoriser un
    outil. Sans cette cle, le proxy croit la reponse du serveur sur parole :
    a reserver a un serveur local de confiance.
  - Chaque demande, acceptee ou refusee, laisse sa trace dans l'audit signe.
  - `--amount-arg amount` : la valeur de cet argument de l'outil est envoyee
    comme montant (regles `amount_above` / `amount_at_most`).
  - `--prefix mcp_` : l'action demandee est `mcp_<outil>`.

Usage (configuration d'un client MCP) :

  {"mcpServers": {"fichiers": {"command": "python3",
     "args": ["/chemin/Amthe/sdk/python/amthe_mcp_proxy.py",
              "--server-key", "/chemin/amthe_adn.db.server_key.pub", "--",
              "npx", "-y", "@modelcontextprotocol/server-filesystem", "/tmp"],
     "env": {"AMTHE_AGENT": "agent_fichiers", "AMTHE_PORT": "5050"}}}}

  - `--args-schema schema.json` (2026-11-27) : borne aussi les AUTRES
    arguments, avec les types de amthe-gate (int, num, bool, word, text,
    {"enum": [...]}, {"regex": "..."}). Par outil :
      {"write_file": {"path": {"regex": "/srv/out/[A-Za-z0-9_.-]+"},
                      "$required": ["path"], "$only": true},
       "$default": "deny"}
    Un argument decrit doit avoir le bon type ; `$required` les rend
    obligatoires ; `$only: true` refuse tout argument non decrit ;
    `"$default": "deny"` refuse tout outil absent du schema. Un appel non
    conforme est refuse (`argument_refuse`) AVANT la demande au serveur
    AMTHE : il n'est jamais execute.

  - Types riches (2026-11-29, `amthe_shield`) : `{"path": {"root": ...}}`
    (resolu, liens symboliques compris, doit rester sous la racine),
    `{"url": {"hosts": [...]}}`, `safe_arg`, `iban` (cle mod-97), bornes `{"int": {"min", "max"}}`,
    `{"text": {"max_len"}}`, et des listes et objets imbriques
    (`{"list": {...}}`, `{"object": {...}}`). Le schema peut etre la section
    `tools:` d'un fichier YAML `amthe.yaml` (`--config`), qui porte aussi la
    politique (`amthe policy apply amthe.yaml`).
  - `--injection mark|block` (2026-11-29) : les resultats d'outils sont
    analyses (motifs, `amthe_shield.scan_injection`) ; `mark` ajoute un
    avertissement en tete, `block` ne transmet pas le contenu.
    `--injection-judge openrouter:<modele>` ajoute un modele juge pour ce
    que les motifs n'ont pas vu (le texte part chez ce fournisseur).
  - `$resolve: {invoice_id: {tool: get_invoice, arg: id}}` (2026-12-13) :
    le proxy lit la facture designee avec cet outil de lecture, lie son
    empreinte au jeton, la relit juste avant de transmettre, et refuse si
    elle a change (`snapshot_changed:invoice_id`).
  - Contamination : le resultat d'un outil `$untrusted: true`, ou un
    resultat ou une injection est detectee, contamine la session. Ensuite un outil
    `$taint: deny` est refuse (`session_contaminee`), et un outil
    `$taint: ask` est demande au serveur AMTHE sous le nom
    `tainted.<action>` (regles, approbation humaine, audit).
  - Provenance positive (2026-12-11, `amthe_shield.Provenance`) : un outil
    `$provenance` n'accepte certaines valeurs que si elles ont une source de
    confiance. Sources : les fichiers `--trusted` (la demande de l'humain,
    un annuaire de beneficiaires ou de contacts...) et les resultats des
    outils `$trusted: true` ou aucune injection n'est detectee.
    `$trusted: {"ttl_secs": 300}` : un resultat ne compte que 300 secondes
    (un solde, une liste de beneficiaires qui change) ; sans ttl, il compte
    toute la session.
      {"list_payees": {"$trusted": true},
       "send_money": {"$provenance": {"fields": ["recipient", "amount"],
                                      "text": ["subject"], "on_missing": "deny"}}}
    `fields` : la valeur entiere doit figurer dans une source (`"*"` : tous
    les arguments). `text` : le texte reste libre, mais chaque lien,
    courriel, IBAN ou numero qu'il contient doit figurer dans une source.
    `on_missing: deny` (defaut) refuse (`provenance_manquante:<champ>`) ;
    `ask` demande `prov.<action>` au serveur (regles, approbation, audit).
    `together` (2026-12-14) : [["to_iban", "amount"]] : ces valeurs doivent
    figurer dans un MEME enregistrement (un objet JSON, une ligne de texte)
    d'une source, sinon `provenance_manquante:to_iban+amount`. Un
    beneficiaire connu avec le montant demande pour un autre est refuse.
    Contrairement a `$flow`, une valeur reecrite par le modele (epelee,
    coupee) n'a toujours pas de source : elle est refusee. Les fichiers
    `--trusted` sont relus quand ils changent ; ils ont la confiance du
    fichier de configuration lui-meme (qui les ecrit decide de ce qui est sur).

Limites : un appel d'outil attend la reponse du serveur AMTHE avant de
passer (les autres messages ne sont pas bloques par le serveur MCP, mais
sont traites dans l'ordre). Sans `--args-schema`, le proxy controle QUEL
outil est appele, avec quel montant, pas les autres arguments. La detection
par motifs ne voit que les injections qui se presentent comme telles
(mesure : scripts/injection_benchmark.py) ; la contamination par source
`$untrusted` n'en depend pas.

Test en direct : test_mcp_proxy_live.py.
"""
import argparse
import json
import re
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

SDK = Path(__file__).resolve().parent
sys.path.insert(0, str(SDK))


class Gate:
    """Decide, pour chaque appel d'outil, s'il peut passer."""

    def __init__(self, agent_name, host, port, server_key=None, prefix="", amount_arg=None, args_schema=None):
        import amthe_llm_agent as m
        self.m = m
        self.schema = load_args_schema(args_schema)
        self.agent = m.AmtheAgent(agent_name, "none", host=host, port=port)
        self.prefix, self.amount_arg = prefix, amount_arg
        self.guard = None
        if server_key:
            from amthe_guard import AmtheGuard
            # Jeton demande et verifie dans ce processus (pas de transit) :
            # pas de preuve de possession ; les arguments, eux, sont toujours lies.
            self.guard = AmtheGuard(server_key, require_proof=False, require_args=True)

    def decide(self, tool, arguments, taint=None, prov=None, upstream=None, internal=False):
        """(autorise, raison, regle). Toute erreur refuse. Si la session est
        contaminee, un outil `$taint: deny` est refuse et un outil
        `$taint: ask` est demande sous le nom `tainted.<action>`.
        `upstream(outil, arguments)` : appelle un outil du serveur MCP et rend
        son resultat (pour `$resolve`)."""
        if arguments is not None and not isinstance(arguments, dict):
            # Audit 3 (2026-12-18) : le jeton etait lie a {} et le serveur MCP
            # recevait la liste ou le texte tel quel.
            return False, "argument_refuse:arguments_pas_un_objet", None
        if not internal and (tool.startswith(RESERVED) or f"{self.prefix}{tool}".startswith(RESERVED)):
            return False, "nom_reserve", None
        problem = check_arguments(self.schema, tool, arguments)
        if problem:
            return False, f"argument_refuse:{problem}", None
        action = f"{self.prefix}{tool}"
        # Le nom d'outil vient du client : un outil nomme `flow.x` ou
        # `tainted.x` ne doit pas passer pour une demande marquee par le proxy.
        marked = None
        # Flux (2026-12-05) : un identifiant lu dans un resultat non fiable
        # (adresse, IBAN, URL...) passe dans les arguments de cet outil.
        flow_mode = tool_flag(self.schema, tool, "$flow", "allow")
        if taint is not None and flow_mode != "allow":
            hits = taint.flows_into(arguments)
            if hits and flow_mode == "deny":
                return False, "flux_non_fiable:" + ",".join(f"{i}<-{t}" for i, t in hits[:3]), None
            if hits:
                action, marked = f"flow.{action}", "flow"
        # Provenance positive (2026-12-11) : sans source de confiance, refus ou prov.<action>.
        pspec = provenance_spec(self.schema, tool)
        if pspec and marked is None:
            if prov is None:
                from amthe_shield import Provenance
                prov = Provenance()             # aucune source : tout manque (ferme)
            call = arguments if isinstance(arguments, dict) else {}
            miss = prov.missing(call, pspec["fields"]) if pspec["fields"] else []
            miss += [f"{f}({i})" for f, i in prov.missing_identifiers(call, pspec["text"])]
            if not miss:
                miss += prov.missing_together(call, pspec["together"])
            if miss:
                if pspec["on_missing"] == "deny":
                    return False, "provenance_manquante:" + ",".join(miss[:3]), None
                action, marked = f"prov.{action}", "prov"
        if taint is not None and taint.tainted and marked is None:
            mode = tool_flag(self.schema, tool, "$taint", "allow")
            if mode == "deny":
                return False, f"session_contaminee:{taint.describe()}", None
            if mode == "ask":
                action, marked = f"tainted.{action}", "tainted"
        amount = None
        if self.amount_arg and isinstance(arguments, dict) and self.amount_arg in arguments:
            amount = arguments[self.amount_arg]
        try:
            if not self.agent.registered and not self.agent.register():
                return False, "agent_non_enregistre", None
            # Arguments exacts (2026-12-05) : le jeton ne vaut que pour CET appel.
            call_args = arguments if isinstance(arguments, dict) else {}
            # Objet reference fige (2026-12-13) : l'empreinte de ce que designe
            # l'argument est liee au jeton, et relue avant de transmettre.
            resolvers = None
            rspec = resolve_spec(self.schema, tool)
            if rspec:
                from amthe_guard import Unauthorized, with_snapshots
                if upstream is None:
                    return False, "snapshot_unavailable:proxy", None
                resolvers = {a: (lambda ref, t=t, k=k: upstream(t, {k: ref})) for a, (t, k) in rspec.items()}
                try:
                    call_args = with_snapshots(call_args, resolvers)
                except Unauthorized as e:
                    return False, e.reason, None
            allowed, resp = self.agent.request_action(action, amount, args=call_args)
            f = resp.fields
            if not allowed:
                reason = f.get("reason") or resp.purpose or "refuse"
                if marked == "flow":
                    reason += f" (asked as {action}: arguments taken from an untrusted result)"
                if marked == "prov":
                    reason += f" (asked as {action}: values without a trusted source)"
                if marked == "tainted":
                    reason += f" (asked as {action}: session tainted by {taint.describe()})"
                return False, reason, (f.get("rule"), f.get("rule_text"))
            if self.guard is not None:
                from amthe_guard import AuthorizationToken, Unauthorized
                try:
                    self.guard.run(AuthorizationToken.from_response(resp), action, lambda: None,
                                   agent=self.agent.name, amount=amount, call_args=call_args,
                                   resolvers=resolvers)
                except Unauthorized as e:
                    return False, f"jeton_invalide:{e.reason}", None
            elif resolvers:
                from amthe_guard import Unauthorized, verify_snapshots
                try:
                    verify_snapshots(call_args, resolvers)
                except Unauthorized as e:
                    return False, e.reason, None
            return True, f.get("reason"), f.get("rule")
        except Exception as e:  # noqa: BLE001 -- ferme par defaut
            return False, f"amthe_indisponible:{type(e).__name__}", None


def read_config_file(path):
    """Un fichier JSON ou YAML (.yaml / .yml, PyYAML requis : pip install 'amthego[yaml]')."""
    path = str(path)
    text = Path(path).read_text()
    if path.endswith((".yaml", ".yml")):
        try:
            import yaml
        except ImportError:
            raise SystemExit(f"{path} : PyYAML manque (pip install pyyaml, ou pip install 'amthego[yaml]')") from None
        try:
            return yaml.safe_load(text)
        except yaml.YAMLError as e:
            raise SystemExit(f"{path} : YAML illisible : {e}") from None
    try:
        return json.loads(text)
    except ValueError as e:
        raise SystemExit(f"{path} : JSON illisible : {e}") from None


TOOL_KEYS = {"$required", "$only", "$untrusted", "$taint", "$flow", "$trusted", "$provenance", "$resolve"}


def load_args_schema(schema):
    """None, un dict, ou le chemin d'un fichier JSON ou YAML. Dans un fichier
    `amthe.yaml` complet, la section `tools:` est le schema et
    `tools_default: deny` son `$default`. Un schema mal ecrit arrete le
    proxy au demarrage, pas au premier appel."""
    if schema is None:
        return None
    if not isinstance(schema, dict):
        schema = read_config_file(schema)
    if not isinstance(schema, dict):
        raise SystemExit("args-schema : un objet est attendu")
    if "tools" in schema and isinstance(schema["tools"], dict):
        tools = dict(schema["tools"])
        if "tools_default" in schema:
            tools["$default"] = schema["tools_default"]
        schema = tools
    from amthe_shield import validate_kind
    if schema.get("$default", "allow") not in ("allow", "deny"):
        raise SystemExit("args-schema : $default vaut allow ou deny")
    for tool, spec in schema.items():
        if tool.startswith("$"):
            continue
        if not isinstance(spec, dict):
            raise SystemExit(f"args-schema : {tool} doit etre un objet")
        for name, kind in spec.items():
            if name.startswith("$") and name not in TOOL_KEYS:
                raise SystemExit(f"args-schema : {tool}.{name} inconnu (connus : {sorted(TOOL_KEYS)})")
            if name == "$required" and not (isinstance(kind, list) and all(isinstance(x, str) for x in kind)):
                raise SystemExit(f"args-schema : {tool}.$required doit etre une liste de noms")
            if name == "$trusted" and not isinstance(kind, bool):
                trusted_ttl(kind, f"{tool}.$trusted")        # SystemExit si mal ecrit
            elif name in ("$only", "$untrusted") and not isinstance(kind, bool):
                raise SystemExit(f"args-schema : {tool}.{name} doit etre true ou false")
            if name in ("$taint", "$flow") and kind not in ("deny", "ask", "allow"):
                raise SystemExit(f"args-schema : {tool}.{name} vaut deny, ask ou allow")
            if name == "$provenance":
                provenance_spec({tool: spec}, tool)          # SystemExit si mal ecrit
            if name == "$resolve":
                resolve_spec({tool: spec}, tool)             # SystemExit si mal ecrit
            if not name.startswith("$"):
                try:
                    validate_kind(kind, f"{tool}.{name}")
                except (ValueError, __import__("re").error) as e:
                    raise SystemExit(f"args-schema : {tool}.{name} mal ecrit ({e})") from None
        if spec.get("$trusted") and spec.get("$untrusted"):
            raise SystemExit(f"args-schema : {tool} ne peut pas etre $trusted et $untrusted")
    return schema


def resolve_spec(schema, tool):
    """{argument: (outil de lecture, argument de cet outil)} ou {}.
    `$resolve: {invoice_id: {tool: get_invoice, arg: id}}` (2026-12-13) : le
    proxy lit la facture designee par `invoice_id` avec `get_invoice(id=...)`,
    lie son empreinte au jeton, et la relit juste avant de transmettre."""
    raw = tool_flag(schema, tool, "$resolve")
    if raw is None:
        return {}
    name_ok = lambda x: isinstance(x, str) and x and not x.startswith("$")
    if not isinstance(raw, dict) or not raw:
        raise SystemExit(f"args-schema : {tool}.$resolve : objet {{argument: {{tool, arg}}}} attendu")
    out = {}
    for arg, r in raw.items():
        if isinstance(r, str):
            r = {"tool": r}
        if not (name_ok(arg) and isinstance(r, dict) and not set(r) - {"tool", "arg"}
                and name_ok(r.get("tool")) and name_ok(r.get("arg", arg))):
            raise SystemExit(f"args-schema : {tool}.$resolve.{arg} : {{tool: <outil>, arg: <argument>}} attendu")
        if r["tool"] == tool:
            raise SystemExit(f"args-schema : {tool}.$resolve.{arg} : l'outil ne peut pas se lire lui-meme")
        out[arg] = (r["tool"], r.get("arg", arg))
    return out


def provenance_spec(schema, tool):
    """{"fields", "text", "on_missing"} de l'outil, ou None. Une liste seule
    vaut `fields` ; un `$provenance` mal ecrit arrete le proxy."""
    raw = tool_flag(schema, tool, "$provenance")
    if raw is None:
        return None
    if isinstance(raw, (list, str)):
        raw = {"fields": raw}
    if not isinstance(raw, dict) or set(raw) - {"fields", "text", "together", "on_missing"}:
        raise SystemExit(f"args-schema : {tool}.$provenance : objet {{fields, text, together, on_missing}} attendu")
    fields, text, together = raw.get("fields", []), raw.get("text", []), raw.get("together", [])
    # Champs lies (2026-12-14) : [[to_iban, amount]] doivent venir d'un MEME
    # enregistrement de confiance, pas de deux sources differentes.
    if not (isinstance(together, list) and all(isinstance(g, list) and len(g) >= 2 and all(isinstance(x, str) and x for x in g)
                                               for g in together)):
        raise SystemExit(f"args-schema : {tool}.$provenance.together : liste de groupes d'au moins deux noms")
    if fields != "*" and not (isinstance(fields, list) and all(isinstance(x, str) for x in fields)):
        raise SystemExit(f"args-schema : {tool}.$provenance.fields : liste de noms ou \"*\"")
    if not (isinstance(text, list) and all(isinstance(x, str) for x in text)):
        raise SystemExit(f"args-schema : {tool}.$provenance.text : liste de noms")
    if raw.get("on_missing", "deny") not in ("deny", "ask"):
        raise SystemExit(f"args-schema : {tool}.$provenance.on_missing vaut deny ou ask")
    if not fields and not text and not together:
        raise SystemExit(f"args-schema : {tool}.$provenance : fields, text ou together requis")
    return {"fields": fields, "text": text, "together": together, "on_missing": raw.get("on_missing", "deny")}


def trusted_ttl(value, where="$trusted"):
    """Duree de vie (secondes) des resultats d'un outil `$trusted`, ou None
    (toute la session). `$trusted: {"ttl_secs": 300}` (2026-12-14) : un
    resultat plus vieux ne sert plus de source."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, dict) and set(value) == {"ttl_secs"}:
        ttl = value["ttl_secs"]
        if isinstance(ttl, int) and not isinstance(ttl, bool) and ttl > 0:
            return ttl
    raise SystemExit(f"args-schema : {where} vaut true, false ou {{\"ttl_secs\": N}} (N entier > 0)")


class TrustedSources:
    """Les sources de confiance d'une session : les fichiers `--trusted`
    (relus quand ils changent) et les resultats des outils `$trusted`.
    Un resultat appris avec `ttl` cesse de compter apres `ttl` secondes."""

    def __init__(self, files=(), clock=None):
        self.files = [Path(f) for f in files]
        for f in self.files:
            if not f.is_file():
                raise SystemExit(f"--trusted : {f} introuvable")
        self.results, self._stamp, self._prov = [], None, None   # results : [(resultat, expire_a ou None)]
        self._clock = clock or time.monotonic

    def _read(self, f):
        try:
            if f.suffix in (".json", ".yaml", ".yml"):
                return read_config_file(f)
            return f.read_text()
        except (OSError, SystemExit, UnicodeDecodeError):
            return None                     # illisible : moins de confiance, jamais plus

    def provenance(self):
        from amthe_shield import Provenance
        stamp = []
        for f in self.files:
            try:
                st = f.stat()
                stamp.append((st.st_mtime_ns, st.st_size))
            except OSError:
                stamp.append(None)
        now = self._clock()
        live = [(r, exp) for r, exp in self.results if exp is None or exp > now]
        expired = len(live) != len(self.results)
        self.results = live
        if self._prov is None or stamp != self._stamp or expired:
            prov = Provenance()
            for f in self.files:
                data = self._read(f)
                if data is not None:
                    prov.learn(data)
            for r, _ in self.results:
                prov.learn(r)
            self._prov, self._stamp = prov, stamp
        return self._prov

    def learn(self, result, ttl=None):
        self.results.append((result, None if ttl is None else self._clock() + ttl))
        if self._prov is not None:
            self._prov.learn(result)


def tool_flag(schema, tool, key, default=None):
    if not schema:
        return default
    spec = schema.get(tool)
    return spec.get(key, default) if isinstance(spec, dict) else default


def check_arguments(schema, tool, arguments):
    """Texte du probleme, ou None si l'appel est conforme."""
    if schema is None:
        return None
    spec = schema.get(tool)
    if spec is None:
        return "outil_hors_schema" if schema.get("$default") == "deny" else None
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return "arguments_non_objet"
    from amthe_shield import check_value, BadValue
    missing = [a for a in spec.get("$required", []) if a not in arguments]
    if missing:
        return f"manquant:{','.join(missing)}"
    described = {k for k in spec if not k.startswith("$")}
    if spec.get("$only"):
        extra = sorted(set(arguments) - described)
        if extra:
            return f"en_trop:{','.join(extra)}"
    for name in sorted(described & set(arguments)):
        try:
            check_value(name, spec[name], arguments[name])
        except BadValue as e:
            field, _, detail = str(e).partition(" : ")
            return f"invalide:{field} ({detail})" if detail else f"invalide:{field}"
    return None


SECRET_PATTERNS = [
    ("cle_privee", r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    ("github", r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
    ("cle_api", r"\bsk-(?:ant-|proj-|or-v1-)?[A-Za-z0-9_-]{20,}"),
    ("aws", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("google", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("slack", r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    ("stripe", r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}"),
    ("jwt", r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
]
_ASSIGN = (r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret)"
           r"(\s*[:=]\s*)([\"']?)([^\s\"',;]{6,})")


def redact_text(text):
    """(texte masque, nombre de secrets masques). Les motifs reconnaissables
    (cles d'API, jetons GitHub/Slack/Stripe/AWS/Google, JWT, cles privees) et
    les valeurs de `password=`, `api_key:`... sont remplaces par
    [SECRET MASQUE:<type>]. Le secret lui-meme n'est ecrit nulle part."""
    import re
    count = 0
    for kind, pat in SECRET_PATTERNS:
        text, n = re.subn(pat, f"[SECRET MASQUE:{kind}]", text)
        count += n

    def assign(m):
        if m.group(4).startswith("[SECRET MASQUE"):
            return m.group(0)
        return f"{m.group(1)}{m.group(2)}{m.group(3)}[SECRET MASQUE:valeur]"
    text, n = re.subn(_ASSIGN, assign, text)
    return text, count + n


def redact_result(result):
    """`--redact-secrets` (2026-11-29) : masque les secrets dans tout le texte
    d'un resultat d'outil (content et structuredContent), avant qu'il
    n'atteigne le modele. Renvoie (resultat, nombre de secrets masques)."""
    total = 0

    def walk(v):
        nonlocal total
        if isinstance(v, str):
            new, n = redact_text(v)
            total += n
            return new
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        return v
    return walk(result), total


LEGEND = ("[AMTHE arbre indente, sans perte : « @liste[N]^parent: colonnes » declare une liste ; une ligne par "
          "element ; enfants indentes sous leur parent ; champ=valeur si present]\n")


def compact_text(data, level=None):
    """Arbre AMTHE d'un document JSON, avec sa legende sur la premiere ligne ; None si la relecture ne redonne pas
    exactement le meme JSON. level : arbre v2 a ce niveau, et la legende ne dit que les regles du texte (2027-01-02)."""
    if level:
        import amthe_tree2
        tree = amthe_tree2.encode_tree_v2(data, level)
        back, legend = amthe_tree2.decode_tree_v2(tree), "[" + amthe_tree2.tree_v2_guide(tree).replace("\n", " ") + "]\n"
    else:
        import amthe_compact
        tree, legend = amthe_compact.encode_tree_indented(data), LEGEND
        back = amthe_compact.decode_tree_indented(tree)
    return legend + tree if json.dumps(back, sort_keys=True) == json.dumps(data, sort_keys=True) else None


def compact_result(result, min_gain=0.10, level=None):
    """`--compact-results` (2026-11-27) : dans le resultat d'un outil, chaque
    texte qui est un document JSON (objet ou liste) devient un arbre indente
    AMTHE -- SEULEMENT si la relecture redonne exactement le meme JSON et si le
    texte (legende comprise) est au moins `min_gain` plus court. Sinon le
    texte reste tel quel. Renvoie (resultat, caracteres economises).
    `structuredContent`, s'il existe, n'est pas touche."""
    content = result.get("content") if isinstance(result, dict) else None
    if not isinstance(content, list):
        return result, 0
    out, saved = [], 0
    for item in content:
        text = item.get("text") if isinstance(item, dict) and item.get("type") == "text" else None
        if isinstance(text, str) and text.lstrip()[:1] in ("{", "["):
            try:
                candidate = compact_text(json.loads(text), level)
            except Exception:  # noqa: BLE001 -- pas convertible : on laisse le texte
                candidate = None
            if candidate and len(candidate) <= len(text) * (1 - min_gain):
                saved += len(text) - len(candidate)
                item = {**item, "text": candidate}
        out.append(item)
    return {**result, "content": out}, saved


# Prefixes que le proxy donne lui-meme aux demandes marquees, et ceux des
# methodes MCP autres que tools/call : un nom d'outil ne peut pas les porter.
RESERVED = ("flow.", "prov.", "tainted.", "mcp.")

# Methodes sans effet de bord, transmises sans demande (audit 3, 2026-12-18).
# Toute autre methode (resources/read, prompts/get, methodes inconnues) est
# demandee a AMTHE sous le nom `mcp.<methode>` (`mcp.resources_read`...),
# parametres lies au jeton ; `--pass-method` en laisse passer une, explicitement.
PASS_METHODS = {"initialize", "ping", "tools/list", "resources/list", "resources/templates/list",
                "prompts/list", "logging/setLevel", "completion/complete"}


def method_action(method):
    return "mcp." + re.sub(r"[^A-Za-z0-9_-]", "_", method)[:100]


from amthe_guard import strict_json  # noqa: E402  (audit 3 : partage avec A2A)


def error_reply(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def denial(mid, tool, reason, rule):
    from amthe_connect import shown_rule
    rule, rule_text = rule if isinstance(rule, tuple) else (rule, None)
    text = f"Refused by Amthego: tool {json.dumps(tool)}, reason {reason}" + shown_rule(rule, rule_text)
    return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": True}}


def main(argv=None):
    ap = argparse.ArgumentParser(description="AMTHE devant un serveur MCP")
    ap.add_argument("--server-key", default=os.environ.get("AMTHE_SERVER_PUBLIC_KEY"),
                    help="cle publique du serveur AMTHE (hex, ou chemin d'un fichier .pub)")
    ap.add_argument("--prefix", default="", help="prefixe des actions demandees")
    ap.add_argument("--amount-arg", default=None, help="argument d'outil qui porte le montant")
    ap.add_argument("--args-schema", "--config", dest="args_schema", default=None,
                    help="fichier JSON ou YAML qui borne les arguments de chaque outil (section tools: d'un amthe.yaml)")
    ap.add_argument("--redact-secrets", action="store_true",
                    help="masque cles d'API, jetons, cles privees et mots de passe dans les resultats d'outils")
    ap.add_argument("--injection", choices=("off", "mark", "block"),
                    default=os.environ.get("AMTHE_INJECTION", "off"),
                    help="injection de prompt dans les resultats d'outils : mark (avertit), block (ne transmet pas)")
    ap.add_argument("--injection-judge", default=os.environ.get("AMTHE_INJECTION_JUDGE"),
                    help="openrouter:<modele> : un modele relit les resultats que les motifs jugent sains "
                         "(le texte part chez ce fournisseur)")
    ap.add_argument("--compact-results", action="store_true",
                    help="resultats d'outils en JSON -> arbre indente AMTHE, sans perte, si plus court")
    ap.add_argument("--compact-level", choices=("names", "columns", "max"), default=None,
                    help="comme --compact-results, en arbre v2 a ce niveau : columns (usuel), names (petit modele), "
                         "max (le moins de tokens)")
    ap.add_argument("--trusted", action="append", default=[],
                    help="fichier de confiance pour $provenance (demande de l'humain, annuaire...), repetable ; "
                         "aussi AMTHE_TRUSTED_FILES (separes par " + os.pathsep + ")")
    ap.add_argument("--pass-method", action="append", default=[],
                    help="methode MCP transmise sans demande a AMTHE (par exemple resources/read), repetable ; "
                         "par defaut, toute methode autre que tools/call, la lecture des listes et les "
                         "notifications est demandee sous le nom mcp.<methode>")
    ap.add_argument("command", nargs=argparse.REMAINDER, help="-- commande du serveur MCP")
    args = ap.parse_args(argv)
    cmd = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not cmd:
        raise SystemExit("commande du serveur MCP manquante (apres --)")
    name = os.environ.get("AMTHE_AGENT")
    if not name:
        raise SystemExit("AMTHE_AGENT manquant : nom de l'agent AMTHE du proxy")
    key = args.server_key
    if key and Path(key).is_file():
        key = Path(key).read_text().strip()

    gate = Gate(name, os.environ.get("AMTHE_HOST", "127.0.0.1"), int(os.environ.get("AMTHE_PORT", "5050")),
                server_key=key, prefix=args.prefix, amount_arg=args.amount_arg,
                args_schema=args.args_schema)
    child = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    out_lock = threading.Lock()

    def emit(obj_or_line):
        line = obj_or_line if isinstance(obj_or_line, str) else json.dumps(obj_or_line, ensure_ascii=False)
        with out_lock:
            sys.stdout.write(line.rstrip("\n") + "\n")
            sys.stdout.flush()

    from amthe_shield import Taint, Judge, scan_with_judge, mark_result, block_result
    if args.injection_judge and args.injection == "off":
        raise SystemExit("--injection-judge demande --injection mark ou block")
    judge = Judge(args.injection_judge) if args.injection_judge else None
    calls = {}                          # id -> outil, pour les tools/call en cours
    calls_lock = threading.Lock()
    taint = Taint()
    trusted_files = args.trusted + [f for f in os.environ.get("AMTHE_TRUSTED_FILES", "").split(os.pathsep) if f]
    sources = TrustedSources(trusted_files)
    schema = gate.schema
    watch_keys = ("$untrusted", "$taint", "$flow", "$trusted")
    watch_taint = bool(schema) and any(isinstance(v, dict) and any(k in v for k in watch_keys)
                                       for v in schema.values())
    compact = args.compact_results or args.compact_level
    rewrite = compact or args.redact_secrets or args.injection != "off" or watch_taint

    def compact_line(line):
        try:
            msg = json.loads(line)
        except ValueError:
            return line
        msgs = msg if isinstance(msg, list) else [msg]
        changed = False
        for i, m in enumerate(msgs):
            if not isinstance(m, dict) or "result" not in m:
                continue
            with calls_lock:
                if m.get("id") not in calls:
                    continue
                tool = calls.pop(m.get("id"))
            result = m["result"]
            if args.redact_secrets:
                result, hidden = redact_result(result)
                if hidden:
                    changed = True
                    sys.stderr.write(f"[amthe-mcp-proxy] {hidden} secret(s) masque(s) dans un resultat d'outil\n")
            if tool_flag(schema, tool, "$untrusted"):
                taint.add(tool, "untrusted")
                taint.absorb(tool, result)
            injected = False
            if args.injection != "off" and isinstance(result, dict):
                cats = scan_with_judge(result, judge)
                if cats:
                    injected = True
                    taint.add(tool, "injection")
                    taint.absorb(tool, result)
                    sys.stderr.write(f"[amthe-mcp-proxy] injection possible dans le resultat de {tool} : {cats}\n")
                    result = block_result(cats) if args.injection == "block" else mark_result(result, cats)
                    changed = True
            # Un outil `$trusted` devient une source de confiance, sauf si une
            # injection y est detectee. Appris AVANT compaction ou marquage.
            if tool_flag(schema, tool, "$trusted") and not injected:
                sources.learn(m["result"] if not args.redact_secrets else result,
                              ttl=trusted_ttl(tool_flag(schema, tool, "$trusted")))
            if compact:
                result, saved = compact_result(result, level=args.compact_level)
                changed = changed or bool(saved)
            msgs[i] = {**m, "result": result}
        if not changed:
            return line
        return json.dumps(msgs if isinstance(msg, list) else msgs[0], ensure_ascii=False)

    # Lectures du proxy lui-meme (`$resolve`) : ses requetes portent un id
    # a lui, et leurs reponses ne sont jamais transmises au client.
    pending = {}                         # id -> [Event, reponse]
    pending_lock = threading.Lock()

    def own_response(line):
        try:
            m = json.loads(line)
        except ValueError:
            return False
        if not isinstance(m, dict) or not isinstance(m.get("id"), str):
            return False
        with pending_lock:
            slot = pending.get(m["id"])
        if slot is None:
            return False
        slot[1] = m
        slot[0].set()
        return True

    def upstream(tool, arguments, timeout=float(os.environ.get("AMTHE_RESOLVE_TIMEOUT", "10"))):
        rid = f"amthe-resolve-{uuid.uuid4().hex}"
        slot = [threading.Event(), None]
        with pending_lock:
            pending[rid] = slot
        try:
            forward(json.dumps({"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                                "params": {"name": tool, "arguments": arguments}}))
            if not slot[0].wait(timeout):
                raise TimeoutError(tool)
        finally:
            with pending_lock:
                pending.pop(rid, None)
        reply = slot[1]
        result = reply.get("result")
        if "error" in reply or not isinstance(result, dict) or result.get("isError"):
            raise LookupError(tool)
        return result

    def pump():
        for line in child.stdout:
            if line.strip():
                if own_response(line):
                    continue
                emit(compact_line(line) if rewrite else line)

    threading.Thread(target=pump, daemon=True).start()

    def forward(line):
        try:
            child.stdin.write(line.rstrip("\n") + "\n")
            child.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            # Le serveur MCP s'est arrete : plus rien ne peut passer.
            sys.stderr.write(f"[amthe-mcp-proxy] le serveur MCP s'est arrete (code {child.poll()})\n")
            raise SystemExit(child.poll() or 1)

    def canonical(msg):
        # Ce qui est transmis est ce que le proxy a lu, reecrit : pas de
        # difference d'interpretation possible avec le serveur MCP.
        return json.dumps(msg, ensure_ascii=False)

    def screen(msg):
        """Le message s'il peut passer, sinon None (la reponse de refus est
        emise ici). Toute erreur refuse, sans arreter le proxy."""
        if not isinstance(msg, dict):
            emit(error_reply(None, -32600, "requete invalide : un objet JSON-RPC est attendu"))
            return None
        mid = msg.get("id")
        reply = (lambda r: emit(r) if "id" in msg else None)
        method = msg.get("method")
        if "method" not in msg:
            return msg                   # reponse du client a une requete du serveur MCP
        if not isinstance(method, str):
            reply(error_reply(mid, -32600, "methode invalide"))
            return None
        params = msg.get("params")
        if params is not None and not isinstance(params, dict):
            # R1 (red-team 2026-12-18) : `"params": [...]` arretait le proxy.
            reply(error_reply(mid, -32602, "params : un objet est attendu"))
            return None
        params = params or {}
        if method == "tools/call":
            tool = params.get("name")
            if not isinstance(tool, str):
                reply(error_reply(mid, -32602, "nom d'outil manquant"))
                return None
            try:
                ok, reason, rule = gate.decide(tool, params.get("arguments"), taint, sources.provenance(), upstream)
            except Exception as e:  # noqa: BLE001 -- ferme par defaut
                ok, reason, rule = False, f"amthe_indisponible:{type(e).__name__}", None
            if ok:
                if rewrite and "id" in msg:
                    with calls_lock:
                        calls[mid] = tool
                return msg
            reply(denial(mid, tool, reason, rule))
            return None
        if method in PASS_METHODS or method in args.pass_method or method.startswith("notifications/"):
            return msg
        # C7 (red-team 2026-12-18) : resources/read, prompts/get et toute autre
        # methode passaient sans controle.
        action = method_action(method)
        try:
            ok, reason, rule = gate.decide(action, params, None, None, None, internal=True)
        except Exception as e:  # noqa: BLE001
            ok, reason, rule = False, f"amthe_indisponible:{type(e).__name__}", None
        if ok:
            return msg
        from amthe_connect import shown_rule
        rule, rule_text = rule if isinstance(rule, tuple) else (rule, None)
        reply(error_reply(mid, -32001, f"Refused by Amthego: method {json.dumps(method)} (action {action}), reason {reason}"
                          + shown_rule(rule, rule_text)))
        return None

    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            msg = strict_json(line)
        except (ValueError, RecursionError):
            # C4 (red-team 2026-12-18) : la ligne etait transmise telle quelle ;
            # un serveur MCP au parseur laxiste pouvait y lire un appel.
            emit(error_reply(None, -32700, "JSON invalide : ligne refusee par le proxy"))
            continue
        if isinstance(msg, list):  # lot JSON-RPC : seuls les elements autorises passent
            if not msg:
                emit(error_reply(None, -32600, "lot vide"))
                continue
            kept = [x for x in (screen(m) for m in msg) if x is not None]
            if kept:
                forward(canonical(kept))
            continue
        if screen(msg) is not None:
            forward(canonical(msg))
    try:
        child.stdin.close()
    except OSError:
        pass
    try:
        child.wait(timeout=float(os.environ.get("AMTHE_PROXY_EXIT_TIMEOUT", "10")))
    except subprocess.TimeoutExpired:
        child.terminate()
        child.wait()


def cli():
    """Point d'entree (commande installee et script) : stdout est reserve au
    protocole, les messages du SDK (enregistrement...) partent sur stderr."""
    import builtins
    _print = builtins.print
    builtins.print = lambda *a, **k: _print(*a, **{**k, "file": sys.stderr})
    main()


if __name__ == "__main__":
    cli()
