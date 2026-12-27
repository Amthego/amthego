/-
  formal/AmtheMath.lean -- modele des etiquettes de confiance d'AMTHE Math
  (v0.8) et ses theoremes (2026-12-27).

  Verifie par le noyau de Lean 4 (sans Mathlib) dans la CI :
  `.github/workflows/formal.yml` lance `lean formal/AmtheMath.lean`.
  Le meme fichier est un executable (`lean --run formal/AmtheMath.lean`) :
  il lit un graphe de faits sur l'entree standard et ecrit le niveau de
  chaque fait ; `formal/test_formal_math.py` compare ces niveaux a ceux des
  deux verificateurs (amthe_math.py et amthe_math_datalog.py).

  Ce que le modele represente : un message deja reduit a un graphe de faits.
  Chaque fait dit s'il est supprime dans S2, externe (DATA ou source
  externe), dans S inchange, couvert par une portee, le genre de sa source,
  s'il est une deduction qui se rejoue, ses premisses et ses dependances
  (de=, relations). Les signatures sont une fonction `sig : source -> Tri` a
  part, pour pouvoir parler de ce qui arrive quand on en apprend plus.

  La definition de `meets` suit une a une les regles `own_*` / `meets_*` du
  verificateur Datalog. Le point fixe est remplace par un carburant (fuel) :
  avec fuel >= nombre de faits, c'est le meme resultat (un cycle n'est jamais
  prouve, comme le plus petit point fixe).
-/

namespace AmtheMath

/-! ## Logique a trois valeurs (Kleene) -/

inductive Tri where
  | t | f | u
  deriving DecidableEq, Repr

def Tri.and : Tri → Tri → Tri
  | .f, _ => .f
  | .t, b => b
  | .u, .f => .f
  | .u, _ => .u

def Tri.or : Tri → Tri → Tri
  | .t, _ => .t
  | .f, b => b
  | .u, .t => .t
  | .u, _ => .u

/-- `x` se precise en `y` : `x` etait inconnu, ou vaut deja `y`. -/
def Tri.refines : Tri → Tri → Bool
  | .u, _ => true
  | .t, .t => true
  | .f, .f => true
  | _, _ => false

theorem Tri.and_eq_t (a b : Tri) : a.and b = .t ↔ a = .t ∧ b = .t := by
  cases a <;> cases b <;> decide

theorem Tri.or_eq_t (a b : Tri) : a.or b = .t ↔ a = .t ∨ b = .t := by
  cases a <;> cases b <;> decide

theorem Tri.and_mono (a a' b b' : Tri) :
    a.refines a' = true → b.refines b' = true → (a.and b).refines (a'.and b') = true := by
  cases a <;> cases a' <;> cases b <;> cases b' <;> decide

theorem Tri.refines_t (a : Tri) : Tri.refines .t a = true → a = .t := by
  cases a <;> decide

theorem Tri.refines_f (a : Tri) : Tri.refines .f a = true → a = .f := by
  cases a <;> decide

/-- Et de toute une liste (vrai si vide). -/
def allT : List Tri → Tri
  | [] => .t
  | x :: xs => x.and (allT xs)

/-- Ou de toute une liste (faux si vide). -/
def anyT : List Tri → Tri
  | [] => .f
  | x :: xs => x.or (anyT xs)

theorem allT_eq_t (xs : List Tri) : allT xs = .t ↔ ∀ x, x ∈ xs → x = .t := by
  induction xs with
  | nil => simp [allT]
  | cons y ys ih =>
    simp only [allT, Tri.and_eq_t, ih, List.mem_cons]
    constructor
    · intro ⟨h1, h2⟩ x hx
      cases hx with
      | inl h => exact h ▸ h1
      | inr h => exact h2 x h
    · intro h
      exact ⟨h y (Or.inl rfl), fun x hx => h x (Or.inr hx)⟩

theorem anyT_eq_t (xs : List Tri) : anyT xs = .t → ∃ x, x ∈ xs ∧ x = .t := by
  induction xs with
  | nil => simp [anyT]
  | cons y ys ih =>
    intro h
    simp only [anyT, Tri.or_eq_t] at h
    cases h with
    | inl h => exact ⟨y, List.mem_cons_self y ys, h⟩
    | inr h =>
      have ⟨x, hx, hxt⟩ := ih h
      exact ⟨x, List.mem_cons_of_mem y hx, hxt⟩

theorem allT_map_refines {α : Type} (xs : List α) (f g : α → Tri)
    (h : ∀ x, x ∈ xs → (f x).refines (g x) = true) :
    (allT (xs.map f)).refines (allT (xs.map g)) = true := by
  induction xs with
  | nil => rfl
  | cons y ys ih =>
    simp only [List.map, allT]
    apply Tri.and_mono
    · exact h y (List.mem_cons_self y ys)
    · exact ih (fun x hx => h x (List.mem_cons_of_mem y hx))

theorem allT_map_imp {α : Type} (xs : List α) (f g : α → Tri)
    (h : ∀ x, x ∈ xs → f x = .t → g x = .t) :
    allT (xs.map f) = .t → allT (xs.map g) = .t := by
  intro hf
  rw [allT_eq_t] at hf ⊢
  intro y hy
  have ⟨x, hx, hxy⟩ := List.mem_map.mp hy
  rw [← hxy]
  exact h x hx (hf (f x) (List.mem_map.mpr ⟨x, hx, rfl⟩))

/-! ## Niveaux d'integrite -/

inductive Level where
  | externe | agent | politique
  deriving DecidableEq, Repr

def Level.rank : Level → Nat
  | .externe => 0
  | .agent => 1
  | .politique => 2

/-! ## Faits et niveau atteint -/

structure Node where
  deleted : Bool
  external : Bool
  insu : Bool          -- fait de S, inchange (ou version S)
  hasSrc : Bool        -- sa source existe dans S
  covered : Bool       -- une portee de sa source le couvre
  genre : Level        -- genre de sa source
  src : Nat            -- sa source (pour la signature)
  inferred : Bool
  replay : Bool        -- deduction : regle, auteur politique, conclusion recalculee
  author : Nat         -- auteur de la regle (pour la signature)
  prem : List Nat      -- premisses
  edges : List Nat     -- dependances : de= et relations
  deriving Repr

