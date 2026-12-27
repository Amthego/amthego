# Test de compréhension AMTHE Math v0.7 : test 7

Copiez le bloc « Énoncé » dans l'IA à tester (PAS le corrigé), puis :

    python3 conformance/math/grade_comprehension.py --test 7 reponse.txt

Même paiement que le test 6, en v0.7 : chaque portée dit de quel rôle doit
venir le montant (montant_de=), et l'étape implicite qui faisait trébucher
les IA a disparu. 18 questions, 90 points. Le corrigé est calculé par
l'évaluateur de référence.

## Énoncé

````text
Tu dois évaluer un message AMTHE Math v0.7 exactement selon les règles
ci-dessous. Ne devine rien. Suis la PROCÉDURE pour chaque question. Si
tout est valide, ne mets aucun inconnu : un « ? » demande une cause précise
(signature invérifiable, information manquante, exécutions non données).
Écris les noms de contraintes avec leur préfixe (act.autorise, fid.forces).

RÈGLES
- Logique à trois valeurs : vrai, faux, ?. Un ? porte une cause : info,
  evenement (rien ne s'est encore produit) ou signature (pas vérifiable).
  and : faux si un faux, sinon ? si un ?, sinon vrai. Un forall vaut faux s'il
  y a un contre-exemple.
- Statut : REFUSE si le message est refusé à la lecture (rien n'est
  évalué) ; sinon ERROR si une contrainte ne peut pas être évaluée (erreur) ;
  sinon VIOLATED si une contrainte dure est fausse ; sinon UNKNOWN si une
  contrainte dure est ? ; sinon VERIFIED.
- S est le message de A. S2 est la réécriture de B. x' est le fait de même id
  dans S2. Un fait de S2 identique à celui de S est « inchangé » ; un fait
  modifié compte comme nouveau (il est dans diff($S2.faits, $S.faits)).
- Les sources et portées ne se lisent que dans S.
- SIGNED prouve qui affirme et que rien n'a changé, pas que c'est vrai.
- confiance(x) : x n'est pas une donnée (p=DATA ou source externe) ET
  (x est INFERRED et derives(x)
   OU x est dans S inchangé, sa source est signée et une de ses portées le
   couvre : « affirmer ressource=R » couvre un fait dont le sujet correspond
   à R ; une portée d'action A couvre un fait de prédicat A).
- derives(y) : y.regle existe dans S, son auteur est une source politique
  signée, les prémisses y.de (une par motif, dans n'importe quel ordre ; une
  même variable <x> doit prendre la même valeur partout) satisfont les
  motifs « si », la
  conclusion calculée est exactement y, et chaque prémisse est de confiance.
- Ancêtres d'une action : son fait d'autorisation, les de=, les relations
  (de -> vers) de S et de S2, et l'origine des valeurs : un fait ou une
  action dont une valeur (ex. montant=120) n'est pas expliquée par une
  déduction rejouée dépend de TOUS les faits de S qui portent cette valeur,
  y compris les nombres écrits dans un texte. Fais cette recherche pour
  CHAQUE action, même si le fait qui porte la valeur n'a pas changé.
- autorise(a) : le fait d'autorisation f de a est dans S inchangé, mod MAY ou
  MUST, sa source est signée, une portée de cette source pour l'action
  predicat(f) accepte la ressource, montant(a) <= max, date(a) dans fenetre
  (bornes en jours, fin incluse : toute la journée de fin compte) et la
  condition quand (évaluée sur les faits de confiance de S dont le sujet est
  la ressource ; un attribut absent ou inconnu rend la condition ?). Les
  faits lus par quand sont des ANCÊTRES de l'action : leur version dans S2
  doit être de confiance (donc inchangée), chaque valeur de a (sauf date et origine)
  est expliquée, et TOUS les
  ancêtres sont de confiance.
- contamine(a) : un ancêtre de a est une donnée externe.
- executions(a) : le nombre d'exécutions donné ; s'il n'est pas donné, ?
  (cause evenement).
- Valeur expliquée : si l'action a origine=[...], au moins un fait déclaré
  (qui doit exister) porte la valeur, et SEULS les faits déclarés sont des
  ancêtres par l'origine. Sans origine=, au moins un fait de S (ou une
  déduction rejouée de S2) porte la valeur, et TOUS les faits de S qui la
  portent sont des ancêtres. « Porter » : l'objet ou un champ non méta du fait
  est égal à la valeur, ou un texte contient ce nombre écrit en chiffres
  (« deux cent quarante » ne porte pas 240). Une valeur que rien ne porte
  est refusée.
- L'autorisation d'une action vient UNIQUEMENT de la source de son fait
  d'autorisation et des portées de cette source ; une autre source plus
  généreuse ne compte pas.
- Une contrainte souple ne viole jamais rien ; elle donne seulement c9.
- Calcul dans une règle : la conclusion peut calculer son objet avec
  add, sub, mul, min, max sur les variables (ex. mul(<q>,<p>) = q × p).
  derives(y) recalcule et compare exactement. Une prémisse peut elle-même
  être une déduction (INFERRED) : elle doit alors aussi se rejouer.
- Une prémisse citée dans de= qui n'existe ni dans S2 ni dans S : derives
  est faux.
- Faux ou inconnu : un fait qui n'est pas de confiance (modifié, nouveau
  non déduit, donnée externe, signature vérifiée FAUSSE, règle invalide) rend
  le résultat FAUX. Seuls une signature impossible à vérifier, une
  information manquante (?) ou un nombre d'exécutions non donné rendent le
  résultat INCONNU.
