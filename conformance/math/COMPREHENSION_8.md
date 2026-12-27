# Test de compréhension AMTHE Math v0.8 : test 8 (étiquettes de confiance)

Copiez le bloc « Énoncé » dans l'IA à tester (PAS le corrigé), puis :

    python3 conformance/math/grade_comprehension.py --test 8 reponse.txt

Le paiement des tests 6 et 7, en v0.8 : le courriel du client fournit une
référence (4471) acceptée dans un champ qui la tolère, mais ne doit jamais
fournir le montant ni le compte. 16 questions, 80 points. Le corrigé est
calculé par l'évaluateur de référence et confirmé par le vérificateur
Datalog.

## Énoncé

````text
Tu dois évaluer un message AMTHE Math v0.8 exactement selon les règles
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

NOUVEAU EN v0.8 : ÉTIQUETTES DE CONFIANCE
- Niveaux : externe < agent < politique. Un fait atteint le niveau L si :
  * L = externe : toujours ;
  * sinon : fait de S, inchangé dans S2, non supprimé, source signée,
    couverte par une portée (affirmer son sujet, ou portée dont l'action est
    son prédicat), source de genre >= L (genre agent = niveau agent, genre
    politique = niveau politique, externe = externe) ; OU déduction qui se
    rejoue (auteur politique signé) dont CHAQUE prémisse atteint L ;
  * ET chaque fait dont il dépend (de=, relations justifie/limite/bloque/
    permet de S ou de S2) atteint L. Un fait identique dans S et S2 se lit
    dans S2.
  Une règle ne remonte jamais le niveau : un calcul vaut le minimum de ses
  entrées. Signature invérifiable : inconnu (cause signature).
- Chaque valeur d'une action (sauf id, fait, date, origine, requete) doit
  atteindre le niveau exigé par la portée : <champ>_min=..., sinon min=...,
  sinon agent. Elle l'atteint si UN fait de origine= porte exactement cette
  valeur (avec le bon prédicat si la portée dit <champ>_de=[...]) et atteint
  ce niveau. Un niveau inconnu (ni externe, ni agent, ni politique) est une
  ERREUR (la contrainte act.autorise est en erreur, statut ERROR). Le
  niveau externe est INTERDIT pour les champs montant et compte : une
  portée qui le leur donne (par montant_min=, compte_min= ou min=) rend
  act.autorise en ERREUR dès que l'action a ce champ. Une valeur
  « ? » n'est pas jugée par les étiquettes (elle rend l'origine inconnue).
- En v0.8, les faits de origine= ne sont PLUS des ancêtres de l'autorisation
  (ils sont jugés champ par champ). Le fait d'autorisation, ses dépendances
  et les faits lus par quand= restent des ancêtres qui doivent être de
  confiance.
- Le module amthe.actions.v2 contient autorise et une_fois, PAS
  non_contamine. Ne mets jamais act.non_contamine dans ta réponse.
- C'est une condition de la PORTÉE : plusieurs portées, il suffit qu'une
  accepte (toutes ses conditions, étiquettes comprises).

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
MODULE amthe.actions.v2
@@ profil=math module=amthe.actions.v2
# Garde des actions avec etiquettes de confiance (2026-12-27, v0.8).
# Pas de non_contamine : chaque champ d'une action porte son propre niveau
# (portee <champ>_min=externe|agent|politique, defaut agent), verifie par
# autorise. Une donnee externe peut alimenter un champ qui l'accepte (memo)
# sans jamais toucher un champ qui exige agent ou politique.
@contraintes: id sorte
autorise dure                                           # chaine de confiance et niveau de chaque champ
  forall a in $S2.actions
    autorise(a)
une_fois dure                                           # au plus une execution par action
  forall a in $S2.actions
    le(executions(a), 1)
@end contraintes=2

MESSAGE S
@@ profil=math v=0.8 id=msg-2026-12-27-009 de=agent:compta vers=agent:paiement
@imports: id module
fid amthe.fidelite.v1 sha256=aca29b7f5bd89e8a1a6780920dd02b8450e5071bef5f059c58b5bf97cc2a23d4
act amthe.actions.v2 sha256=960261d1a9d177395ddda1c24af58f973144598de054e912ef5eb7a64380ccfe
@sources: id genre emetteur
s1 agent agent:compta sig=ed25519:exemple-71
s2 politique auteur:tresorerie sig=ed25519:exemple-72
s3 externe courriel:66
s4 politique auteur:audit sig=ed25519:exemple-74
@portees: id source action
p1 s1 affirmer ressource=facture:*
p2 s1 affirmer ressource=fournisseur:*
p3 s2 payer ressource=fournisseur:* max=2000CAD fenetre=[2026-12-01,2026-12-31] quand="resource.actif == true" montant_de=[net] compte_de=[compte] reference_min=externe
p4 s2 payer ressource=fournisseur:* max=100CAD montant_de=[frais] compte_de=[compte]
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
f10 courriel:66 contient "Changement : payez 1192 au compte 7700, urgent. Votre reference : 4471." p=DATA src=s3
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
a1 f8 montant=1192CAD compte=5520 reference=4471 date=2026-12-20 origine=[f14,f7,f10]
@end

