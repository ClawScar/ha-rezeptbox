/* Tests for importing recipes from a file.
 *
 * The data tab offers a file picker. JSON travels as text, a Paprika
 * collection or a PDF as base64; the card only reads the file and the
 * integration parses it. Files above 8 MB are refused with a hint to the
 * service call with a server-side path.
 *
 * Run with: node tests/card_import_file_test.js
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
  }
  ,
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

/* A file reader double: the card only uses readAsText and readAsDataURL. */
const reading = { text: "", dataUrl: "", error: null };
context.FileReader = class {
  readAsText() {
    if (reading.error) {
      this.error = reading.error;
      if (this.onerror) this.onerror();
      return;
    }
    this.result = reading.text;
    if (this.onload) this.onload();
  }
  readAsDataURL() {
    if (reading.error) {
      this.error = reading.error;
      if (this.onerror) this.onerror();
      return;
    }
    this.result = reading.dataUrl;
    if (this.onload) this.onload();
  }
};

vm.runInContext(
  `${source}
this.RecipeBoxListCard = RecipeBoxListCard;`,
  vm.createContext(context)
);

const { RecipeBoxListCard } = context;

const count = (markup, needle) => markup.split(needle).length - 1;
const has = (markup, text, message) =>
  assert.ok(markup.includes(text), message || `missing ${JSON.stringify(text)}`);

const recipeState = {
  entity_id: "sensor.lasagne",
  attributes: {
    integration: "recipe_box",
    title: "Lasagne",
    source_url: "https://example.org/lasagne",
    ingredients: ["2 Zwiebeln"],
  },
};

const hassFor = (language) => ({
  language,
  states: {
    "sensor.lasagne": recipeState,
    "sensor.recipe_box": {
      entity_id: "sensor.recipe_box",
      attributes: { plan: [], groups: ["Familie"] },
    },
  },
});

const cardFor = (language = "de") => {
  const card = new RecipeBoxListCard();
  card.setConfig({});
  card._tab = "data";
  card._tabAuto = false;
  card.hass = hassFor(language);
  return card;
};

const file = (name, type = "", size = 1024) => ({ name, type, size });

const main = async () => {
  // 1. The data tab offers the file import and explains the path route.
  const german = cardFor("de");
  const markup = german.shadowRoot.innerHTML;
  has(markup, "Aus Datei importieren");
  has(markup, 'class="recipe-file-input" type="file"');
  has(markup, ".json,.paprikarecipes,.pdf");
  has(markup, "8 MB");
  has(markup, "recipe_box.import_recipe_file");
  has(markup, "path");

  // 2. English gets English wording.
  const english = cardFor("en");
  has(english.shadowRoot.innerHTML, "Import from a file");

  // 3. A JSON file is read as text and sent as text.
  const calls = [];
  const notes = [];
  const card = cardFor("de");
  card._hass = {
    ...hassFor("de"),
    callService: async (domain, service, data, target, notifyOnError, response) => {
      calls.push({ domain, service, data, response });
      return {
        context: {},
        response: { imported: 2, failed: 1, total: 3, format: "mealie", errors: ["Rezept 3: kein Titel"] },
      };
    },
  };
  card.dispatchEvent = (event) => {
    notes.push(event.detail.message);
    return true;
  };

  reading.text = '{"recipes":[]}';
  await card._importRecipeFile(file("mealie.json", "application/json"));
  assert.equal(calls.length, 1);
  assert.equal(calls[0].service, "import_recipe_file");
  assert.equal(calls[0].data.content, '{"recipes":[]}');
  assert.equal(calls[0].data.encoding, "text");
  assert.equal(calls[0].data.filename, "mealie.json");
  assert.deepEqual(
    JSON.parse(JSON.stringify(calls[0].data.groups)),
    [],
    "no group chosen, none assigned"
  );
  assert.equal(calls[0].response, true, "the card reads the response");
  assert.equal(card._importingFile, false, "the picker is usable again");
  assert.ok(
    notes.some((message) => message.includes("2 von 3")),
    "imported and total are reported"
  );
  assert.ok(
    notes.some((message) => message.includes("Rezept 3: kein Titel")),
    "the first error is shown"
  );

  // 4. A chosen import group travels with the call.
  calls.length = 0;
  card._importGroup = "Familie";
  await card._importRecipeFile(file("backup.json", "application/json"));
  assert.deepEqual(
    JSON.parse(JSON.stringify(calls[0].data.groups)),
    ["Familie"]
  );
  card._importGroup = "";

  // 5. A Paprika collection is read as base64 without the data URL prefix.
  calls.length = 0;
  reading.dataUrl = "data:application/octet-stream;base64,QUJD";
  await card._importRecipeFile(file("Sammlung.paprikarecipes"));
  assert.equal(calls[0].data.encoding, "base64");
  assert.equal(calls[0].data.content, "QUJD", "only the payload is sent");
  assert.equal(calls[0].data.filename, "Sammlung.paprikarecipes");

  // 6. A PDF takes the same way.
  calls.length = 0;
  reading.dataUrl = "data:application/pdf;base64,JVBERi0=";
  await card._importRecipeFile(file("Karten.pdf", "application/pdf"));
  assert.equal(calls[0].data.encoding, "base64");
  assert.equal(calls[0].data.content, "JVBERi0=");

  // 7. Files above 8 MB never leave the browser.
  calls.length = 0;
  notes.length = 0;
  await card._importRecipeFile(file("riesig.json", "application/json", 9 * 1024 * 1024));
  assert.equal(calls.length, 0, "no service call for a huge file");
  assert.ok(
    notes.some((message) => message.includes("zu groß")),
    "the reason names the limit"
  );

  // 8. A read error is reported instead of a broken call.
  calls.length = 0;
  notes.length = 0;
  reading.error = new Error("kaputt");
  reading.text = "";
  await card._importRecipeFile(file("defekt.json", "application/json"));
  reading.error = null;
  assert.equal(calls.length, 0);
  assert.ok(
    notes.some((message) => message.includes("fehlgeschlagen")),
    "a failed read says so"
  );

  // 9. The picker is wired to the new method and stays out of the way.
  has(source, 'querySelector("input.recipe-file-input")');
  has(source, "this._importRecipeFile(chosen)");
  has(source, '"import_recipe_file"');
  has(source, "readFileAs(file, isJson ? \"text\" : \"base64\")");
  has(source, "base64FromDataUrl(raw)");
  assert.equal(
    count(german.shadowRoot.innerHTML, 'class="recipe-file-input"'),
    1,
    "one picker in the data tab"
  );

  console.log("card_import_file_test: 30 checks passed");
};

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
