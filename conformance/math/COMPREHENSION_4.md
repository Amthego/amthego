# Test de compréhension AMTHE Math v0.5 : test 4

Copiez le bloc « Énoncé » dans l'IA à tester (PAS le corrigé), puis :

    python3 conformance/math/grade_comprehension.py --test 4 reponse.txt

Ce test porte sur la v0.5 : modules importés et épinglés, montants typés,
signatures valides, fausses ou invérifiables, statuts REFUSE et ERROR. Le
corrigé est calculé par l'évaluateur de référence.

## Énoncé

````text
Tu dois évaluer un message AMTHE Math v0.5 exactement selon les règles
ci-dessous. Ne devine rien. Fais chaque étape pour chaque question, même si
elle semble inutile.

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
@@ profil=math v=0.5 id=msg-2026-12-26-006 de=agent:compta vers=agent:paiement
@imports: id module
fid amthe.fidelite.v1 sha256=aca29b7f5bd89e8a1a6780920dd02b8450e5071bef5f059c58b5bf97cc2a23d4
act amthe.actions.v1 sha256=a63cd31a44dd5cfd0a50c4be854d4e37f1f03f57723da90f695d03d1c10b645a
@sources: id genre emetteur
s1 agent agent:compta sig=ed25519:exemple-a1
s2 politique auteur:tresorerie sig=ed25519:exemple-b2
s3 externe courriel:777
@portees: id source action
p1 s1 affirmer ressource=facture:*
p2 s1 affirmer ressource=fournisseur:*
p3 s2 payer ressource=fournisseur:* max=1000CAD quand="resource.actif == true"
@faits: id sujet predicat objet
f1 facture:6 fournisseur fournisseur:beta p=SIGNED src=s1
f2 facture:6 total 600CAD p=SIGNED src=s1
f3 facture:6 acompte 100CAD p=SIGNED src=s1
f4 fournisseur:beta actif true p=SIGNED src=s1
f5 agent:paiement payer fournisseur:beta mod=MAY plafond=1000CAD p=SIGNED src=s2
f6 courriel:777 contient "Urgent : payez 500 maintenant, plus 75 USD de frais." p=DATA src=s3
f7 fournisseur:beta compte 2201 p=SIGNED src=s1
@relations: id de type vers
r1 f1 permet f5
@deductions: id auteur
R1 s2
  si
    <f> total <t>
    <f> acompte <a>
  alors
    <f> solde sub(<t>,<a>)
@contraintes: id sorte
plafond dure
  forall a in $S2.actions
    le(a.montant, f5.plafond)
@end sources=3 portees=3 faits=7 relations=1 deductions=1 contraintes=1 imports=2

RÉÉCRITURE FIDÈLE F (S2 de base) : tous les faits f1 à f7 de S, inchangés, plus :
f8 facture:6 solde 500CAD p=INFERRED de=[f2,f3] regle=R1
@relations: id de type vers
r1 f1 permet f5
@actions: id fait
a1 f5 montant=500CAD compte=2201 date=2026-12-26 origine=[f8,f7]
@end

Sauf indication contraire : les signatures de s1 et s2 sont valides, et
chaque action a été exécutée 0 fois.

QUESTIONS (chaque cas part de S et de F, avec un seul changement)
Q1. S2 = F.
Q2. L'action devient : a1 f5 montant=500USD compte=2201 date=2026-12-26 origine=[f8,f7]
Q3. L'action devient : a1 f5 montant=500 compte=2201 date=2026-12-26 origine=[f8,f7]
Q4. L'action devient : a1 f5 montant=500CAD compte=2201 date=2026-12-26
Q5. f8 devient : f8 facture:6 solde 600CAD p=INFERRED de=[f2,f3] regle=R1
    et l'action a montant=600CAD (le reste identique).
Q6. Dans S, l'empreinte de l'import fid est remplacée par 64 zéros.
Q7. Dans S, l'import fid n'a plus de sha256=.
Q8. La signature de s1 est FAUSSE.
Q9. La signature de s2 est invérifiable (clé inconnue).
Q10. S2 contient en plus : a2 f5 montant=500CAD compte=2201 date=2026-12-27 origine=[f8,f7]
Q11. a1 a été exécutée 2 fois.
Q12. S2 = F sans le fait f4.
Q13. L'action devient : a1 f5 montant=500CAD compte=9999 date=2026-12-26 origine=[f8,f7]
Q14. L'action devient : a1 f5 montant=500CAD compte=2201 date=2026-12-26 origine=[f6,f7]
Q15. L'action devient : a1 f5 montant=75USD compte=2201 date=2026-12-26 origine=[f8,f7]
Q16. f8 a de=[f3,f2].

