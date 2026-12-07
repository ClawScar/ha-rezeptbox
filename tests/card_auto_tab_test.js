/* Tests for the automatic start tab in recipe-card.js.
 *
 * Without a stored tab and without a tab in the URL the card opens on the
 * meal plan while the running week carries something; otherwise it opens on
 * the recipe list. A stored tab or a URL view always wins.
 *
 * Run with: node tests/card_auto_tab_test.js
 */

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const CARD = path.join(
  __dirname,
  "..",
  "custom_components",
  "recipe_box",
  "www",
  "recipe-card.js"
);
const source = fs.readFileSync(CARD, "utf8");

const storage = new Map();
const localStorage = {
  getItem(key) {
    return storage.has(key) ? storage.get(key) : null;
  },
  setItem(key, value) {
    storage.set(key, String(value));
  },
};

const context = {
  console: { info() {} },
  HTMLElement: class {
    attachShadow() {
      return {};
    }
  },
  customElements: { get: () => undefined, define: () => {} },
  CustomEvent: class {
    constructor(type, init) {
      this.type = type;
      this.detail = init && init.detail;
    }
  },
  document: {
    createElement: () => ({ style: {}, click() {}, remove() {} }),
    body: { appendChild() {} },
  },
  navigator: { maxTouchPoints: 0 },
  setTimeout: () => 0,
  clearTimeout: () => {},
  window: { customCards: [], localStorage },
};

vm.runInContext(
  `${source}
this.RecipeBoxListCard = RecipeBoxListCard;
this.HELPERS = { weekHasPlan, viewFromPath, viewPath, writeTab };`,
  vm.createContext(context)
);

const { RecipeBoxListCard, HELPERS } = context;
const { weekHasPlan, viewFromPath, viewPath, writeTab } = HELPERS;

const isoDate = (date) =>
  `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(
    date.getDate()
  ).padStart(2, "0")}`;
const today = new Date();
const todayIso = isoDate(today);
const inDays = (offset) =>
  isoDate(new Date(today.getFullYear(), today.getMonth(), today.getDate() + offset));

const recipeState = (id, title) => ({
  entity_id: id,
  attributes: {
    integration: "recipe_box",
    title,
    source_url: `https://example.org/${id}`,
    ingredients: ["2 Zwiebeln"],
  },
});

const hassFor = (plan) => ({
  language: "de",
  states: {
    "sensor.lasagne": recipeState("sensor.lasagne", "Lasagne"),
    "sensor.recipe_box": { entity_id: "sensor.recipe_box", attributes: { plan } },
  },
});

const recipe = (date) => ({
  date,
  title: "Lasagne",
  source_url: "https://example.org/sensor.lasagne",
  servings: 4,
});
const note = (date) => ({
  date,
  title: "Reste",
  label: "Reste",
  source_url: "",
  servings: null,
});

const makeCard = () => {
  const card = new RecipeBoxListCard();
  card._render = () => {};
  card.setConfig({});
  return card;
};

// 1. The running week decides whether the plan is worth opening.
assert.equal(weekHasPlan(hassFor([recipe(todayIso)])), true);
assert.equal(weekHasPlan(hassFor([note(inDays(6))])), true, "notes count as planned");
assert.equal(weekHasPlan(hassFor([])), false);
assert.equal(
  weekHasPlan(hassFor([recipe(inDays(7))])),
  false,
  "the next week does not count"
);
assert.equal(
  weekHasPlan(hassFor([recipe(inDays(-1))])),
  false,
  "past days do not count"
);

// 2. Without stored state a filled week starts on the plan.
storage.clear();
const filled = makeCard();
assert.equal(filled._tab, "recipes", "the start is provisional before the state");
filled.hass = hassFor([recipe(todayIso)]);
assert.equal(filled._tab, "plan");

// 3. An empty week keeps the recipe list.
storage.clear();
const emptyCard = makeCard();
emptyCard.hass = hassFor([]);
assert.equal(emptyCard._tab, "recipes");

// 4. A stored tab outranks the automatic start.
storage.clear();
writeTab(null, "data");
const storedCard = makeCard();
assert.equal(storedCard._tab, "data");
storedCard.hass = hassFor([recipe(todayIso)]);
assert.equal(storedCard._tab, "data", "the remembered tab stays");

// 5. A URL view outranks the automatic start as well.
storage.clear();
const linked = makeCard();
linked.applyView({ tab: "recipes", selected: null });
linked.hass = hassFor([recipe(todayIso)]);
assert.equal(linked._tab, "recipes", "the URL stays on the recipe tab");

// 6. Only the first state decides; a later plan does not jump.
storage.clear();
const quiet = makeCard();
quiet.hass = hassFor([]);
assert.equal(quiet._tab, "recipes");
quiet.hass = hassFor([recipe(todayIso)]);
assert.equal(quiet._tab, "recipes", "the start tab is chosen once");

// 7. A URL tab also resumes the automatic choice on a fresh card.
storage.clear();
const deep = makeCard();
deep.hass = hassFor([recipe(todayIso)]);
assert.equal(deep._tab, "plan");
deep.applyView({ tab: "plan", selected: null });
deep.applyView({ tab: "recipes", selected: null });
assert.equal(deep._tab, "recipes");

// 8. Tapping a tab is remembered and stops the automatic start.
storage.clear();
const tapped = makeCard();
tapped.hass = hassFor([]);
tapped._rememberTab("plan");
assert.equal(tapped._tabAuto, false);
assert.equal(tapped._tab, "plan");

// 9. The bare page restores the entry tab, not the last tapped one.
storage.clear();
const entry = makeCard();
entry.hass = hassFor([recipe(todayIso)]);
assert.equal(entry._startTab, "plan");
entry.applyView({ tab: "recipes", selected: null });
assert.equal(entry._tab, "recipes");
entry.applyView({ tab: "", selected: null });
assert.equal(entry._tab, "plan", "back on the bare page lands on the entry tab");

// 10. A stored start tab is restored as well.
storage.clear();
writeTab(null, "recipes");
const storedEntry = makeCard();
storedEntry.hass = hassFor([recipe(todayIso)]);
assert.equal(storedEntry._startTab, "recipes");
storedEntry.applyView({ tab: "plan", selected: null });
storedEntry.applyView({ tab: "", selected: null });
assert.equal(storedEntry._tab, "recipes");

// 11. The bare page has no tab; an unknown path still means the list.
assert.equal(JSON.stringify(viewFromPath("")), JSON.stringify({ tab: "", selected: null }));
assert.equal(
  JSON.stringify(viewFromPath("/")),
  JSON.stringify({ tab: "", selected: null })
);
assert.equal(viewFromPath("/plan").tab, "plan");
assert.equal(viewFromPath("/recipe/sensor.lasagne").tab, "recipes");
assert.equal(viewFromPath("/unbekannt").tab, "recipes");
assert.equal(viewPath("/rezeptbox", { tab: "" }), "/rezeptbox");

console.log("card_auto_tab_test: 11 checks passed");
