// Tests du plan de pose guidé (fonctions pures de index.html, bloc <plan>).
// Lancer : node --test tests/
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
const block = html.slice(html.indexOf("// <plan>"), html.indexOf("// </plan>"));
const P = new Function(
  `${block}; return { poseCost, planTodo, orderTodo, affordable, creditWait, lineRuns, maskBox, depthMap };`,
)();

const everywhere = () => true;
const board = (entries) => new Map(entries.map(([c, r, h, o, p]) => [`${c},${r}`, [h, o, p]]));

test("coût : 1 crédit + 1 par niveau de protection", () => {
  assert.equal(P.poseCost(undefined), 1);
  assert.equal(P.poseCost(["#fff", "bob", 0]), 1);
  assert.equal(P.poseCost(["#fff", "bob", 3]), 4);
});

test("planTodo ignore les cases déjà bonnes et laisse le dernier calque au-dessus", () => {
  const a = { x: 0, y: 0, pixels: [[0, 0, "#AA0000"], [1, 0, "#00aa00"]] };
  const b = { x: 1, y: 0, pixels: [[0, 0, "#0000aa"]] }; // recouvre (1, 0)
  const { todo, want } = P.planTodo([a, b], board([[0, 0, "#aa0000", "moi", 0], [1, 0, "#00aa00", "bob", 2]]), everywhere);
  assert.equal(want.size, 2);
  assert.deepEqual(todo.map((t) => [t.c, t.r, t.h, t.cost]), [[1, 0, "#0000aa", 3]]);
});

test("planTodo ignore les cases hors canvas", () => {
  const l = { x: 0, y: 0, pixels: [[0, 0, "#111111"], [5, 0, "#111111"]] };
  const { todo } = P.planTodo([l], new Map(), (c) => c < 3);
  assert.deepEqual(todo.map((t) => t.c), [0]);
});

test("orderTodo : lignes, bordures d'abord, regroupement par couleur stable", () => {
  const cells = [];
  for (let r = 0; r < 3; r++) for (let c = 0; c < 3; c++) cells.push({ c, r, h: c === 0 ? "#a" : "#b", cost: 1 });
  const keys = cells.map((t) => `${t.c},${t.r}`);
  const rows = P.orderTodo(cells, "rows", keys, false);
  assert.deepEqual(rows.slice(0, 3).map((t) => [t.c, t.r]), [[0, 0], [1, 0], [2, 0]]);
  const borders = P.orderTodo(cells, "borders", keys, false);
  assert.deepEqual([borders.at(-1).c, borders.at(-1).r], [1, 1]); // le centre en dernier
  const grouped = P.orderTodo(cells, "rows", keys, true);
  assert.deepEqual(grouped.map((t) => t.h), ["#a", "#a", "#a", "#b", "#b", "#b", "#b", "#b", "#b"]);
  const r1 = P.orderTodo(cells, "random", keys, false).map((t) => `${t.c},${t.r}`);
  const r2 = P.orderTodo(cells, "random", keys, false).map((t) => `${t.c},${t.r}`);
  assert.deepEqual(r1, r2); // « aléatoire » mais stable d'une relecture à l'autre
});

test("affordable s'arrête au premier pixel trop cher", () => {
  const todo = [{ cost: 1 }, { cost: 3 }, { cost: 1 }];
  assert.deepEqual(P.affordable(todo, 3, false), { count: 1, cost: 1 });
  assert.deepEqual(P.affordable(todo, 5, false), { count: 3, cost: 5 });
  assert.equal(P.affordable(todo, 0, true).count, 3);
});

test("creditWait : 1 crédit toutes les 300 s", () => {
  assert.equal(P.creditWait(5, 10, 100, false, 300), 0);
  assert.equal(P.creditWait(12, 10, 100, false, 300), 100 + 300);
  assert.equal(P.creditWait(12, 10, null, false, 300), 600);
  assert.equal(P.creditWait(12, null, null, false, 300), null);
  assert.equal(P.creditWait(999, 0, 0, true, 300), 0);
});

test("lineRuns : segments d'une couleur, les plus longs d'abord, sans recouvrement", () => {
  const t = (c, r, h = "#a") => ({ c, r, h, cost: 1 });
  // ligne de 5 en (0..4, 0) ; colonne de 3 en (2, 0..2) qui croise la ligne en (2, 0)
  const todo = [t(0, 0), t(1, 0), t(2, 0), t(3, 0), t(4, 0), t(2, 1), t(2, 2), t(7, 7, "#b")];
  const runs = P.lineRuns(todo, 3);
  assert.deepEqual(runs.map((u) => [u.c1, u.r1, u.c2, u.r2, u.n]), [[0, 0, 4, 0, 5]]); // la colonne n'a plus que 2 cases
  const broken = P.lineRuns([t(0, 0), t(1, 0, "#b"), t(2, 0)], 2);
  assert.equal(broken.length, 0); // couleur différente au milieu : pas de segment
});

test("maskBox : coordonnées absolues à saisir dans le Masque du site", () => {
  const l = { x: 10, y: 20, pixels: [[-2, 1, "#a"], [3, 4, "#a"]] };
  assert.deepEqual(P.maskBox(l), { x: 8, y: 21, w: 6, h: 4, dx: -2, dy: 1 });
  assert.equal(P.maskBox({ x: 0, y: 0, pixels: [] }), null);
});

test("splitBands : bandes contiguës de même taille, stables, sans recouvrement", () => {
  const S = new Function(`${block}; return { splitBands, projectShares };`)();
  const cells = [];
  for (let r = 0; r < 4; r++) for (let c = 0; c < 3; c++) cells.push(`${c},${r}`);
  const bands = S.splitBands(cells.slice().reverse(), 2); // l'ordre d'entrée ne compte pas
  assert.deepEqual(bands.map((b) => [b.r1, b.r2, b.keys.size]), [[0, 1, 6], [2, 3, 6]]);
  const all = bands.flatMap((b) => [...b.keys]);
  assert.equal(new Set(all).size, 12);
  const empty = S.splitBands(["0,0"], 3);
  assert.deepEqual(empty.map((b) => b.keys.size), [1, 0, 0]);
});

test("projectShares : membres triés par pseudo, même découpage pour tous", () => {
  const S = new Function(`${block}; return { projectShares };`)();
  const want = new Map();
  for (let r = 0; r < 4; r++) want.set(`0,${r}`, [0, r, "#a", "p1"]);
  want.set("9,9", [9, 9, "#b", null]); // calque perso : hors partage
  const proj = (meName) => [{ id: "p1", name: "Fresque", members: ["zoe", "alice"].map((u) => ({ username: u, me: u === meName })) }];
  const forAlice = S.projectShares(want, proj("alice"))[0];
  const forZoe = S.projectShares(want, proj("zoe"))[0];
  assert.deepEqual([forAlice.mine.r1, forAlice.mine.r2], [0, 1]); // alice d'abord (ordre alphabétique)
  assert.deepEqual([forZoe.mine.r1, forZoe.mine.r2], [2, 3]);
  assert.equal(forAlice.parts.length, 2);
});
