/* Tests for opening a planned recipe from the meal plan tab.
 *
 * The day's thumbnail and a small chevron button open the recipe detail.
 * Days that only carry a note ("Reste", "Auswärts") stay without that way,
 * and the back arrow returns to the tab the recipe was opened from.
 *
 * Run with: node tests/card_plan_open_test.js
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

const shadowRoot = () => ({
  innerHTML: "",
  querySelector: () => null,
  querySelectorAll: () => [],
});

const context = {
  console: { info() {} },
  HTMLElement: class {
    constructor() {
      this.shadowRoot = null;
    }
    attachShadow() {
      this.shadowRoot = shadowRoot();
      return this.shadowRoot;
    }
    dispatchEvent() {
      return true;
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
    createElement: () => ({ setConfig() {}, applyView() {} }),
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
this.STYLES = STYLES;`,
  vm.createContext(context)
);

const { RecipeBoxListCard } = context;

const count = (markup, needle) => markup.split(needle).length - 1;
const has = (markup, text, message) =>
  assert.ok(markup.includes(text), message || `missing ${JSON.stringify(text)}`);
const hasNot = (markup, text, message) =>
  assert.ok(!markup.includes(text), message || `unexpected ${JSON.stringify(text)}`);

const isoDate = (date) =>
  `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(
    date.getDate()
  ).padStart(2, "0")}`;
const today = new Date();
const todayIso = isoDate(today);
const inDays = (offset) =>
  isoDate(new Date(today.getFullYear(), today.getMonth(), today.getDate() + offset));

const recipeState = (id, title, image) => ({
  entity_id: id,
  attributes: {
    integration: "recipe_box",
    title,
    source_url: `https://example.org/${id}`,
    ingredients: ["2 Zwiebeln"],
    ...(image ? { image_url: image } : {}),
  },
});

const hassFor = (language, plan) => ({
  language,
  states: {
    "sensor.lasagne": recipeState(
      "sensor.lasagne",
      "Lasagne",
      "https://example.org/lasagne.jpg"
    ),
    "sensor.curry": recipeState("sensor.curry", "Curry"),
    "sensor.recipe_box": { entity_id: "sensor.recipe_box", attributes: { plan } },
  },
});

const planMarkup = (language, plan) => {
  const card = new RecipeBoxListCard();
  card.setConfig({});
  card._tab = "plan";
  card._tabAuto = false;
  card.hass = hassFor(language, plan);
  return card.shadowRoot.innerHTML;
};

const lasagne = {
  date: todayIso,
  title: "Lasagne",
  source_url: "https://example.org/sensor.lasagne",
  servings: 4,
};
const leftovers = {
  date: inDays(1),
  title: "Reste",
  label: "Reste",
  source_url: "",
  servings: null,
};

// 1. A planned day offers the chevron button next to the select.
const german = planMarkup("de", [lasagne]);
assert.equal(count(german, 'class="plan-open"'), 1, "only the planned day opens");
has(german, 'class="plan-open" type="button" data-entity="sensor.lasagne"');
has(german, 'title="Rezept öffnen: Lasagne"');
has(german, 'aria-label="Rezept öffnen: Lasagne"');
has(german, "mdi:chevron-right");

// 2. The thumbnail of a planned day is a button as well and keeps the photo.
assert.equal(count(german, 'class="plan-thumb plan-thumb-button"'), 1);
has(german, 'class="plan-thumb plan-thumb-button" type="button"');
has(german, 'class="plan-image" src="https://example.org/lasagne.jpg"');
assert.equal(count(german, 'title="Rezept öffnen: Lasagne"'), 2, "tile and button agree");

// 3. Empty days keep their placeholder tile without an open button.
const empty = planMarkup("de", []);
assert.equal(count(empty, 'class="plan-open"'), 0);
assert.equal(count(empty, 'class="plan-thumb plan-thumb-button"'), 0);
assert.equal(count(empty, 'class="plan-thumb plan-thumb-placeholder plan-thumb-empty"'), 7);

// 4. A note day ("Reste") has no recipe to open.
const note = planMarkup("de", [leftovers]);
assert.equal(count(note, 'class="plan-open"'), 0);
assert.equal(count(note, 'class="plan-thumb plan-thumb-button"'), 0);
has(note, 'class="plan-thumb plan-thumb-placeholder plan-thumb-note"');

// 5. English Home Assistant gets an English label.
const english = planMarkup("en", [lasagne]);
has(english, 'title="Open recipe: Lasagne"');
has(english, 'aria-label="Open recipe: Lasagne"');

// 6. The stylesheet places the button in its own grid area and keeps it tappable.
has(context.STYLES, 'grid-template-areas: "day clear" "select open";');
has(context.STYLES, 'grid-template-areas: "day day clear" "thumb select open";');
has(context.STYLES, 'grid-template-areas: "day day" "select open";');
has(context.STYLES, 'grid-template-areas: "day day day" "thumb select open";');
has(context.STYLES, "button.plan-open { grid-area: open;");
has(context.STYLES, "min-width: 44px; min-height: 44px;");
has(context.STYLES, "button.plan-thumb-button:focus-visible");

// 7. The render wires both open buttons to the detail view.
has(source, 'querySelectorAll("button.plan-open, button.plan-thumb-button")');
has(source, '_openRecipe(button.getAttribute("data-entity"), "plan")');
has(source, "bindBusyButton(back, () => this._backFromDetail())");

// 8. Opening from the plan selects the recipe, switches the tab and reports it.
storage.clear();
const card = new RecipeBoxListCard();
const views = [];
const goBacks = [];
let renders = 0;
card._config = {
  navigate: (view) => views.push(view),
  goBack: () => goBacks.push(true),
};
card._render = () => {
  renders += 1;
};
card._openRecipe("sensor.lasagne", "plan");
assert.equal(card._selected, "sensor.lasagne");
assert.equal(card._detailReturnTab, "plan");
assert.equal(
  JSON.stringify(views),
  JSON.stringify([{ tab: "recipes", selected: "sensor.lasagne" }]),
  "the open recipe is reported to the dashboard"
);
assert.ok([...storage.values()].includes("recipes"), "the list tab is remembered");
assert.equal(renders, 1, "the detail is rendered once");

// 9. The back arrow returns to the plan tab it came from.
card._backFromDetail();
assert.equal(card._selected, null);
assert.equal(card._detailReturnTab, null);
assert.equal(card._config.goBack !== undefined, true);
assert.equal(goBacks.length, 1);
assert.ok([...storage.values()].includes("plan"), "the plan tab is remembered again");
assert.equal(renders, 2);

// 10. Without a remembered origin the back arrow keeps the old recipe list.
storage.clear();
card._openRecipe("sensor.curry", "recipes");
assert.equal(card._detailReturnTab, "recipes");
card._backFromDetail();
assert.ok([...storage.values()].includes("recipes"));

// 11. An empty id changes nothing.
const before = card._selected;
card._openRecipe("", "plan");
assert.equal(card._selected, before);
assert.equal(card._detailReturnTab, null);

// 12. The detail's back arrow names the tab it returns to.
const detailCard = new RecipeBoxListCard();
detailCard.setConfig({});
detailCard.hass = hassFor("de", [lasagne]);
const entry = detailCard._recipes()[0];
detailCard._detailReturnTab = "plan";
detailCard._renderDetail(entry);
has(detailCard.shadowRoot.innerHTML, "← Wochenplan");
detailCard._detailReturnTab = null;
detailCard._renderDetail(entry);
has(detailCard.shadowRoot.innerHTML, "← Rezepte");

console.log("card_plan_open_test: 12 checks passed");
