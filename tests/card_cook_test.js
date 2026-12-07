/* Tests for the cooking mode of the recipe card.
 *
 * The detail view offers a "Cook" button when the recipe has steps. It opens
 * a full screen overlay with one step at a time, arrow keys and Escape, an
 * ingredient sheet and a wake lock where the browser has one.
 *
 * Run with: node tests/card_cook_test.js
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
this.cookSteps = cookSteps;
this.detailHtml = detailHtml;`,
  vm.createContext(context)
);

const { RecipeBoxListCard, STYLES, cookSteps, detailHtml } = context;

const count = (markup, needle) => markup.split(needle).length - 1;
const has = (markup, text, message) =>
  assert.ok(markup.includes(text), message || `missing ${JSON.stringify(text)}`);
const hasNot = (markup, text, message) =>
  assert.ok(!markup.includes(text), message || `unexpected ${JSON.stringify(text)}`);

const recipeState = (steps) => ({
  entity_id: "sensor.lasagne",
  attributes: {
    integration: "recipe_box",
    title: "Lasagne",
    source_url: "https://example.org/lasagne",
    servings: 4,
    ingredients: ["500 g Hackfleisch", "2 Zwiebeln"],
    instructions: steps,
  },
});

const hassFor = (language, steps) => ({
  language,
  states: {
    "sensor.lasagne": recipeState(steps),
    "sensor.recipe_box": { entity_id: "sensor.recipe_box", attributes: { plan: [] } },
  },
});

const steps = [
  "Ofen auf 200 Grad vorheizen.",
  "Bolognese 25 Minuten köcheln lassen.",
  "Schichten und 30 Minuten backen.",
];

const cardFor = (language) => {
  const card = new RecipeBoxListCard();
  card.setConfig({});
  card._selected = "sensor.lasagne";
  card.hass = hassFor(language, steps);
  return card;
};

// 1. Steps are trimmed and empty entries disappear.
assert.deepEqual(
  JSON.parse(JSON.stringify(cookSteps(recipeState([" a ", "", "b"])))),
  ["a", "b"]
);
assert.deepEqual(
  JSON.parse(JSON.stringify(cookSteps({ attributes: {} }))),
  [],
  "a recipe without steps has none"
);

// 2. The detail view offers the cook button.
const german = cardFor("de");
has(german.shadowRoot.innerHTML, 'class="cook-open" type="button"');
has(german.shadowRoot.innerHTML, ">Kochen<");

// 3. A recipe without steps and the print view keep it out.
const withoutButton = detailHtml(recipeState([]), {}, new Set(), 4, {
  entityId: "sensor.lasagne",
  cook: true,
});
hasNot(withoutButton, 'class="cook-open"');
const printed = detailHtml(recipeState(steps), { forPrint: true }, new Set(), 4, {
  entityId: "sensor.lasagne",
  cook: true,
});
hasNot(printed, 'class="cook-open"', "printing has no cooking mode");

// 4. The overlay shows the current step and the progress.
const card = cardFor("de");
card._cookOpen = true;
card._cookIndex = 1;
card._render();
const second = card.shadowRoot.innerHTML;
has(second, 'class="cook-backdrop"');
has(second, 'role="dialog" aria-modal="true"');
has(second, "2 / 3");
has(second, "Bolognese 25 Minuten köcheln lassen.");
has(second, 'data-minutes="25"', "a step with a duration keeps its timer");
has(second, 'class="cook-prev" type="button"', "the first step is not the second");
has(second, 'class="cook-next" type="button">Weiter →');
has(second, 'class="cook-ingredients" hidden');
has(second, 'aria-expanded="false"', "the ingredient sheet starts closed");

// 5. The ingredient sheet opens with the same ticks as the detail view.
card._cookIngredients = true;
card._render();
const withIngredients = card.shadowRoot.innerHTML;
hasNot(withIngredients, 'class="cook-ingredients" hidden');
has(withIngredients, 'aria-expanded="true"');
has(withIngredients, 'class="ingredients"');
has(withIngredients, "2 Zwiebeln", "the scaled ingredient list is shown");

// 6. First step: back is disabled, last step offers "Fertig".
card._cookIngredients = false;
card._cookIndex = 0;
card._render();
const first = card.shadowRoot.innerHTML;
has(first, 'class="cook-prev" type="button" disabled');
has(first, "1 / 3");
card._cookIndex = 2;
card._render();
has(card.shadowRoot.innerHTML, ">Fertig<");
hasNot(card.shadowRoot.innerHTML, ">Weiter →");

// 7. Steps move forward and back and close at the end.
const stepper = cardFor("de");
stepper._cookOpen = true;
stepper._cookIndex = 0;
stepper._render = () => {};
stepper._cookStep(1);
assert.equal(stepper._cookIndex, 1, "next moves one step");
stepper._cookStep(-1);
assert.equal(stepper._cookIndex, 0, "back moves one step");
stepper._cookIndex = 2;
stepper._cookStep(1);
assert.equal(stepper._cookOpen, false, "next on the last step finishes");

// 8. The wake lock is requested while cooking and released afterwards.
const wakes = { requested: [], released: 0 };
context.navigator.wakeLock = {
  request: async (type) => {
    wakes.requested.push(type);
    return {
      release: async () => {
        wakes.released += 1;
      },
      addEventListener() {},
    };
  },
};
/* A macrotask boundary also drains the microtasks of the card's own realm. */
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

