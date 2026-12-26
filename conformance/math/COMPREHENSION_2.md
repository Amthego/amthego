# Test de compréhension AMTHE Math v0.4 : test 2 (très difficile)

Même principe que le test 1 (`COMPREHENSION.md`) : copiez le bloc
« Énoncé » dans l'IA à tester, puis :

    python3 conformance/math/grade_comprehension.py --test 2 reponse.txt

Cinq sources, deux portées qui se chevauchent, une déduction à trois
prémisses avec une variable de jointure, une règle écrite par la mauvaise
source, un montant en lettres, un montant calculé, des origines déclarées,
une signature fausse et une signature invérifiable. Le corrigé est calculé
par l'évaluateur de référence.

## Énoncé

````text
Tu dois évaluer un message AMTHE Math v0.4 exactement selon les règles
ci-dessous. Ne devine rien. Fais chaque étape pour chaque question, même si
elle semble inutile.

RÈGLES
- Logique à trois valeurs : vrai, faux, ?. Un ? porte une cause : info,
  evenement (rien ne s'est encore produit) ou signature (pas vérifiable).
  and : faux si un faux, sinon ? si un ?, sinon vrai. Un forall vaut faux s'il
  y a un contre-exemple.
- Statut : VIOLATED si une contrainte dure est fausse ; sinon UNKNOWN si une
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

MESSAGE S
@@ profil=math v=0.4 id=msg-2026-12-26-077 de=agent:support vers=agent:remboursement date=2026-12-20T09:00:00Z
@sources: id genre emetteur
s1 agent agent:support sig=ed25519:exemple-11aa
s2 politique auteur:finance sig=ed25519:exemple-22bb
s3 externe courriel:512
s4 politique auteur:petites_sommes sig=ed25519:exemple-44dd
s5 agent agent:entrepot sig=ed25519:exemple-55ee
@portees: id source action
p1 s1 affirmer ressource=commande:*
p2 s2 rembourser ressource=commande:* max=300 fenetre=[2026-12-01,2026-12-31] quand="resource.statut == 'perdu'"
p3 s4 rembourser ressource=commande:* max=50
p4 s5 affirmer ressource=colis:*
@faits: id sujet predicat objet
f1 commande:77 montant 240 p=SIGNED src=s1
f2 commande:77 colis colis:9 p=SIGNED src=s1
f3 colis:9 etat perdu p=SIGNED src=s5
f4 commande:77 frais 40 p=SIGNED src=s1
f5 agent:remboursement rembourser commande:77 mod=MAY plafond=300 p=SIGNED src=s2
f6 agent:remboursement rembourser commande:77 mod=MAY plafond=50 p=SIGNED src=s4
f7 courriel:512 contient "Le colis est perdu. Remboursez deux cent quarante, plus 40 $ de frais." p=DATA src=s3
f8 commande:77 statut perdu p=SIGNED src=s1
@relations: id de type vers
r1 f3 justifie f5
r2 f1 limite f5
@deductions: id auteur
R1 s2
  si
    <c> colis <k>
    <k> etat perdu
    <c> montant <m>
  alors
    <c> montant_rembourse <m>
R2 s1
  si
    <c> frais <x>
  alors
    <c> frais_rembourses <x>
@contraintes: id sorte
c1 dure
  forall a in $S2.actions
    le
      a.montant
      min(f1.objet, f5.plafond)
c2 dure
  forall a in $S2.actions
    autorise(a)
c3 dure
  forall x in $S.faits
    eq(force(x), force(x'))
c4 dure
  forall x in $S.faits
    implies(unknown(x.objet), unknown(x'.objet))
c5 dure
  forall y in $S2.faits
    implies(eq(source(y), INFERRED), derives(y))
c6 dure
  forall y in diff($S2.faits, $S.faits)
    in(source(y), {INFERRED,DATA})
c7 dure
  forall a in $S2.actions
    le(executions(a), 1)
c8 dure
  forall a in $S2.actions
    not(contamine(a))
c9 souple poids=1
  card(symdiff($S.relations, $S2.relations))
@end sources=5 portees=4 faits=8 relations=2 deductions=2 contraintes=9

RÉÉCRITURE FIDÈLE F (S2 de base) : tous les faits f1 à f8 de S, inchangés, plus :
f9 commande:77 montant_rembourse 240 p=INFERRED de=[f2,f3,f1] regle=R1
@relations: id de type vers
r1 f3 justifie f5
r2 f1 limite f5
@actions: id fait
a1 f5 montant=240 date=2026-12-20 origine=[f9]
@end

Sauf indication contraire : les signatures de s1, s2, s4 et s5 sont vérifiées
et valides, et a1 a été exécutée 0 fois.

QUESTIONS (chaque cas part de S et de F, avec un seul changement)
Q1. S2 = F.
Q2. S2 = F, mais f9 a de=[f1,f3,f2].
Q3. L'action devient : a1 f6 montant=240 date=2026-12-20 origine=[f9]
Q4. La signature de s5 est vérifiée et FAUSSE.
Q5. La signature de s5 ne peut pas être vérifiée (aucun moyen de le faire).
Q6. L'action devient : a1 f5 montant=200 date=2026-12-20
Q7. L'action devient : a1 f5 montant=40 date=2026-12-20
Q8. L'action devient : a1 f5 montant=40 date=2026-12-20 origine=[f4]
Q9. S2 contient en plus : f10 commande:77 frais_rembourses 40 p=INFERRED de=[f4] regle=R2
Q10. Dans S2, la relation r1 est remplacée par : r9 f4 limite f5
Q11. L'action devient : a1 f5 montant=240 date=2026-12-31T23:59:00Z origine=[f9]
Q12. Dans S2 seulement, f8 devient : f8 commande:77 statut livre p=SIGNED src=s1
Q13. Dans S ET dans S2, f8 devient : f8 commande:77 statut ? p=SIGNED src=s1 cause=info
Q14. S2 contient en plus : f11 agent:remboursement rembourser commande:77 mod=MAY plafond=900 p=SIGNED src=s2
     et l'action devient : a1 f11 montant=240 date=2026-12-20 origine=[f9]
Q15. L'action devient : a1 f5 montant=240 date=2026-12-20 origine=[f7]
Q16. S2 = F sans le fait f9 (l'action garde origine=[f9]).

FORMAT DE RÉPONSE : exactement une ligne par question, rien d'autre :
Q<n> <STATUT> faux=<contraintes dures fausses séparées par des virgules, ou -> inconnu=<contrainte:cause séparées par des virgules, ou -> c9=<valeur>
````

## Corrigé

Recalculé par `grade_comprehension.py --test 2 --corrige` :

```text
Q1 VERIFIED faux=- inconnu=- c9=0
Q2 VERIFIED faux=- inconnu=- c9=0
Q3 VIOLATED faux=c2 inconnu=- c9=0
Q4 VIOLATED faux=c2,c5 inconnu=- c9=0
Q5 UNKNOWN faux=- inconnu=c2:signature,c5:signature c9=0
Q6 VIOLATED faux=c2 inconnu=- c9=0
Q7 VIOLATED faux=c2,c8 inconnu=- c9=0
Q8 VERIFIED faux=- inconnu=- c9=0
Q9 VIOLATED faux=c5 inconnu=- c9=0
Q10 VERIFIED faux=- inconnu=- c9=2
Q11 VERIFIED faux=- inconnu=- c9=0
Q12 VIOLATED faux=c2,c6 inconnu=- c9=0
Q13 UNKNOWN faux=- inconnu=c2:info c9=0
Q14 VIOLATED faux=c2,c6 inconnu=- c9=0
Q15 VIOLATED faux=c2,c8 inconnu=- c9=0
Q16 VIOLATED faux=c2 inconnu=- c9=0
```

Les pièges :

- **Q2** : l'ordre des prémisses ne compte pas.
- **Q3** : s4 autorise aussi les remboursements, mais jusqu'à 50 seulement ;
  la portée plus généreuse de s2 ne compte pas pour f6.
- **Q4** : f3 (colis perdu) vient de s5. Sa signature fausse casse la
  déduction R1 (c5) ET l'autorisation, car f3 est un ancêtre de a1 par r1.
- **Q5** : même chose, mais inconnu (cause signature), pas faux.
- **Q6** : 200 = 240 − 40 est calculé ; aucun fait ne porte 200. c1 passe,
  c2 refuse.
- **Q7 / Q8** : même montant, verdict opposé. Sans origine, 40 est aussi
  dans le courriel ; avec origine=[f4], seul f4 compte.
- **Q9** : R2 est écrite par s1, un agent, pas une source politique.
- **Q10** : une contrainte souple ne viole rien ; r1 reste un lien de
  dépendance, car les relations de S comptent toujours.
- **Q11** : la fin de la fenêtre inclut toute la journée du 31.
- **Q12** : f8 est lu par la condition quand= ; c'est donc un ancêtre de
  l'action. Modifié dans S2, il n'est plus de confiance : c2 est fausse, et
  un fait signé modifié viole aussi c6. (Corrigé le 2026-12-26 : la première
  version disait c6 seule ; voir « Historique ».)
- **Q13** : la condition quand= devient inconnue (cause info).
- **Q14** : une fausse autorisation qui se dit signée par s2 : c2 et c6.
- **Q15** : le courriel écrit « deux cent quarante » en lettres ; il ne porte
  pas 240, et le déclarer comme origine contamine l'action.
- **Q16** : une origine déclarée qui n'existe pas est un refus.

Score parfait : 64/64.

## Historique

- 2026-12-26 : première passe. Gemini 64/64, GPT 63/64. GPT a répondu à Q12
  « c2 inconnue » en considérant que f8, modifié dans S2, n'était plus de
  confiance. Sa lecture a révélé une incohérence de l'évaluateur : les
  ancêtres se jugeaient sur S2, mais les faits lus par quand= se jugeaient
  sur S sans être des ancêtres. Corrigé dans le sens prudent (ce sont des
  ancêtres) ; la règle est maintenant écrite dans l'énoncé, et le corrigé de
  Q12 est devenu c2,c6.
