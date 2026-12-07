/* Tests for the week suggestion of the meal plan.
 *
 * The plan tab offers "Suggest a week". The card asks the integration for a
 * proposal, lists it day by day and only writes the plan after the second,
 * explicit tap on "Apply".
 *
 * Run with: node tests/card_suggest_test.js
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
this.STYLES = STYLES;
this.weekDays = weekDays;`,
  vm.createContext(context)
);

const { RecipeBoxListCard, STYLES, weekDays } = context;

const count = (markup, needle) => markup.split(needle).length - 1;
const has = (markup, text, message) =>
  assert.ok(markup.includes(text), message || `missing ${JSON.stringify(text)}`);
const hasNot = (markup, text, message) =>
  assert.ok(!markup.includes(text), message || `unexpected ${JSON.stringify(text)}`);

const recipeState = (id, title) => ({
  entity_id: id,
  attributes: {
    integration: "recipe_box",
    title,
    source_url: `https://example.org/${id}`,
    ingredients: ["2 Zwiebeln"],
  },
});

const hassFor = (language, plan) => ({
  language,
  states: {
    "sensor.lasagne": recipeState("sensor.lasagne", "Lasagne"),
    "sensor.curry": recipeState("sensor.curry", "Curry"),
    "sensor.recipe_box": { entity_id: "sensor.recipe_box", attributes: { plan } },
  },
});

const days = weekDays(7, 0);

const planCard = (language, plan = []) => {
  const card = new RecipeBoxListCard();
  card.setConfig({});
  card._tab = "plan";
  card._tabAuto = false;
  card.hass = hassFor(language, plan);
  return card;
};

// 1. The plan header offers the suggestion next to the week shopping button.
const german = planCard("de");
has(german.shadowRoot.innerHTML, 'class="suggest-week" type="button"');
has(german.shadowRoot.innerHTML, ">Woche vorschlagen<");
has(german.shadowRoot.innerHTML, 'class="week-shopping"');

// 2. The shopping button keeps its own place in the action block.
has(german.shadowRoot.innerHTML, 'class="plan-actions"');
assert.equal(count(german.shadowRoot.innerHTML, 'class="plan-actions"'), 1);
has(german.shadowRoot.innerHTML, "Woche auf die Einkaufsliste");

// 3. English Home Assistant gets an English label.
const english = planCard("en");
has(english.shadowRoot.innerHTML, ">Suggest a week<");

// 4. The first tap only asks for a proposal; nothing is applied.
const calls = [];
const notes = [];
const proposal = [
  { date: days[0].iso, title: "Lasagne", source_url: "https://example.org/lasagne" },
  { date: days[2].iso, title: "Curry", source_url: "https://example.org/curry" },
];
const card = planCard("de");
card._hass = {
  ...hassFor("de", [{ date: days[1].iso, title: "Reste", label: "Reste" }]),
  callService: async (domain, service, data, target, notifyOnError, response) => {
    calls.push({ domain, service, data, response });
    return { context: {}, response: { plan: proposal, applied: false } };
  },
};
card.dispatchEvent = (event) => {
  notes.push(event.detail.message);
  return true;
};

const main = async () => {
  await card._suggestWeek();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].service, "suggest_week_plan");
  assert.deepEqual(
    JSON.parse(JSON.stringify(calls[0].data)),
    { start: days[0].iso, days: 7 },
    "the visible week is asked for, without apply"
  );
  assert.equal(calls[0].response, true, "the card reads the service response");
  assert.equal(card._suggested.plan.length, 2);

  // 5. The dialog lists every visible day and marks the free ones.
  const dialog = card.shadowRoot.innerHTML;
  has(dialog, 'class="dialog-backdrop suggest-backdrop"');
  has(dialog, 'class="suggest-apply"');
  has(dialog, 'class="dialog-cancel"');
  assert.equal(count(dialog, 'class="suggest-day"'), 7, "all seven days are listed");
  has(dialog, "Lasagne");
  has(dialog, "Curry");
  has(dialog, "frei", "days without a proposal say so");
  has(dialog, "Woche vorschlagen");

  // 6. Cancelling throws the proposal away.
  card._cancelSuggestions();
  assert.equal(card._suggested, null);
  hasNot(card.shadowRoot.innerHTML, 'class="suggest-backdrop"');

  // 7. Applying asks a second time, this time with apply.
  calls.length = 0;
  card._suggested = { plan: proposal };
  await card._applySuggestions();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].service, "suggest_week_plan");
  assert.equal(calls[0].data.apply, true, "the second call writes the plan");
  assert.equal(calls[0].data.start, days[0].iso);
  assert.equal(card._suggested, null, "the proposal is used up");
  assert.ok(
    notes.some((message) => message.includes("2 Tag(e) vorgeschlagen")),
    "the count is reported"
  );

  // 8. A full week ends without a dialog.
  const empty = planCard("de");
  empty._hass = {
    ...hassFor("de", []),
    callService: async () => ({ context: {}, response: { plan: [], applied: false } }),
  };
  const emptyNotes = [];
  empty.dispatchEvent = (event) => {
    emptyNotes.push(event.detail.message);
    return true;
  };
  await empty._suggestWeek();
  assert.equal(empty._suggested, null);
  hasNot(empty.shadowRoot.innerHTML, 'class="suggest-backdrop"');
  assert.ok(
    emptyNotes.some((message) => message.includes("Keine freien Tage")),
    "an empty proposal is explained"
  );

  // 9. The wiring and the styles exist.
  has(source, 'querySelector("button.suggest-week")');
  has(source, "this._suggestWeek()");
  has(source, "this._bindSuggestDialog()");
  has(source, "this._applySuggestions()");
  has(source, 'suggestDialogHtml(\n      this._suggested');
  has(STYLES, ".plan-actions {");
  has(STYLES, "button.suggest-week {");
  has(STYLES, ".suggest-list {");

  console.log("card_suggest_test: 30 checks passed");
};

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
