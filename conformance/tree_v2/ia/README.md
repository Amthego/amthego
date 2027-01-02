# Une IA lit-elle un arbre Amthe aussi bien que du JSON ?

*Two reading tests for any large language model, without an API key: questions (in French) about the same document, once as an
Amthe tree and once as JSON, and a grader. Answers received so far are in `reponses/`, scores in the
[measures](../../../docs/BENCHMARK_ARBRE_V2.md#grands-modèles).*

Deux tests. Dans chacun, mêmes données et mêmes questions ; seule l'écriture change, donc une différence entre les deux notes
vient du format.

| Test | Arbre Amthe v2, niveau `columns`, avec sa consigne | JSON compact : le témoin |
|---|---|---|
| 40 questions | `columns.txt`, environ 4 900 caractères | `json.txt`, environ 7 900 |
| 60 questions, plus dures | `dur_columns.txt`, environ 7 800 | `dur_json.txt`, environ 14 200 |

1. Ouvrir une conversation **neuve et temporaire** avec l'IA à tester (Gemini, GPT, Claude, Mistral…), sans outil ni recherche :
   une conversation ordinaire peut se souvenir des réponses d'avant.
2. Coller tout `columns.txt`. Copier la réponse telle quelle dans un fichier : `reponses/claude_columns.txt`, par exemple.
3. S'il y a des erreurs, dans une **autre** conversation neuve, faire pareil avec `json.txt` : viennent-elles du format ?
4. Noter : `python3 scripts/tree_v2_bench/ia.py noter reponses/claude_columns.txt reponses/claude_json.txt` ; pour le test dur,
   `ia.py noter dur …`.

Les questions portent sur ce qui peut dérouter : une valeur écrite une seule fois pour toutes les lignes, un texte avec `{id}` ou
`{^id}` à compléter, une ligne fille et son parent, compter, additionner, et distinguer `null`, absent et inconnu. Le test dur
ajoute des tables de onze champs, des liens d'une table à l'autre, et un texte `"0033"` à ne pas prendre pour un nombre.

Un sans-faute à 40 questions ne prouve qu'environ 91 % de bonnes réponses (intervalle à 95 %) ; aux deux tests, 96 %.

## Et dans l'autre sens ?

`ecrit_par_gemini.txt` est un document que Gemini a écrit dans ce format, reçu le 2 janvier 2027. Huit tables, deux niveaux, des
inconnus avec leur cause, des unités communes et des comptes à la fin : tout est juste, sauf deux cases qui contiennent une espace
sans guillemets (`le(valeur, 85)`). Le lecteur le refuse, à la bonne ligne ; avec les guillemets, il le lit en entier. Les deux
versions font partie des [vecteurs](../README.md).

Un deuxième document, un audit du format reçu le même jour, n'avait qu'une faute, sa dernière ligne : `@question_finale="…"`. Un
en-tête n'a pas de valeur ; écrite en haut, `@ question_finale="…"`, elle est acceptée. Deux textes : un bon signe, pas une mesure.
