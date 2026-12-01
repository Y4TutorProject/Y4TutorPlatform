const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function screen() {
  const values = {};
  const calls = [];
  const form = {
    elements: Object.fromEntries(["visual", "auditory", "reading_writing", "kinesthetic"]
      .map((key, index) => {
        values[`value-${key}`] = { textContent: String(index ? 10 : 0) };
        return [key, { value: String(index ? 10 : 0), events: {},
          addEventListener(event, callback) { this.events[event] = callback; } }];
      })),
    events: {},
    addEventListener(event, callback) { this.events[event] = callback; },
  };
  const status = { focus() {} };
  const context = vm.createContext({
    document: {
      body: { dataset: { page: "preferences" } },
      getElementById(id) {
        return id === "form-status" ? status : id === "preferences-form" ? form : values[id];
      },
    },
    fetch: (...args) => { calls.push(args); },
  });
  vm.runInContext(
    fs.readFileSync(path.join(__dirname, "../frontend_shared/static/auth.js"), "utf8"),
    context,
  );
  return { calls, form, values };
}

test("Moving a slider updates its displayed value", () => {
  const ui = screen();
  ui.form.elements.visual.value = "7";
  ui.form.elements.visual.events.input();
  assert.equal(ui.values["value-visual"].textContent, "7");
});

test("Preference form submission remains a native browser POST", () => {
  const ui = screen();
  assert.equal(ui.form.events.submit, undefined);
  assert.equal(ui.calls.length, 0);
});
