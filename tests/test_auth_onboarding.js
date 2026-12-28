const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = readFileSync(path.join(__dirname, "..", "frontend_shared", "static", "auth.js"), "utf8");

async function submit(page, user) {
  const form = {
    elements: {
      email: { value: "user@example.test" },
      password: { value: "password" },
      username: { value: "student" },
    },
    dataset: {},
    querySelector: () => ({}),
    addEventListener: (_, listener) => { form.submit = listener; },
    reportValidity: () => true,
    setAttribute() {},
    removeAttribute() {},
    reset() {},
  };
  const location = { search: "", assign: (value) => { location.destination = value; } };
  const context = {
    document: {
      body: { dataset: { page } },
      getElementById: (id) => {
        if (id === "form-status") return {};
        if (id === "login-form" || id === "username-form") return form;
        return null;
      },
    },
    window: { location },
    URLSearchParams,
    fetch: async (url) => ({
      ok: true,
      json: async () => url.endsWith("/auth/csrf") ? { csrf_token: "token" } : { user },
    }),
  };
  vm.runInNewContext(source, context);
  await form.submit({ preventDefault() {} });
  return location.destination;
}

test("login uses learning completion and preserves username priority", async () => {
  assert.equal(await submit("login", {
    roles: ["student"], username_completed: true, learning_preferences_completed: false,
  }), "/preferences");
  assert.equal(await submit("login", {
    roles: ["student"], username_completed: false, learning_preferences_completed: false,
  }), "/choose-username");
  assert.equal(await submit("login", {
    roles: ["student"], learning_preferences_completed: true, preferences_completed: false,
  }), "/dashboard");
  assert.equal(await submit("login", {
    roles: ["student"], preferences_completed: false,
  }), "/preferences");
});

test("username submission resumes learning preference setup", async () => {
  assert.equal(await submit("choose-username", {
    roles: ["student"], learning_preferences_completed: false,
  }), "/preferences");
  assert.equal(await submit("choose-username", {
    roles: ["student"], learning_preferences_completed: true,
  }), "/dashboard");
});