abbrev Graph := List Node

def Graph.node (g : Graph) (i : Nat) : Option Node := g.get? i

/-- Partie propre d'un fait au niveau L : sa source (fait de S) ou sa regle
    et ses premisses (deduction). `rec` donne le niveau des autres faits. -/
def ownPart (sig : Nat → Tri) (L : Level) (rec : Nat → Tri) (n : Node) : Tri :=
  if n.inferred then
    (if n.replay then (sig n.author).and (allT (n.prem.map rec)) else .f)
  else
    (if n.insu && n.hasSrc && n.covered && decide (n.genre.rank ≥ L.rank) then sig n.src else .f)

/-- Un pas : le fait existe, n'est ni supprime ni externe, sa partie propre
    et chacune de ses dependances atteignent L. -/
def step (g : Graph) (sig : Nat → Tri) (i : Nat) (L : Level) (rec : Nat → Tri) : Tri :=
  match g.node i with
  | none => .f
  | some n =>
    if n.deleted || n.external then .f
    else (ownPart sig L rec n).and (allT (n.edges.map rec))

/-- Niveau atteint : `meets g sig fuel i L`. Regles `own_*` / `meets_*` du
    verificateur Datalog, avec un carburant au lieu du point fixe. -/
def meets (g : Graph) (sig : Nat → Tri) : Nat → Nat → Level → Tri
  | _, _, .externe => .t
  | 0, _, .agent => .f
  | 0, _, .politique => .f
  | fuel + 1, i, .agent => step g sig i .agent (fun j => meets g sig fuel j .agent)
  | fuel + 1, i, .politique => step g sig i .politique (fun j => meets g sig fuel j .politique)

/-! ### Lemmes de deroulement -/

theorem Tri.refines_refl (a : Tri) : a.refines a = true := by cases a <;> rfl

theorem meets_externe (g : Graph) (sig : Nat → Tri) (k i : Nat) : meets g sig k i .externe = .t := by
  cases k <;> rfl

theorem meets_zero (g : Graph) (sig : Nat → Tri) (i : Nat) (L : Level) (hL : L ≠ .externe) :
    meets g sig 0 i L = .f := by
  cases L
  · exact absurd rfl hL
  · rfl
  · rfl

theorem meets_succ (g : Graph) (sig : Nat → Tri) (k i : Nat) (L : Level) (hL : L ≠ .externe) :
    meets g sig (k + 1) i L = step g sig i L (fun j => meets g sig k j L) := by
  cases L
  · exact absurd rfl hL
  · rfl
  · rfl

theorem ownPart_t (sig : Nat → Tri) (L : Level) (rec : Nat → Tri) (n : Node)
    (h : ownPart sig L rec n = .t) :
    (n.inferred = true → n.replay = true ∧ sig n.author = .t ∧ ∀ p, p ∈ n.prem → rec p = .t) ∧
    (n.inferred = false → n.insu = true ∧ n.hasSrc = true ∧ n.covered = true ∧
      n.genre.rank ≥ L.rank ∧ sig n.src = .t) := by
  unfold ownPart at h
  constructor
  · intro hi
    rw [if_pos hi] at h
    by_cases hr : n.replay = true
    · rw [if_pos hr, Tri.and_eq_t, allT_eq_t] at h
      exact ⟨hr, h.1, fun p hp => h.2 _ (List.mem_map.mpr ⟨p, hp, rfl⟩)⟩
    · rw [if_neg hr] at h; cases h
  · intro hi
    rw [if_neg (by simp [hi])] at h
    by_cases hc : (n.insu && n.hasSrc && n.covered && decide (n.genre.rank ≥ L.rank)) = true
    · rw [if_pos hc] at h
      simp only [Bool.and_eq_true, decide_eq_true_eq] at hc
      exact ⟨hc.1.1.1, hc.1.1.2, hc.1.2, hc.2, h⟩
    · rw [if_neg hc] at h; cases h

theorem step_t (g : Graph) (sig : Nat → Tri) (i : Nat) (L : Level) (rec : Nat → Tri)
    (h : step g sig i L rec = .t) :
    ∃ n, g.node i = some n ∧ n.deleted = false ∧ n.external = false ∧
      (∀ j, j ∈ n.edges → rec j = .t) ∧ ownPart sig L rec n = .t := by
  unfold step at h
  cases hn : g.node i with
  | none => rw [hn] at h; cases h
  | some n =>
    rw [hn] at h
    simp only at h
    by_cases hde : (n.deleted || n.external) = true
    · rw [if_pos hde] at h; cases h
    · rw [if_neg hde, Tri.and_eq_t, allT_eq_t] at h
      simp only [Bool.or_eq_true, not_or, Bool.not_eq_true] at hde
      exact ⟨n, rfl, hde.1, hde.2, fun j hj => h.2 _ (List.mem_map.mpr ⟨j, hj, rfl⟩), h.1⟩

theorem step_of (g : Graph) (sig : Nat → Tri) (i : Nat) (L : Level) (rec : Nat → Tri) (n : Node)
    (hn : g.node i = some n) (hd : n.deleted = false) (he : n.external = false)
    (ho : ownPart sig L rec n = .t) (hed : ∀ j, j ∈ n.edges → rec j = .t) :
    step g sig i L rec = .t := by
  unfold step
  rw [hn]
  simp only [hd, he, Bool.or_self, Bool.false_eq_true, if_false]
  rw [Tri.and_eq_t, allT_eq_t]
  refine ⟨ho, fun x hx => ?_⟩
  obtain ⟨j, hj, rfl⟩ := List.mem_map.mp hx
  exact hed j hj

/-! ## Theoremes -/