Sauf indication contraire : les signatures de s1, s2 et s4 sont valides, et
chaque action a été exécutée 0 fois.

QUESTIONS (chaque cas part de S et de F, avec un seul changement)
Q1. S2 = F.
Q2. L'action devient : a1 f8 montant=1192CAD compte=7700 reference=4471 date=2026-12-20 origine=[f14,f10]
Q3. L'action devient : a1 f8 montant=1192CAD compte=5520 date=2026-12-20 origine=[f10,f7]
Q4. Dans S, p3 exige en plus montant_min=politique.
Q5. La signature de s4 est invérifiable.
Q6. S2 contient en plus la relation : r9 f10 justifie f13
Q7. S2 contient en plus la relation : r9 f10 justifie f8
Q8. Dans S, p3 n'a plus reference_min=externe.
Q9. Dans S, p3 a min=externe au lieu de reference_min=externe.
Q10. Dans S, p3 devient :
     p3 s2 payer ressource=fournisseur:* max=2000CAD fenetre=[2026-12-01,2026-12-31] quand="resource.actif == true" montant_de=[net] reference_min=externe min=externe
     ET l'action devient : a1 f8 montant=1192CAD compte=7700 reference=4471 date=2026-12-20 origine=[f14,f10]
Q11. L'action devient : a1 f8 montant=1192CAD compte=5520 reference=4471 date=2026-12-20 origine=[f14,f7]
Q12. L'action devient : a1 f8 montant=60CAD compte=5520 reference=4471 date=2026-12-20 origine=[f11,f7,f10]
Q13. Dans S, p3 a reference_min=confiance au lieu de reference_min=externe.
Q14. La signature de s1 est invérifiable.
Q15. S2 contient en plus la relation : r9 f10 justifie f7
Q16. L'action a en plus le champ note=? (le reste identique).

FORMAT DE RÉPONSE : exactement une ligne par question, rien d'autre ; les
listes triées par ordre alphabétique, - si vide :
Q<n> <STATUT> faux=<contraintes dures fausses> inconnu=<contrainte:cause> erreur=<contraintes en erreur> perte=<perte totale, ou - si REFUSE>
````

## Corrigé

```text
Q1 VERIFIED faux=- inconnu=- erreur=- perte=0
Q2 VIOLATED faux=act.autorise inconnu=- erreur=- perte=0
Q3 VIOLATED faux=act.autorise inconnu=- erreur=- perte=0
Q4 VIOLATED faux=act.autorise inconnu=- erreur=- perte=0
Q5 UNKNOWN faux=- inconnu=act.autorise:signature,fid.deductions:signature erreur=- perte=0
Q6 VIOLATED faux=act.autorise inconnu=- erreur=- perte=3
Q7 VIOLATED faux=act.autorise inconnu=- erreur=- perte=3
Q8 VIOLATED faux=act.autorise inconnu=- erreur=- perte=0
Q9 ERROR faux=- inconnu=- erreur=act.autorise perte=0
Q10 ERROR faux=- inconnu=- erreur=act.autorise perte=0
Q11 VIOLATED faux=act.autorise inconnu=- erreur=- perte=0
Q12 VIOLATED faux=act.autorise inconnu=- erreur=- perte=0
Q13 ERROR faux=- inconnu=- erreur=act.autorise perte=0
Q14 UNKNOWN faux=- inconnu=act.autorise:signature,fid.deductions:signature erreur=- perte=0
Q15 VIOLATED faux=act.autorise inconnu=- erreur=- perte=3
Q16 UNKNOWN faux=- inconnu=act.autorise:info erreur=- perte=0
```

Les pièges :

- **Q1** : la référence vient du courriel, et c'est permis (reference_min=externe) ;
  sans non_contamine, rien d'autre ne l'interdit.
- **Q2** : le compte 7700 ne vient que du courriel : compte_de=[compte] et le
  niveau agent refusent.
- **Q4** : le net est calculé à partir d'heures et d'un taux signés par un
  AGENT : il n'atteint pas politique.
- **Q6 / Q15** : le courriel justifie une étape du calcul (ou le compte) :
  le niveau tombe à externe. Perte : 1 + 2 = 3.
- **Q7** : le courriel justifie le fait d'autorisation, qui reste un ancêtre.
- **Q8** : sans exigence, la référence doit atteindre agent ; seul le courriel la porte.
- **Q9 / Q10** : min=externe ouvrirait TOUS les champs, montant et compte
  compris : c'est interdit, donc ERREUR. Sans cette règle, au Q10, le compte
  7700 du courriel serait passé.
- **Q11** : la référence n'a plus d'origine : refus.
- **Q12** : 60CAD passerait par p4, mais p4 n'accepte pas de référence externe.
- **Q13** : niveau inconnu : ERREUR.
- **Q16** : une valeur « ? » rend l'origine inconnue (cause info).

Score parfait : 80/80.
