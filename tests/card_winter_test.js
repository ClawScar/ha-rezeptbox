/* Tests for the December decoration above the recipe list.
 *
 * The band is decoration only: it appears in December, carries no controls,
 * stays hidden from screen readers and stops moving when the system asks for
 * less motion.
 *
 * Run with: node tests/card_winter_test.js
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

const context = {
  console: { info() {} },
  HTMLElement: class {
    attachShadow() {
      return {};
    }
  },
  customElements: { get: () => undefined, define: () => {} },
  window: { customCards: [] },
  setTimeout: () => 0,
  clearTimeout: () => {},
};

vm.runInContext(
  `${source}
this.winterDecorHtml = winterDecorHtml;
this.isDecember = isDecember;
this.STYLES = STYLES;`,
  vm.createContext(context)
);

const december = new Date(2026, 11, 1);
const november = new Date(2026, 10, 30);
const january = new Date(2027, 0, 1);

// 1. Only December gets the decoration, not the months around it.
assert.equal(context.isDecember(december), true);
assert.equal(context.isDecember(november), false);
assert.equal(context.isDecember(january), false);
assert.equal(context.winterDecorHtml(november), "");
assert.equal(context.winterDecorHtml(january), "");

// 2. The band shows falling snow, a tree and two presents.
const decor = context.winterDecorHtml(december);
assert.match(decor, /class="winter-decor"/);
assert.match(decor, /aria-hidden="true"/);
const flakes = decor.match(/class="winter-flake"/g) || [];
assert.ok(flakes.length >= 10, "a full snowfall, not a single flake");
assert.match(decor, /class="winter-tree"/);
assert.equal(
  (decor.match(/class="winter-gift"/g) || []).length,
  2,
  "two presents"
);
assert.doesNotMatch(decor, /<button|<input|tabindex/, "no controls in the decoration");
assert.doesNotMatch(decor, /winter-decor[^>]*style=/, "the band carries no inline style");

// 3. Every flake has its own lane and speed, so the snow does not fall as one
//    block, and all of them start mid-flight instead of waiting for a delay.
const lefts = [...decor.matchAll(/class="winter-flake"[^>]*left:(\d+)%/g)].map(
  (match) => Number(match[1])
);
assert.equal(new Set(lefts).size, lefts.length, "one lane per flake");
assert.ok(
  new Set(
    [...decor.matchAll(/animation-duration:([\d.]+)s/g)].map(
      (match) => match[1]
    )
  ).size > 1,
  "flakes fall at different speeds"
);
assert.equal(
  (decor.match(/animation-delay:-/g) || []).length,
  flakes.length,
  "snow is already falling on the first frame"
);

// 4. The styles hold the band quiet in print and under reduced motion.
assert.match(context.STYLES, /\.winter-decor \{/);
assert.match(
  context.STYLES,
  /@media \(prefers-reduced-motion: reduce\) \{ \.winter-flake \{ animation: none;/,
  "reduced motion stops the snow"
);
assert.match(
  context.STYLES,
  /@media print \{[^@]*\.winter-decor \{ display: none !important;/,
  "the decoration stays out of printouts"
);

// 5. The list card asks for the decoration while it renders.
assert.match(
  source,
  /<ha-card>\s*\n\s*\$\{winterDecorHtml\(\)\}/,
  "the list card inserts the winter band above its content"
);

console.log("card_winter_test: ok");