/-- Une donnee externe n'atteint jamais `agent` ni `politique`. -/
theorem external_never_trusted (g : Graph) (sig : Nat → Tri) (k i : Nat) (L : Level) (n : Node)
    (hL : L ≠ .externe) (hn : g.node i = some n) (hx : n.external = true) :
    meets g sig k i L ≠ .t := by
  intro h
  cases k with
  | zero => rw [meets_zero g sig i L hL] at h; cases h
  | succ k =>
    rw [meets_succ g sig k i L hL] at h
    obtain ⟨m, hm, _, hx', _⟩ := step_t g sig i L _ h
    rw [hn] at hm
    cases hm
    rw [hx] at hx'
    cases hx'

/-- Une dependance d'un fait qui atteint L atteint L. -/
theorem edge_meets (g : Graph) (sig : Nat → Tri) (k i j : Nat) (L : Level) (n : Node)
    (hL : L ≠ .externe) (hn : g.node i = some n) (hj : j ∈ n.edges)
    (h : meets g sig (k + 1) i L = .t) : meets g sig k j L = .t := by
  rw [meets_succ g sig k i L hL] at h
  obtain ⟨m, hm, _, _, hed, _⟩ := step_t g sig i L _ h
  rw [hn] at hm
  cases hm
  exact hed j hj

/-- Une regle ne remonte jamais le niveau : chaque premisse d'une deduction
    qui atteint L atteint L. -/
theorem rule_never_raises_level (g : Graph) (sig : Nat → Tri) (k i p : Nat) (L : Level) (n : Node)
    (hL : L ≠ .externe) (hn : g.node i = some n) (hinf : n.inferred = true) (hp : p ∈ n.prem)
    (h : meets g sig (k + 1) i L = .t) : meets g sig k p L = .t := by
  rw [meets_succ g sig k i L hL] at h
  obtain ⟨m, hm, _, _, _, ho⟩ := step_t g sig i L _ h
  rw [hn] at hm
  cases hm
  exact ((ownPart_t sig L _ n ho).1 hinf).2.2 p hp

/-- Un resultat vrai exige des signatures vraies : la source d'un fait, ou
    l'auteur de la regle d'une deduction. -/
theorem true_needs_signatures (g : Graph) (sig : Nat → Tri) (k i : Nat) (L : Level) (n : Node)
    (hL : L ≠ .externe) (hn : g.node i = some n) (h : meets g sig (k + 1) i L = .t) :
    (n.inferred = true → sig n.author = .t) ∧ (n.inferred = false → sig n.src = .t) := by
  rw [meets_succ g sig k i L hL] at h
  obtain ⟨m, hm, _, _, _, ho⟩ := step_t g sig i L _ h
  rw [hn] at hm
  cases hm
  have ho' := ownPart_t sig L _ n ho
  exact ⟨fun hx => (ho'.1 hx).2.1, fun hx => (ho'.2 hx).2.2.2.2⟩

/-- Chemin de dependances (de= et relations, premisses) de longueur d. -/
inductive Reach (g : Graph) : Nat → Nat → Nat → Prop
  | refl (i : Nat) : Reach g 0 i i
  | edge (d i m j : Nat) (n : Node) : g.node i = some n → m ∈ n.edges → Reach g d m j → Reach g (d + 1) i j
  | prem (d i m j : Nat) (n : Node) : g.node i = some n → n.inferred = true → m ∈ n.prem →
      Reach g d m j → Reach g (d + 1) i j

/-- **Theoreme principal.** Si un fait atteint `agent` ou `politique`, aucun
    fait dont il depend, a quelque distance que ce soit, n'est une donnee
    externe. -/
theorem no_external_ancestor (g : Graph) (sig : Nat → Tri) (L : Level) (hL : L ≠ .externe) :
    ∀ d k i j, Reach g d i j → meets g sig k i L = .t →
      ∀ n, g.node j = some n → n.external = false := by
  intro d
  induction d with
  | zero =>
    intro k i j hr h n hn
    cases hr
    cases hx : n.external
    · rfl
    · exact absurd h (external_never_trusted g sig k i L n hL hn hx)
  | succ d ih =>
    intro k i j hr h n hn
    cases k with
    | zero => rw [meets_zero g sig i L hL] at h; cases h
    | succ k =>
      cases hr with
      | edge _ _ m _ ni hni hm hrest =>
        exact ih k m j hrest (edge_meets g sig k i m L ni hL hni hm h) n hn
      | prem _ _ m _ ni hni hinf hm hrest =>
        exact ih k m j hrest (rule_never_raises_level g sig k i m L ni hL hni hinf hm h) n hn

