# Une IA lit-elle un arbre Amthe aussi bien que du JSON ?

*A reading test for any large language model, without an API key: forty questions (in French) about the same document, once as
an Amthe tree and once as JSON, and a grader.*

Deux fichiers : mêmes données, mêmes quarante questions. Seule l'écriture change, donc une différence entre les deux notes
vient du format.

| Fichier | Données | Taille |
|---|---|---|
| `columns.txt` | arbre Amthe v2, niveau `columns`, avec sa consigne d'une phrase | environ 4 800 caractères |
| `json.txt` | JSON compact : le témoin | environ 7 900 caractères |

1. Ouvrir une conversation **neuve** avec l'IA à tester (Gemini, GPT, Claude, Mistral…), sans outil ni recherche.
2. Coller tout `columns.txt`. Copier la réponse telle quelle dans un fichier, par exemple `gemini-amthe.txt`.
3. Dans une **autre** conversation neuve, faire pareil avec `json.txt` : `gemini-json.txt`.
4. Noter : `python3 scripts/tree_v2_bench/ia.py noter gemini-amthe.txt gemini-json.txt`.

Les questions portent sur ce qui peut dérouter : une valeur écrite une seule fois pour toutes les lignes, un texte avec `{id}` ou
`{^id}` à compléter, une ligne fille et son parent, compter, additionner, et distinguer `null`, absent et inconnu.

Quarante questions sur un seul document ne font pas une mesure fine : un écart d'une ou deux réponses ne veut rien dire.
Aucun résultat n'est publié ici tant qu'aucune réponse n'a été reçue.
