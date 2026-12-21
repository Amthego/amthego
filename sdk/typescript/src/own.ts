// « __proto__ » est une cle comme une autre (2026-12-21). En JavaScript,
// o["__proto__"] = v change le prototype de o au lieu de creer un champ : la
// valeur etait perdue a la relecture (jamais le prototype commun). Toute cle
// venue d'un texte ou d'un message passe par put ; own la relit.

/** o[k] = v, sans jamais toucher au prototype. */
export function put<T>(o: Record<string, T>, k: string, v: T): void {
  if (k === "__proto__") Object.defineProperty(o, k, { value: v, writable: true, enumerable: true, configurable: true });
  else o[k] = v;
}

/** o[k] si c'est un champ de o lui-meme, sinon undefined (jamais un champ herite). */
export function own<T>(o: Record<string, T>, k: string): T | undefined {
  return Object.prototype.hasOwnProperty.call(o, k) ? o[k] : undefined;
}