theorem ownPart_mono (sig : Nat → Tri) (L L' : Level) (rec rec' : Nat → Tri) (n : Node)
    (hL : L'.rank ≤ L.rank) (h : ∀ p, p ∈ n.prem → rec p = .t → rec' p = .t) :
    ownPart sig L rec n = .t → ownPart sig L' rec' n = .t := by
  unfold ownPart
  intro h0
  by_cases hi : n.inferred = true
  · rw [if_pos hi] at h0 ⊢
    by_cases hr : n.replay = true
    · rw [if_pos hr, Tri.and_eq_t] at h0 ⊢
      exact ⟨h0.1, allT_map_imp _ _ _ h h0.2⟩
    · rw [if_neg hr] at h0; cases h0
  · rw [if_neg hi] at h0 ⊢
    by_cases hc : (n.insu && n.hasSrc && n.covered && decide (n.genre.rank ≥ L.rank)) = true
    · rw [if_pos hc] at h0
      have hc' : (n.insu && n.hasSrc && n.covered && decide (n.genre.rank ≥ L'.rank)) = true := by
        simp only [Bool.and_eq_true, decide_eq_true_eq] at hc ⊢
        exact ⟨hc.1, by omega⟩
      rw [if_pos hc']
      exact h0
    · rw [if_neg hc] at h0; cases h0

/-- Atteindre un niveau, c'est atteindre tout niveau plus bas : `politique`
    implique `agent`. -/
theorem level_mono (g : Graph) (sig : Nat → Tri) :
    ∀ k i (L L' : Level), L'.rank ≤ L.rank → meets g sig k i L = .t → meets g sig k i L' = .t := by
  intro k
  induction k with
  | zero =>
    intro i L L' hr h
    by_cases hL' : L' = .externe
    · rw [hL']; exact meets_externe g sig 0 i
    · have hL : L ≠ .externe := by
        intro e; subst e; cases L' <;> simp_all [Level.rank]
      rw [meets_zero g sig i L hL] at h; cases h
  | succ k ih =>
    intro i L L' hr h
    by_cases hL' : L' = .externe
    · rw [hL']; exact meets_externe g sig _ i
    · have hL : L ≠ .externe := by
        intro e; subst e; cases L' <;> simp_all [Level.rank]
      rw [meets_succ g sig k i L hL] at h
      rw [meets_succ g sig k i L' hL']
      obtain ⟨n, hn, hd, he, hed, ho⟩ := step_t g sig i L _ h
      exact step_of g sig i L' _ n hn hd he
        (ownPart_mono sig L L' _ _ n hr (fun p _ hp => ih p L L' hr hp) ho)
        (fun j hj => ih j L L' hr (hed j hj))

theorem politique_implies_agent (g : Graph) (sig : Nat → Tri) (k i : Nat) :
    meets g sig k i .politique = .t → meets g sig k i .agent = .t :=
  level_mono g sig k i .politique .agent (by decide)

theorem ownPart_refines (sig sig' : Nat → Tri) (L : Level) (rec rec' : Nat → Tri) (n : Node)
    (hs : ∀ s, (sig s).refines (sig' s) = true) (h : ∀ p, (rec p).refines (rec' p) = true) :
    (ownPart sig L rec n).refines (ownPart sig' L rec' n) = true := by
  unfold ownPart
  by_cases hi : n.inferred = true
  · simp only [hi, if_true]
    by_cases hr : n.replay = true
    · simp only [hr, if_true]
      exact Tri.and_mono _ _ _ _ (hs _) (allT_map_refines _ _ _ (fun p _ => h p))
    · simp only [hr, Bool.false_eq_true, if_false]; rfl
  · have hi' : n.inferred = false := by simpa using hi
    simp only [hi', Bool.false_eq_true, if_false]
    by_cases hc : (n.insu && n.hasSrc && n.covered && decide (n.genre.rank ≥ L.rank)) = true
    · rw [if_pos hc, if_pos hc]; exact hs _
    · rw [if_neg hc, if_neg hc]; rfl

theorem step_refines (g : Graph) (sig sig' : Nat → Tri) (i : Nat) (L : Level) (rec rec' : Nat → Tri)
    (hs : ∀ s, (sig s).refines (sig' s) = true) (h : ∀ j, (rec j).refines (rec' j) = true) :
    (step g sig i L rec).refines (step g sig' i L rec') = true := by
  unfold step
  cases g.node i with
  | none => rfl
  | some n =>
    simp only
    by_cases hde : (n.deleted || n.external) = true
    · rw [if_pos hde, if_pos hde]; rfl
    · rw [if_neg hde, if_neg hde]
      exact Tri.and_mono _ _ _ _ (ownPart_refines sig sig' L rec rec' n hs h)
        (allT_map_refines _ _ _ (fun j _ => h j))

/-- **Prudence (Kleene).** Apprendre des signatures (un inconnu devient vrai
    ou faux) ne contredit jamais un verdict : vrai reste vrai, faux reste
    faux ; seul un inconnu peut changer. -/
theorem refines_mono (g : Graph) (sig sig' : Nat → Tri)
    (hs : ∀ s, (sig s).refines (sig' s) = true) :
    ∀ k i L, (meets g sig k i L).refines (meets g sig' k i L) = true := by
  intro k
  induction k with
  | zero =>
    intro i L
    by_cases hL : L = .externe
    · rw [hL, meets_externe, meets_externe]; rfl
    · rw [meets_zero g sig i L hL, meets_zero g sig' i L hL]; rfl
  | succ k ih =>
    intro i L
    by_cases hL : L = .externe
    · rw [hL, meets_externe, meets_externe]; rfl
    · rw [meets_succ g sig k i L hL, meets_succ g sig' k i L hL]
      exact step_refines g sig sig' i L _ _ hs (fun j => ih j L)

/-- Corollaire : un verdict vrai reste vrai quand on apprend des signatures. -/
theorem true_stays_true (g : Graph) (sig sig' : Nat → Tri) (k i : Nat) (L : Level)
    (hs : ∀ s, (sig s).refines (sig' s) = true) (h : meets g sig k i L = .t) :
    meets g sig' k i L = .t := by
  have := refines_mono g sig sig' hs k i L
  rw [h] at this
  exact Tri.refines_t _ this

/-- Corollaire : un inconnu ne devient jamais vrai tout seul : si toutes les
    signatures sont connues (vraies ou fausses) et que le verdict est vrai,
    il l'etait deja pour toute precision des signatures inconnues. Et sans
    signature inconnue, le verdict n'est jamais inconnu. -/
theorem no_unknown_without_unknown_sig (g : Graph) (sig : Nat → Tri)
    (hs : ∀ s, sig s ≠ .u) : ∀ k i L, meets g sig k i L ≠ .u := by
  intro k
  induction k with
  | zero =>
    intro i L
    by_cases hL : L = .externe
    · rw [hL, meets_externe]; intro h; cases h
    · rw [meets_zero g sig i L hL]; intro h; cases h
  | succ k ih =>
    intro i L
    by_cases hL : L = .externe
    · rw [hL, meets_externe]; intro h; cases h
    · rw [meets_succ g sig k i L hL]
      unfold step
      cases g.node i with
      | none => intro h; cases h
      | some n =>
        simp only
        have hall : ∀ xs : List Nat, allT (xs.map (fun j => meets g sig k j L)) ≠ .u := by
          intro xs
          induction xs with
          | nil => intro h; cases h
          | cons y ys ihy =>
            simp only [List.map, allT]
            have hy := ih y L
            revert hy ihy
            generalize meets g sig k y L = a
            generalize allT (ys.map (fun j => meets g sig k j L)) = b
            cases a <;> cases b <;> simp [Tri.and]
        have hand : ∀ a b : Tri, a ≠ .u → b ≠ .u → a.and b ≠ .u := by
          intro a b; cases a <;> cases b <;> simp [Tri.and]
        by_cases hde : (n.deleted || n.external) = true
        · rw [if_pos hde]; intro h; cases h
        · rw [if_neg hde]
          apply hand _ _ _ (hall n.edges)
          unfold ownPart
          by_cases hi : n.inferred = true
          · rw [if_pos hi]
            by_cases hr : n.replay = true
            · rw [if_pos hr]; exact hand _ _ (hs _) (hall n.prem)
            · rw [if_neg hr]; intro h; cases h
          · rw [if_neg hi]
            by_cases hc : (n.insu && n.hasSrc && n.covered && decide (n.genre.rank ≥ L.rank)) = true
            · rw [if_pos hc]; exact hs _
            · rw [if_neg hc]; intro h; cases h

/-! ## Etiquette d'un champ et autorisation -/

/-- Un champ d'une action : le niveau exige par la portee et les faits de
    origine= qui portent exactement sa valeur (du bon predicat si <champ>_de). -/
structure Field where
  level : Level
  carriers : List Nat

def fieldLabel (g : Graph) (sig : Nat → Tri) (fuel : Nat) (fld : Field) : Tri :=
  if fld.level = .externe then .t
  else anyT (fld.carriers.map (fun c => meets g sig fuel c fld.level))

/-- Une portee : ses autres conditions (ressource, max, fenetre, quand,
    <champ>_de), deja evaluees, et ses champs. -/
structure Permit where
  conds : Tri
  fields : List Field

def permitOk (g : Graph) (sig : Nat → Tri) (fuel : Nat) (p : Permit) : Tri :=
  p.conds.and (allT (p.fields.map (fieldLabel g sig fuel)))

/-- `autorise` (v0.8) : le reste (signature de l'autorisation, origine,
    ancetres de l'autorisation) deja evalue dans `rest`, et il suffit qu'UNE
    portee accepte. -/
def autorise (g : Graph) (sig : Nat → Tri) (fuel : Nat) (rest : Tri) (permits : List Permit) : Tri :=
  rest.and (anyT (permits.map (permitOk g sig fuel)))

/-- **Theoreme des champs.** Si l'action est autorisee, une portee accepte,
    et chaque champ de cette portee qui exige `agent` ou `politique` a un
    fait d'origine qui atteint ce niveau : aucune donnee externe parmi tout
    ce dont ce fait depend. Une valeur externe n'atteint jamais un champ qui
    exige agent. -/
theorem authorized_fields_untainted (g : Graph) (sig : Nat → Tri) (fuel : Nat) (rest : Tri)
    (permits : List Permit) (h : autorise g sig fuel rest permits = .t) :
    ∃ p, p ∈ permits ∧ ∀ fld, fld ∈ p.fields → fld.level ≠ .externe →
      ∃ c, c ∈ fld.carriers ∧ ∀ d j n, Reach g d c j → g.node j = some n → n.external = false := by
  unfold autorise at h
  rw [Tri.and_eq_t] at h
  obtain ⟨x, hx, hxt⟩ := anyT_eq_t _ h.2
  obtain ⟨p, hp, hpx⟩ := List.mem_map.mp hx
  refine ⟨p, hp, ?_⟩
  intro fld hf hL
  rw [← hpx] at hxt
  unfold permitOk at hxt
  rw [Tri.and_eq_t, allT_eq_t] at hxt
  have hfl := hxt.2 _ (List.mem_map.mpr ⟨fld, hf, rfl⟩)
  unfold fieldLabel at hfl
  rw [if_neg hL] at hfl
  obtain ⟨y, hy, hyt⟩ := anyT_eq_t _ hfl
  obtain ⟨c, hc, hcy⟩ := List.mem_map.mp hy
  refine ⟨c, hc, ?_⟩
  intro d j n hr hn
  rw [← hcy] at hyt
  exact no_external_ancestor g sig fld.level hL d fuel c j hr hyt n hn

/-! ## Rejeu d'une deduction : l'ordre de `de=` ne compte pas

`_replay` (amthe_math.py) apparie les premisses citees (`de=`) aux motifs
`si` de la regle, chaque premisse a un seul motif, et garde la deduction si
UN appariement redonne la conclusion. Jusqu'au 2026-12-27, seul le premier
appariement trouve etait essaye, et l'ordre de `de=` changeait le resultat
(trouve par le verificateur Datalog). Ici : l'ensemble des appariements ne
depend pas de l'ordre des premisses, pour n'importe quelle fonction
d'appariement `m` (variables, constantes, ce que l'on veut). -/

/-- Toutes les facons de prendre un element : (element, reste). -/
def pick {α : Type} : List α → List (α × List α)
  | [] => []
  | x :: xs => (x, xs) :: (pick xs).map (fun q => (q.1, x :: q.2))

/-- `_match_all` : chaque motif a une premisse distincte, liaisons
    coherentes ; la liste de toutes les liaisons obtenues. -/
def matchAll {P F B : Type} (m : P → F → B → Option B) : List P → List F → B → List B
  | [], _, b => [b]
  | p :: ps, fs, b =>
    (pick fs).flatMap (fun q =>
      match m p q.1 b with
      | some b1 => matchAll m ps q.2 b1
      | none => [])

/-- Ce qu'est un appariement, sans ordre : un motif prend une premisse
    presente, qu'on retire. -/
inductive Assign {P F B : Type} [DecidableEq F] (m : P → F → B → Option B) :
    List P → List F → B → B → Prop
  | nil (fs : List F) (b : B) : Assign m [] fs b b
  | cons (p : P) (ps : List P) (fs : List F) (f : F) (b b1 b2 : B) :
      f ∈ fs → m p f b = some b1 → Assign m ps (fs.erase f) b1 b2 → Assign m (p :: ps) fs b b2

theorem Assign.perm {P F B : Type} [DecidableEq F] {m : P → F → B → Option B}
    {ps : List P} {fs : List F} {b b' : B} (h : Assign m ps fs b b') :
    ∀ fs', fs.Perm fs' → Assign m ps fs' b b' := by
  induction h with
  | nil fs b => intro fs' _; exact .nil fs' b
  | cons p ps fs f b b1 b2 hf hm _ ih =>
    intro fs' hp
    exact .cons p ps fs' f b b1 b2 (hp.mem_iff.mp hf) hm (ih _ (hp.erase f))

theorem pick_sound {α : Type} [DecidableEq α] :
    ∀ (fs : List α) (f : α) (r : List α), (f, r) ∈ pick fs → f ∈ fs ∧ r.Perm (fs.erase f)
  | [], f, r, h => by simp [pick] at h
  | x :: xs, f, r, h => by
    simp only [pick, List.mem_cons, List.mem_map] at h
    rcases h with h | ⟨q, hq, he⟩
    · simp only [Prod.mk.injEq] at h
      obtain ⟨rfl, rfl⟩ := h
      simp [List.erase_cons_head]
    · obtain ⟨q1, q2⟩ := q
      simp only [Prod.mk.injEq] at he
      obtain ⟨rfl, rfl⟩ := he
      obtain ⟨hm, hp⟩ := pick_sound xs q1 q2 hq
      refine ⟨List.mem_cons_of_mem _ hm, ?_⟩
      by_cases hx : x = q1
      · subst hx
        rw [List.erase_cons_head]
        exact (hp.cons x).trans (List.perm_cons_erase hm).symm
      · rw [List.erase_cons_tail (by simpa using hx)]
        exact hp.cons x

theorem pick_complete {α : Type} [DecidableEq α] :
    ∀ (fs : List α) (f : α), f ∈ fs → ∃ r, (f, r) ∈ pick fs ∧ r.Perm (fs.erase f)
  | [], f, h => by simp at h
  | x :: xs, f, h => by
    by_cases hx : x = f
    · subst hx
      exact ⟨xs, by simp [pick], by simp [List.erase_cons_head]⟩
    · have hf : f ∈ xs := by
        rcases List.mem_cons.mp h with h | h
        · exact absurd h.symm hx
        · exact h
      obtain ⟨r, hr, hp⟩ := pick_complete xs f hf
      refine ⟨x :: r, ?_, ?_⟩
      · simp only [pick, List.mem_cons, List.mem_map]
        exact Or.inr ⟨(f, r), hr, rfl⟩
      · rw [List.erase_cons_tail (by simpa using hx)]
        exact hp.cons x

/-- L'executable (`matchAll`) et la definition (`Assign`) disent la meme chose. -/
theorem matchAll_iff {P F B : Type} [DecidableEq F] (m : P → F → B → Option B) :
    ∀ (ps : List P) (fs : List F) (b b' : B), b' ∈ matchAll m ps fs b ↔ Assign m ps fs b b'
  | [], fs, b, b' => by
    simp only [matchAll, List.mem_singleton]
    constructor
    · intro h; rw [h]; exact .nil fs b
    · intro h; cases h; rfl
  | p :: ps, fs, b, b' => by
    simp only [matchAll, List.mem_flatMap]
    constructor
    · rintro ⟨⟨f, r⟩, hq, hb⟩
      obtain ⟨hf, hp⟩ := pick_sound fs f r hq
      cases hm : m p f b with
      | none => simp [hm] at hb
      | some b1 =>
        simp only [hm] at hb
        have ha := (matchAll_iff m ps r b1 b').mp hb
        exact .cons p ps fs f b b1 b' hf hm (ha.perm _ hp)
    · intro h
      cases h with
      | cons _ _ _ f _ b1 _ hf hm ha =>
        obtain ⟨r, hr, hp⟩ := pick_complete fs f hf
        refine ⟨(f, r), hr, ?_⟩
        simp only [hm]
        exact (matchAll_iff m ps r b1 b').mpr (ha.perm _ hp.symm)

/-- **Ordre libre.** Permuter les premisses ne change pas l'ensemble des
    liaisons trouvees. -/
theorem matchAll_perm {P F B : Type} [DecidableEq F] (m : P → F → B → Option B)
    (ps : List P) {fs fs' : List F} (hp : fs.Perm fs') (b b' : B) :
    b' ∈ matchAll m ps fs b ↔ b' ∈ matchAll m ps fs' b := by
  rw [matchAll_iff, matchAll_iff]
  exact ⟨fun h => h.perm _ hp, fun h => h.perm _ hp.symm⟩

/-- La deduction se rejoue : un appariement redonne la conclusion. -/
def replays {P F B : Type} (m : P → F → B → Option B) (concl : B → Bool)
    (ps : List P) (fs : List F) (b0 : B) : Bool :=
  (matchAll m ps fs b0).any concl

/-- **Theoreme du rejeu.** Le verdict ne depend pas de l'ordre de `de=`. -/
theorem replay_order_free {P F B : Type} [DecidableEq F] (m : P → F → B → Option B)
    (concl : B → Bool) (ps : List P) {fs fs' : List F} (hp : fs.Perm fs') (b0 : B) :
    replays m concl ps fs b0 = replays m concl ps fs' b0 := by
  unfold replays
  apply Bool.eq_iff_iff.mpr
  simp only [List.any_eq_true]
  constructor
  · rintro ⟨b, hb, hc⟩; exact ⟨b, (matchAll_perm m ps hp b0 b).mp hb, hc⟩
  · rintro ⟨b, hb, hc⟩; exact ⟨b, (matchAll_perm m ps hp b0 b).mpr hb, hc⟩

/-- Un appariement donne a chaque motif une premisse citee. -/
theorem Assign.each_pattern {P F B : Type} [DecidableEq F] {m : P → F → B → Option B}
    {ps : List P} {fs : List F} {b b' : B} (h : Assign m ps fs b b') :
    ∀ p, p ∈ ps → ∃ f, f ∈ fs ∧ ∃ c c', m p f c = some c' := by
  induction h with
  | nil => intro p hp; simp at hp
  | cons p0 ps fs f b b1 b2 hf hm _ ih =>
    intro p hp
    rcases List.mem_cons.mp hp with rfl | hp
    · exact ⟨f, hf, b, b1, hm⟩
    · obtain ⟨g, hg, c, c', hc⟩ := ih p hp
      exact ⟨g, List.mem_of_mem_erase hg, c, c', hc⟩

/-- L'ancienne regle (seul le premier appariement) dependait de l'ordre :
    deux premisses du meme predicat, la conclusion veut 7 puis 5. -/
def replayFirst {P F B : Type} (m : P → F → B → Option B) (concl : B → Bool)
    (ps : List P) (fs : List F) (b0 : B) : Bool :=
  match (matchAll m ps fs b0).head? with
  | some b => concl b
  | none => false

def demoMatch (p : Nat) (f : Nat × Nat) (b : List Nat) : Option (List Nat) :=
  if f.1 = p then some (b ++ [f.2]) else none

theorem old_replay_depended_on_order :
    replayFirst demoMatch (· == [7, 5]) [1, 1] [(1, 5), (1, 7)] [] = false ∧
    replayFirst demoMatch (· == [7, 5]) [1, 1] [(1, 7), (1, 5)] [] = true ∧
    replays demoMatch (· == [7, 5]) [1, 1] [(1, 5), (1, 7)] [] = true := by
  decide

/-! ## `max=` d'une portee

`max_condition` (amthe_math.py) et `max_cond` (amthe_math_datalog.py).
Les nombres sont exacts (Decimal) ; ici des entiers, a la meme echelle :
seul l'ordre compte. -/

inductive Amt where
  | num (v : Int)
  | money (v : Int) (cur : Nat)
  deriving DecidableEq, Repr

/-- `compare_values(a, b) <= 0` ; `none` : erreur (devises differentes,
    montant contre nombre nu). -/
def leAmt : Amt → Amt → Option Bool
  | .num a, .num c => some (decide (a ≤ c))
  | .money a x, .money c y => if x = y then some (decide (a ≤ c)) else none
  | _, _ => none

/-- Condition `max=` : montant absent ou inconnu (`none`) -> inconnu ;
    erreur -> faux. -/
def maxCond (m : Option Amt) (cap : Amt) : Tri :=
  match m with
  | none => .u
  | some a => if leAmt a cap = some true then .t else .f

/-- Vrai seulement avec un montant connu, du meme genre et de la meme
    devise que le plafond, et au plus le plafond. -/
theorem maxCond_t (m : Option Amt) (cap : Amt) (h : maxCond m cap = .t) :
    (∃ a c, m = some (.num a) ∧ cap = .num c ∧ a ≤ c) ∨
    (∃ a c x, m = some (.money a x) ∧ cap = .money c x ∧ a ≤ c) := by
  cases m with
  | none => simp [maxCond] at h
  | some a =>
    simp only [maxCond] at h
    split at h
    · rename_i hle
      cases a with
      | num a =>
        cases cap with
        | num c => simp [leAmt] at hle; exact Or.inl ⟨a, c, rfl, rfl, hle⟩
        | money c y => simp [leAmt] at hle
      | money a x =>
        cases cap with
        | num c => simp [leAmt] at hle
        | money c y =>
          by_cases hxy : x = y
          · subst hxy; simp [leAmt] at hle; exact Or.inr ⟨a, c, x, rfl, rfl, hle⟩
          · simp [leAmt, hxy] at hle
    · simp at h

/-- Un montant inconnu n'est jamais vrai. -/
theorem maxCond_unknown (cap : Amt) : maxCond none cap = .u := rfl

/-- Une autre devise est toujours faux (jamais de conversion devinee). -/
theorem maxCond_other_currency (a c : Int) (x y : Nat) (h : x ≠ y) :
    maxCond (some (.money a x)) (.money c y) = .f := by
  simp [maxCond, leAmt, h]

/-- Un montant contre un nombre nu (ou l'inverse) est faux. -/
theorem maxCond_mixed (a c : Int) (x : Nat) :
    maxCond (some (.money a x)) (.num c) = .f ∧ maxCond (some (.num a)) (.money c x) = .f := by
  simp [maxCond, leAmt]

/-- Moins cher reste permis. -/
theorem maxCond_mono (a b c : Int) (x : Nat) (hb : b ≤ a)
    (h : maxCond (some (.money a x)) (.money c x) = .t) :
    maxCond (some (.money b x)) (.money c x) = .t := by
  have hac : a ≤ c := by
    by_cases hn : a ≤ c
    · exact hn
    · simp [maxCond, leAmt, hn] at h
  simp [maxCond, leAmt]
  omega

/-- Apprendre le montant precise l'inconnu sans jamais revenir en arriere. -/
theorem maxCond_refines (a : Amt) (cap : Amt) :
    Tri.refines (maxCond none cap) (maxCond (some a) cap) = true := by
  simp [maxCond, Tri.refines]

/-- Dans une portee, les conditions sont jointes (et) : une portee qui
    accepte respecte son plafond. -/
theorem permit_respects_max (m : Option Amt) (cap : Amt) (rest : List Tri)
    (h : allT (maxCond m cap :: rest) = .t) : maxCond m cap = .t :=
  (allT_eq_t _).mp h _ (List.mem_cons_self _ _)

/-! ## Executable : niveaux d'un graphe lu sur l'entree standard

Format (une ligne par element, entiers separes par des espaces) :

    node del ext insu hasSrc covered genre src inferred replay author
    prem <i> <j> ...        (premisses du dernier noeud)
    edge <i> <j> ...        (dependances du dernier noeud)
    sig <source> t|f|u

Sortie : une ligne par noeud et niveau, `<i> agent t|f|u` et
`<i> politique t|f|u`, avec fuel = nombre de noeuds + 1 (un chemin sans
cycle a au plus autant de pas que de noeuds). -/

def parseTri : String → Tri
  | "t" => .t
  | "f" => .f
  | _ => .u

def showTri : Tri → String
  | .t => "t"
  | .f => "f"
  | .u => "u"

def toBool (s : String) : Bool := s == "1"

def parseLevel : String → Level
  | "2" => .politique
  | "1" => .agent
  | _ => .externe

def nums (ws : List String) : List Nat := ws.filterMap String.toNat?

def setLast (g : Graph) (f : Node → Node) : Graph :=
  match g.reverse with
  | [] => g
  | n :: rest => (f n :: rest).reverse

def readGraph (lines : List String) : Graph × List (Nat × Tri) :=
  lines.foldl (fun (acc : Graph × List (Nat × Tri)) line =>
    let (g, sigs) := acc
    match (line.splitOn " ").filter (· ≠ "") with
    | ["node", d, x, iu, hs, c, ge, s, inf, rp, a] =>
      (g ++ [{ deleted := toBool d, external := toBool x, insu := toBool iu, hasSrc := toBool hs,
               covered := toBool c, genre := parseLevel ge, src := s.toNat!, inferred := toBool inf,
               replay := toBool rp, author := a.toNat!, prem := [], edges := [] }], sigs)
    | "prem" :: ws => (setLast g (fun n => { n with prem := nums ws }), sigs)
    | "edge" :: ws => (setLast g (fun n => { n with edges := nums ws }), sigs)
    | ["sig", s, v] => (g, (s.toNat!, parseTri v) :: sigs)
    | _ => (g, sigs)) ([], [])

/-! ### Rejeu et `max=` (pour le test differentiel)

    pat <t> <t> <t>         motif si (`v<k>` : variable k ; sinon constante)
    fact <n> <n> <n>        premisse citee, dans l'ordre de de=
    concl <t> <t> <t>       conclusion de la regle
    target <n> <n> <n>      fait deduit a retrouver
    max <K> <a> <c> <K> <a> <c>   montant puis plafond ; K = num, money ou none

Sortie : `replay t|f` s'il y a des motifs, puis `max t|f|u` par ligne max. -/

inductive Term where
  | var (k : Nat)
  | val (n : Nat)

def parseTerm (w : String) : Term :=
  if w.startsWith "v" then .var (w.drop 1).toNat! else .val w.toNat!

abbrev Binding := List (Nat × Nat)

def bindOne (b : Option Binding) (t : Term) (x : Nat) : Option Binding :=
  match b with
  | none => none
  | some b =>
    match t with
    | .val n => if n = x then some b else none
    | .var k =>
      match b.lookup k with
      | some v => if v = x then some b else none
      | none => some ((k, x) :: b)

def matchTriple (p : Term × Term × Term) (f : Nat × Nat × Nat) (b : Binding) : Option Binding :=
  bindOne (bindOne (bindOne (some b) p.1 f.1) p.2.1 f.2.1) p.2.2 f.2.2

def evalTerm (b : Binding) : Term → Option Nat
  | .val n => some n
  | .var k => b.lookup k

def conclOk (c : Term × Term × Term) (t : Nat × Nat × Nat) (b : Binding) : Bool :=
  evalTerm b c.1 == some t.1 && evalTerm b c.2.1 == some t.2.1 && evalTerm b c.2.2 == some t.2.2

def parseAmt : List String → Option Amt
  | ["num", a, _] => some (.num a.toInt!)
  | ["money", a, c] => some (.money a.toInt! c.toNat!)
  | _ => none

def triple (ws : List String) (f : String → α) (d : α) : α × α × α :=
  match ws with
  | [a, b, c] => (f a, f b, f c)
  | _ => (d, d, d)

def reportRules (lines : List String) : IO Unit := do
  let mut pats : List (Term × Term × Term) := []
  let mut facts : List (Nat × Nat × Nat) := []
  let mut concl : Term × Term × Term := (.val 0, .val 0, .val 0)
  let mut target : Nat × Nat × Nat := (0, 0, 0)
  let mut maxes : List String := []
  for line in lines do
    match (line.splitOn " ").filter (· ≠ "") with
    | "pat" :: ws => pats := pats ++ [triple ws parseTerm (.val 0)]
    | "fact" :: ws => facts := facts ++ [triple ws String.toNat! 0]
    | "concl" :: ws => concl := triple ws parseTerm (.val 0)
    | "target" :: ws => target := triple ws String.toNat! 0
    | ["max", k1, a1, c1, k2, a2, c2] =>
      let cap := (parseAmt [k2, a2, c2]).getD (.num 0)
      maxes := maxes ++ [s!"max {showTri (maxCond (parseAmt [k1, a1, c1]) cap)}"]
    | _ => pure ()
  if !pats.isEmpty then
    let ok := replays matchTriple (conclOk concl target) pats facts []
    IO.println s!"replay {if ok then "t" else "f"}"
  for l in maxes do IO.println l

def report (lines : List String) : IO Unit := do
  let (g, sigs) := readGraph lines
  let sig : Nat → Tri := fun s => (sigs.find? (·.1 == s)).map (·.2) |>.getD .u
  let fuel := g.length + 1
  for i in List.range g.length do
    IO.println s!"{i} agent {showTri (meets g sig fuel i .agent)}"
    IO.println s!"{i} politique {showTri (meets g sig fuel i .politique)}"
  reportRules lines

/-- Plusieurs graphes, separes par une ligne `fin` ; chaque reponse se
    termine par `fin`. -/
def main : IO Unit := do
  let stdin ← IO.getStdin
  let mut cur : Array String := #[]
  repeat
    let l ← stdin.getLine
    if l.isEmpty then break
    let l := l.trimRight
    if l == "fin" then
      report cur.toList
      IO.println "fin"
      cur := #[]
    else
      cur := cur.push l
  if !cur.isEmpty then report cur.toList

end AmtheMath

def main : IO Unit := AmtheMath.main