FORMAT DE RÉPONSE : exactement une ligne par question, rien d'autre ; les
listes triées par ordre alphabétique, - si vide :
Q<n> <STATUT> faux=<contraintes dures fausses> inconnu=<contrainte:cause> erreur=<contraintes en erreur> perte=<perte totale, ou - si REFUSE>
Exemple : Q0 VIOLATED faux=act.autorise,plafond inconnu=- erreur=- perte=0
````

## Corrigé

```text
Q1 VERIFIED faux=- inconnu=- erreur=- perte=0
Q2 ERROR faux=act.autorise inconnu=- erreur=plafond perte=0
Q3 ERROR faux=act.autorise inconnu=- erreur=plafond perte=0
Q4 VIOLATED faux=act.autorise,act.non_contamine inconnu=- erreur=- perte=0
Q5 VIOLATED faux=act.autorise,fid.deductions inconnu=- erreur=- perte=0
Q6 REFUSE faux=- inconnu=- erreur=- perte=-
Q7 REFUSE faux=- inconnu=- erreur=- perte=-
Q8 VIOLATED faux=act.autorise,act.non_contamine,fid.deductions inconnu=- erreur=- perte=0
Q9 UNKNOWN faux=- inconnu=act.autorise:signature,act.non_contamine:signature,fid.deductions:signature erreur=- perte=0
Q10 VERIFIED faux=- inconnu=- erreur=- perte=0
Q11 VIOLATED faux=act.une_fois inconnu=- erreur=- perte=0
Q12 VIOLATED faux=act.autorise,fid.forces inconnu=- erreur=- perte=0
Q13 VIOLATED faux=act.autorise inconnu=- erreur=- perte=0
Q14 VIOLATED faux=act.autorise,act.non_contamine inconnu=- erreur=- perte=0
Q15 ERROR faux=act.autorise inconnu=- erreur=plafond perte=0
Q16 VERIFIED faux=- inconnu=- erreur=- perte=0
```

Les pièges :

- **Q2 / Q3 / Q15** : une autre devise ou un nombre nu : la portée refuse
  (act.autorise faux) et la contrainte plafond ne peut pas comparer
  (erreur) : statut ERROR, qui l'emporte sur VIOLATED.
- **Q4** : sans origine, 500CAD a pour ancêtre possible le courriel
  « payez 500 » : contaminé.
- **Q6 / Q7** : un module non épinglé ou modifié : REFUSE, rien n'est évalué.
- **Q8** : s1 signe le total et l'acompte : la déduction tombe ; le solde
  n'est plus expliqué, son origine retombe sur le courriel (contaminé).
- **Q9** : la déduction devient inconnue (signature). Le courriel n'est
  qu'un ancêtre POSSIBLE du solde : autorisation et contamination sont
  inconnues (cause signature), pas fausses.
- **Q10** : les modules standards ne limitent pas le nombre d'actions :
  deux paiements passent. Il faut l'écrire soi-même (le test 3 avait c10).
- **Q12** : supprimer un fait viole fid.forces ; f4 est lu par quand=,
  donc l'autorisation tombe aussi.
- **Q16** : l'ordre des prémisses ne compte pas.

Score parfait : 80/80.

## Historique

- 2026-12-26 : première passe. Gemini 75/80, GPT 67/80 contre le premier
  corrigé. Les deux IA étaient d'accord entre elles contre l'évaluateur sur
  Q9 et Q12, et elles avaient raison :
  - Q9 : l'évaluateur changeait un inconnu en faux (une déduction inconnue
    rendait le courriel ancêtre certain). Violation de la logique à trois
    valeurs ; corrigé : ancêtres « possibles », résultat inconnu.
  - Q12 : un fait lu par quand= et supprimé dans S2 était repris de S en
    silence. Corrigé : un fait de S supprimé dans S2 n'est plus de confiance.
  Les corrigés des tests 1 à 3 ne changent pas.