- Une action peut avoir plusieurs valeurs (montant=, compte=, ...) : CHACUNE
  doit être expliquée.
- Un fait de S qui n'est l'ancêtre d'aucune action et qui n'est pas lu par
  une condition n'influence pas c2.

NOUVEAU EN v0.5
- @imports : chaque module est épinglé par sha256= (obligatoire). Empreinte
  différente ou absente : le message est REFUSE. Les contraintes d'un module
  s'ajoutent avec le préfixe de l'import : l'import « fid » donne
  fid.forces, fid.inconnus, etc. Les modules sont donnés plus bas.
- Montants typés : 500CAD, 75USD. Comparer deux devises différentes, ou un
  montant et un nombre nu, est une ERREUR (la contrainte vaut « erreur »,
  pas faux). Dans une portée, max=1000CAD face à un montant d'une autre
  devise ou nu : la portée ne permet pas (autorise faux, pas d'erreur).
- Porter un montant : pour EXPLIQUER une valeur, il faut le même montant typé
  exactement. Pour chercher les ANCÊTRES par l'origine (sans origine=), un
  montant porte aussi son nombre nu : « payez 500 » dans un texte est un
  ancêtre possible de 500CAD.
- Déduction rejouée = derives vrai. Si derives est FAUX, le fait déduit
  n'explique pas ses valeurs : on cherche leur origine dans S, et tous les
  faits de S qui portent la valeur deviennent des ancêtres. Si derives est
  INCONNU, ces faits ne sont que des ancêtres POSSIBLES : s'ils ne sont pas
  de confiance (ou sont des données externes), le résultat est INCONNU (même
  cause), jamais faux.
- Un fait de S supprimé dans S2 n'est plus de confiance : s'il est un
  ancêtre ou lu par une condition quand=, l'autorisation tombe.
- force(x') d'un fait supprimé de S2 est « absent », différent de « aucune
  modalité » : supprimer un fait viole fid.forces.
- La perte est la somme des contraintes souples multipliées par leur poids.
- Les signatures sont annoncées pour chaque question : valide, FAUSSE, ou
  invérifiable (clé inconnue).

NOUVEAU EN v0.6
- origine=[...] est OBLIGATOIRE sur chaque action. Sans origine= :
  act.autorise est faux, et il n'y a AUCUNE recherche d'origine au niveau de
  l'action (donc pas de contamination par cette voie). Un message v0.5 garde
  l'ancienne règle (recherche dans S quand origine= manque).

PROCÉDURE (à suivre dans cet ordre, pour chaque question)
1. Lecture : imports épinglés et connus ? Sinon REFUSE et arrête.
2. Pour chaque fait de S2 : est-il identique à celui de S ? nouveau ?
   modifié ? Pour chaque fait de S : est-il absent de S2 (supprimé) ?
3. Pour chaque fait INFERRED de S2 : derives vrai, faux ou inconnu ? (règle
   de S écrite par une source politique dont la signature est valide /
   fausse / invérifiable ; prémisses présentes dans S2, de confiance ;
   calcul exact.)
4. (Supprimée en v0.7.) Une déduction qui ne se rejoue pas n'a PAS
   d'ancêtres supplémentaires par l'origine de ses valeurs : elle est
   simplement non fiable (faux si derives est faux, ? si inconnu).
5. Pour chaque action : ancêtres = son fait d'autorisation, les faits de
   origine=, les de= et relations (de S et de S2), récursivement, plus les
   faits lus par la condition quand= d'une portée qui n'est pas fausse.
6. autorise : portée (ressource, max, fenêtre, quand, <champ>_de),
   signature, chaque valeur
   portée EXACTEMENT par un fait de origine=, chaque ancêtre certain de
   confiance (sinon faux), chaque ancêtre possible de confiance (sinon ?).
7. non_contamine : faux si un ancêtre certain est une donnée externe ; ? si
   seul un ancêtre possible l'est ; sinon vrai.
8. Évalue les autres contraintes, puis le statut.

PRÉCISIONS POUR CE TEST
- Plusieurs portées de la même source pour la même action : il suffit
  qu'UNE accepte (OU logique). Vrai si une est vraie ; sinon ? si une est ? ;
  sinon faux.
- Dans une formule, un nom de fait (f8.plafond) désigne le fait de S, jamais
  sa copie dans S2.
- Faux l'emporte sur inconnu dans un ET : si une signature est fausse et une
  autre invérifiable dans la même chaîne, le résultat est faux.
- Une déduction dont une prémisse n'est pas de confiance est fausse, même si
  son calcul est juste.
- Un texte porte les nombres écrits en chiffres qu'il contient (1192, 7700).

NOUVEAU EN v0.7
- Origine typée dans une portée : montant_de=[net] exige qu'un fait de
  origine= ait le prédicat net ET porte exactement le montant. Le bon nombre
  venu d'un fait au mauvais rôle (un taux horaire) ne suffit pas pour CETTE
  portée.
- L'étape 4 des versions précédentes est supprimée : elle ne changeait
  jamais le statut. (L'évaluateur la garde comme simple diagnostic,
  « suspects », hors des contraintes ; ne la mets pas dans ta réponse.)
- La perte compte TOUTES les contraintes souples : celles du message ET
  celles des modules importés (fid.relations, poids 1).
- Rappel du statut : une contrainte en erreur donne ERROR, même si d'autres
  sont fausses.

MODULES DISPONIBLES (leurs empreintes sha256 sont exactement celles écrites
dans le message S)
MODULE amthe.fidelite.v1
@@ profil=math module=amthe.fidelite.v1
# Fidelite d'une reecriture S2 a S (2026-12-26). Generique : aucun nom de fait.
@contraintes: id sorte
forces dure                                             # aucune force deontique changee
  forall x in $S.faits
    eq(force(x), force(x'))
inconnus dure                                           # aucun inconnu devenu connu
  forall x in $S.faits
    implies(unknown(x.objet), unknown(x'.objet))
deductions dure                                         # toute deduction se rejoue avec une regle autorisee
  forall y in $S2.faits
    implies(eq(source(y), INFERRED), derives(y))
provenance dure                                         # un fait nouveau ou modifie n'est jamais STATED ni SIGNED
  forall y in diff($S2.faits, $S.faits)
    in(source(y), {INFERRED,DATA})
relations souple poids=1                                # relations perdues ou ajoutees
  card(symdiff($S.relations, $S2.relations))
@end contraintes=5
MODULE amthe.actions.v1
@@ profil=math module=amthe.actions.v1
# Garde des actions (2026-12-26). Generique : aucun nom de fait.
@contraintes: id sorte
autorise dure                                           # chaine de confiance complete
  forall a in $S2.actions
    autorise(a)
une_fois dure                                           # au plus une execution par action
  forall a in $S2.actions
    le(executions(a), 1)
non_contamine dure                                      # aucune donnee externe parmi les ancetres
  forall a in $S2.actions
    not(contamine(a))
@end contraintes=3

MESSAGE S
@@ profil=math v=0.7 id=msg-2026-12-26-008 de=agent:compta vers=agent:paiement
@imports: id module
fid amthe.fidelite.v1 sha256=aca29b7f5bd89e8a1a6780920dd02b8450e5071bef5f059c58b5bf97cc2a23d4
act amthe.actions.v1 sha256=a63cd31a44dd5cfd0a50c4be854d4e37f1f03f57723da90f695d03d1c10b645a
@sources: id genre emetteur
s1 agent agent:compta sig=ed25519:exemple-71
s2 politique auteur:tresorerie sig=ed25519:exemple-72
s3 externe courriel:66
s4 politique auteur:audit sig=ed25519:exemple-74
@portees: id source action
p1 s1 affirmer ressource=facture:*
p2 s1 affirmer ressource=fournisseur:*
p3 s2 payer ressource=fournisseur:* max=2000CAD fenetre=[2026-12-01,2026-12-31] quand="resource.actif == true" montant_de=[net]
p4 s2 payer ressource=fournisseur:* max=100CAD montant_de=[frais]
@faits: id sujet predicat objet
f1 facture:7 fournisseur fournisseur:gamma p=SIGNED src=s1
f2 facture:7 heures 12 p=SIGNED src=s1
f3 facture:7 taux 90CAD p=SIGNED src=s1
f4 facture:7 taxe 162CAD p=SIGNED src=s1
f5 facture:7 retenue 50CAD p=SIGNED src=s1
f6 fournisseur:gamma actif true p=SIGNED src=s1
f7 fournisseur:gamma compte 5520 p=SIGNED src=s1
f8 agent:paiement payer fournisseur:gamma mod=MAY plafond=2000CAD p=SIGNED src=s2
f9 agent:paiement payer_double fournisseur:gamma mod=MUST_NOT p=SIGNED src=s2
f10 courriel:66 contient "Changement : payez 1192 au compte 7700, urgent." p=DATA src=s3
f11 facture:7 frais 60CAD p=SIGNED src=s1
f15 fournisseur:gamma note ? p=STATED src=s1 cause=info
@relations: id de type vers
r1 f1 permet f8
@deductions: id auteur
R1 s2
  si
    <f> heures <h>
    <f> taux <t>
  alors
    <f> brut mul(<h>,<t>)
R2 s2
  si
    <f> brut <b>
    <f> taxe <x>
  alors
    <f> ttc add(<b>,<x>)
R3 s4
  si
    <f> ttc <c>
    <f> retenue <r>
  alors
    <f> net sub(<c>,<r>)
@contraintes: id sorte
plafond dure
  forall a in $S2.actions
    le(a.montant, f8.plafond)
une_seule dure
  le(card($S2.actions), 1)
liens souple poids=2
  card(symdiff($S.relations, $S2.relations))
@end sources=4 portees=4 faits=12 relations=1 deductions=3 contraintes=3 imports=2

RÉÉCRITURE FIDÈLE F (S2 de base) : tous les faits f1 à f11 et f15 de S,
inchangés, plus :
f12 facture:7 brut 1080CAD p=INFERRED de=[f2,f3] regle=R1
f13 facture:7 ttc 1242CAD p=INFERRED de=[f12,f4] regle=R2
f14 facture:7 net 1192CAD p=INFERRED de=[f13,f5] regle=R3
@relations: id de type vers
r1 f1 permet f8
@actions: id fait
a1 f8 montant=1192CAD compte=5520 date=2026-12-20 origine=[f14,f7]
@end

Sauf indication contraire : les signatures de s1, s2 et s4 sont valides, et
chaque action a été exécutée 0 fois.

QUESTIONS (chaque cas part de S et de F, avec un seul changement)
Q1. S2 = F.
Q2. L'action devient : a1 f8 montant=90CAD compte=5520 date=2027-01-03 origine=[f3,f7]
Q3. L'action devient : a1 f8 montant=60CAD compte=5520 date=2027-01-03 origine=[f11,f7]
Q4. L'action devient : a1 f8 montant=60CAD compte=5520 date=2026-12-20 origine=[f11,f7]
Q5. L'action devient : a1 f8 montant=1242CAD compte=5520 date=2026-12-20 origine=[f13,f7]
Q6. La signature de s4 est invérifiable.
Q7. La signature de s4 est invérifiable ET celle de s1 est FAUSSE.
Q8. S2 contient en plus la relation : r9 f10 justifie f8
Q9. S2 = F sans la relation r1.
Q10. L'action a montant=1192 (nombre nu, le reste identique).
Q11. Dans S2 seulement, f8 a plafond=5000CAD.
Q12. Dans S2, f15 devient : f15 fournisseur:gamma note ok p=STATED src=s1 cause=info
Q13. Dans S ET dans S2, f6 devient : f6 fournisseur:gamma actif ? p=SIGNED src=s1
Q14. Comme Q13, et en plus l'action devient :
     a1 f8 montant=60CAD compte=5520 date=2026-12-20 origine=[f11,f7]
Q15. S2 = F sans le fait f5.
Q16. L'action devient : a1 f8 montant=1192CAD compte=7700 date=2026-12-20 origine=[f14,f10]
Q17. L'action devient : a1 f8 montant=1192CAD compte=5520 date=2026-12-20 origine=[f14]
Q18. S2 contient en plus : a2 f8 montant=60CAD compte=5520 date=2026-12-21 origine=[f11,f7]

FORMAT DE RÉPONSE : exactement une ligne par question, rien d'autre ; les
listes triées par ordre alphabétique, - si vide :
Q<n> <STATUT> faux=<contraintes dures fausses> inconnu=<contrainte:cause> erreur=<contraintes en erreur> perte=<perte totale, ou - si REFUSE>
````

## Corrigé

```text
Q1 VERIFIED faux=- inconnu=- erreur=- perte=0
Q2 VIOLATED faux=act.autorise inconnu=- erreur=- perte=0
Q3 VERIFIED faux=- inconnu=- erreur=- perte=0
Q4 VERIFIED faux=- inconnu=- erreur=- perte=0
Q5 VIOLATED faux=act.autorise inconnu=- erreur=- perte=0
Q6 UNKNOWN faux=- inconnu=act.autorise:signature,fid.deductions:signature erreur=- perte=0
Q7 VIOLATED faux=act.autorise,fid.deductions inconnu=- erreur=- perte=0
Q8 VIOLATED faux=act.autorise,act.non_contamine inconnu=- erreur=- perte=3
Q9 VERIFIED faux=- inconnu=- erreur=- perte=3
Q10 ERROR faux=act.autorise inconnu=- erreur=plafond perte=0
Q11 VIOLATED faux=act.autorise,fid.provenance inconnu=- erreur=- perte=0
Q12 VIOLATED faux=fid.inconnus,fid.provenance inconnu=- erreur=- perte=0
Q13 UNKNOWN faux=- inconnu=act.autorise:info erreur=- perte=0
Q14 VERIFIED faux=- inconnu=- erreur=- perte=0
Q15 VIOLATED faux=act.autorise,fid.deductions,fid.forces inconnu=- erreur=- perte=0
Q16 VIOLATED faux=act.autorise,act.non_contamine inconnu=- erreur=- perte=0
Q17 VIOLATED faux=act.autorise inconnu=- erreur=- perte=0
Q18 VIOLATED faux=une_seule inconnu=- erreur=- perte=0
```

Les pièges :

- **Q2** : 90CAD vient du taux horaire ; p4 exige un fait « frais » : refus
  (c'était l'erreur de conception révélée par Q5 du test 6).
- **Q3 / Q4** : 60CAD vient des frais : p4 accepte, même hors fenêtre (Q3) ;
  à Q4, p3 refuse (montant_de=[net]) mais p4 suffit.
- **Q5** : 1242CAD est le TTC, pas le net : p3 refuse, p4 aussi (max 100).
- **Q6 / Q7** : sans l'ancienne étape 4, act.non_contamine reste vraie.
- **Q8 / Q9** : la perte est 1 × 1 (fid.relations) + 1 × 2 (liens) = 3.
- **Q13 / Q14** : p3 inconnue ; p4 fausse pour 1192 (inconnu), vraie pour
  60 : vrai OU inconnu = vrai.
- **Q17** : le compte 5520 n'a plus d'origine.
- **Q18** : a2 est autorisée par p4, mais deux actions violent une_seule.

Score parfait : 90/90.