const main = async () => {
  const locked = cardFor("de");
  locked._openCook();
  await tick();
  assert.equal(locked._cookOpen, true);
  assert.deepEqual(wakes.requested, ["screen"], "screen stays awake");
  has(locked.shadowRoot.innerHTML, 'class="cook-backdrop"');
  locked._closeCook();
  await tick();
  assert.equal(locked._cookOpen, false);
  assert.equal(wakes.released, 1, "the wake lock is released on close");
  hasNot(locked.shadowRoot.innerHTML, 'class="cook-backdrop"');

  // 9. A browser without wake lock still opens the cooking mode.
  context.navigator.wakeLock = undefined;
  const plain = cardFor("de");
  plain._openCook();
  assert.equal(plain._cookOpen, true, "no wake lock, no error");
  plain._closeCook();

  // 10. Keys: Escape leaves, arrows move (wired on the document).
  has(source, 'event.key === "Escape"');
  has(source, 'event.key === "ArrowRight"');
  has(source, 'event.key === "ArrowLeft"');
  has(source, "this._closeCook()");
  has(source, "this._cookStep(1)");
  has(source, "this._cookStep(-1)");
  has(source, 'this.shadowRoot.querySelector("button.cook-open")');
  has(source, "open.focus()", "the focus returns to the cook button");

  // 11. English Home Assistant gets English labels.
  const english = cardFor("en");
  has(english.shadowRoot.innerHTML, ">Cook<");
  english._cookOpen = true;
  english._cookIndex = 2;
  english._render();
  has(english.shadowRoot.innerHTML, ">Done<");

  // 12. The overlay is a full screen layer and respects reduced motion.
  has(STYLES, ".cook-backdrop { position: fixed; inset: 0;");
  has(STYLES, "min-height: 48px", "the step buttons stay tappable");
  has(
    STYLES,
    "padding-bottom: calc(16px + env(safe-area-inset-bottom, 0px))",
    "the next button clears the system navigation bar"
  );
  has(
    STYLES,
    "height: 100%; min-height: 0",
    "the overlay fills the visible area, not 100vh"
  );
  has(STYLES, "@media (prefers-reduced-motion: reduce)");
  has(STYLES, ".cook-ingredients[hidden] { display: none; }");

  assert.equal(
    count(german.shadowRoot.innerHTML, 'class="cook-open"'),
    1,
    "one cook button per detail view"
  );
  console.log("card_cook_test: 33 checks passed");
};

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
