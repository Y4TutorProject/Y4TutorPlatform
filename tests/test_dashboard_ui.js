const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

class Element {
    constructor(tag) {
        this.tagName = tag;
        this.children = [];
        this.attributes = {};
        this.dataset = {};
        this.textContent = "";
        this.value = "";
    }

    append(...children) { children.forEach(child => { if (child instanceof Element) child.parent = this; }); this.children.push(...children); }
    replaceChildren(...children) { this.children = []; this.append(...children); }
    remove() { if (this.parent) this.parent.children = this.parent.children.filter(child => child !== this); }
    setAttribute(name, value) { this.attributes[name] = value; }
    getAttribute(name) { return this.attributes[name]; }
    addEventListener(name, callback) { this[name] = callback; }
    scrollIntoView() {}
    querySelector(selector) { return selector === ".module-name" ? this.name : null; }
    get childElementCount() { return this.children.length; }
}

function dashboard(fetch, csrf = "page-token") {
    const buttons = ["module-1", "module-2"].map((id, index) => {
        const button = new Element("button");
        button.dataset.module = id;
        button.name = new Element("span");
        button.name.textContent = `Module ${index + 1}`;
        return button;
    });
    const results = new Element("div");
    const selected = new Element("p");
    const document = {
        addEventListener: (_, callback) => callback(),
        querySelectorAll: () => buttons,
        getElementById: id => ({ "tutor-results": results, "selected-module": selected })[id] || null,
        createElement: tag => new Element(tag),
        querySelector: selector => selector === "[data-csrf]" ? { dataset: { csrf } } : null
    };
    const code = fs.readFileSync(path.join(__dirname, "..", "frontend_shared", "static", "dashboard.js"), "utf8");
    vm.runInNewContext(code, { document, fetch, console: { error() {} } });
    return { buttons, results, selected };
}

test("request proposals show only proposing tutors using dashboard cards", async () => {
    const button = new Element("button");
    button.dataset = { url: "/requests/r1/proposals", moduleId: "m1", moduleName: "Maths" };
    const panel = new Element("section");
    const results = new Element("div");
    const label = new Element("p");
    const cards = [];
    const document = {
        addEventListener: (_, callback) => callback(),
        querySelectorAll: () => [button],
        getElementById: id => ({
            "request-proposals": panel, "request-proposals-results": results,
            "request-proposals-module": label,
        })[id],
        createElement: tag => new Element(tag),
    };
    const fetch = async url => ({
        ok: true,
        json: async () => url === "/requests/r1/proposals"
            ? [{ tutorId: "t1", status: "Pending" }]
            : { tutors: [{ id: "t1", username: "Tutor" }, { id: "t2" }] },
    });
    const code = fs.readFileSync(path.join(__dirname, "..", "frontend_shared", "static", "request_proposals.js"), "utf8");
    vm.runInNewContext(code, {
        document, fetch, console, createDashboardTutorCard: (tutor, module) => {
            cards.push({ tutor, module });
            return new Element("article");
        },
    });
    await button.click();
    assert.equal(cards.length, 1);
    assert.equal(cards[0].tutor.id, "t1");
    assert.equal(cards[0].module.id, "m1");
    assert.equal(results.children[0].children[0].children[0].textContent, "Proposal status: Pending");
    assert.equal(button.getAttribute("aria-expanded"), "true");
    assert.equal(results.getAttribute("aria-busy"), "false");
});

test("renders tutor cards and preference pills", async () => {
    const ui = dashboard(async url => {
        assert.equal(url, "/api/dashboard/get_tutors?module_id=module-1");
        return { ok: true, json: async () => ({ tutors: [{
            username: "<Tutor>",
            preferences: { teaching: {
                styles: { visual: 8, reading_writing: 5 },
                availability: "morning",
                location: "online"
            } },
            teaching_preferences_completed: true
        }] }) };
    });
    await ui.buttons[0].click();
    assert.equal(ui.buttons[0].attributes["aria-pressed"], "true");
    assert.equal(ui.selected.textContent, "Module 1");
    const card = ui.results.children[0].children[0];
    assert.equal(card.children[0].children[1].children[0].textContent, "<Tutor>");
    assert.equal(card.children[1].children[0].textContent, "TEACHING PREFERENCES");
    assert.deepEqual(card.children[1].children[1].children.map(chip => chip.textContent), [
        "Visual \u00b7 8/10", "Reading & writing \u00b7 5/10"
    ]);
    assert.equal(card.children[2].children[0].disabled, false);
    assert.equal(ui.results.attributes["aria-busy"], "false");
});

test("unset teaching preferences show an empty state instead of zero ratings", async () => {
    const ui = dashboard(async () => ({ ok: true, json: async () => ({ tutors: [{
        username: "Tutor", similarity: null, teaching_preferences_completed: false,
        preferences: { teaching: { styles: { visual: 0 }, availability: "morning", location: "online" } }
    }] }) }));
    await ui.buttons[0].click();
    const card = ui.results.children[0].children[0];
    assert.equal(card.children[0].children.length, 2);
    assert.equal(card.children[1].children[1].textContent,
        "Teaching preferences not set yet. Match unavailable.");
});

test("renders empty and failure states", async () => {
    const ui = dashboard(async url => url.endsWith("module-1")
        ? { ok: true, json: async () => ({ tutors: [] }) }
        : { ok: false, status: 502 });
    await ui.buttons[0].click();
    assert.equal(ui.results.children[0].children[0].textContent, "No tutors found");
    await ui.buttons[1].click();
    assert.equal(ui.results.children[0].children[0].textContent, "Couldn't load tutors");
    assert.equal(ui.buttons[0].attributes["aria-pressed"], "false");
    assert.equal(ui.results.attributes["aria-busy"], "false");
});

test("ignores an older response after selecting another module", async () => {
    let finishFirst;
    const ui = dashboard(url => url.endsWith("module-1")
        ? new Promise(resolve => { finishFirst = resolve; })
        : Promise.resolve({ ok: true, json: async () => ({ tutors: [] }) }));
    const first = ui.buttons[0].click();
    await ui.buttons[1].click();
    finishFirst({ ok: true, json: async () => ({ tutors: [{ username: "Outdated" }] }) });
    await first;
    assert.equal(ui.selected.textContent, "Module 2");
    assert.equal(ui.results.children[0].children[0].textContent, "No tutors found");
});

// Ratings and reviews on tutor cards (YGPT-128)

function tutorWith(rating) {
    return { id: "t/1", username: "Tutor", teaching_preferences_completed: true,
        preferences: { teaching: { styles: { visual: 8 } } }, ...(rating === undefined ? {} : { rating }) };
}

test("a tutor card shows the average rating and how many reviews", async () => {
    const ui = dashboard(async () => ({ ok: true, json: async () => ({ tutors: [
        tutorWith({ count: 12, average: 4.25 }), tutorWith({ count: 1, average: 5 }),
        tutorWith({ count: 0, average: null }), tutorWith()] }) }));
    await ui.buttons[0].click();
    const lines = ui.results.children[0].children.map(card => card.children[0].children[1].children[1]);
    assert.equal(lines[0].textContent, "\u2605 4.3 out of 5 \u00b7 12 reviews");
    assert.equal(lines[1].textContent, "\u2605 5.0 out of 5 \u00b7 1 review");
    assert.equal(lines[2].textContent, "No reviews yet");
    assert.equal(lines[3], undefined); // reviews couldn't be loaded, so no rating line
    const actionLabels = ui.results.children[0].children.map(card => card.children[2].children.map(b => b.textContent));
    assert.deepEqual(actionLabels[0], ["Message tutor", "Request session", "Read reviews"]);
    assert.deepEqual(actionLabels[2], ["Message tutor", "Request session"]);
});

test("Read reviews opens the reviews on the card, loading them once", async () => {
    const asked = [];
    const ui = dashboard(async url => {
        asked.push(url);
        if (url.includes("/reviews")) return { ok: true, json: async () => ({ reviews: [
            { rating: 4, reviewerName: "<b>sam</b>", createdAt: "2026-12-20T10:00:00+00:00", comment: "Very clear" },
            { rating: 2, reviewerName: "lee", createdAt: "2026-12-21T10:00:00+00:00", comment: null }] }) };
        return { ok: true, json: async () => ({ tutors: [tutorWith({ count: 2, average: 3 })] }) };
    });
    await ui.buttons[0].click();
    const card = ui.results.children[0].children[0];
    const button = card.children[2].children[2];
    const panel = card.children[3];
    assert.equal(panel.hidden, true);
    await button.click();
    assert.equal(asked[1], "/api/dashboard/users/t%2F1/reviews?as=tutor");
    assert.equal(panel.hidden, false);
    assert.equal(button.attributes["aria-expanded"], "true");
    assert.equal(button.textContent, "Hide reviews");
    const [first, second] = panel.children[0].children;
    assert.equal(first.children[0].children[0].textContent, "\u2605\u2605\u2605\u2605\u2606");
    assert.match(first.children[0].children[1].textContent, /^4 out of 5 \u00b7 <b>sam<\/b> \u00b7 /);
    assert.equal(first.children[1].textContent, "Very clear");
    assert.equal(second.children.length, 1); // no comment
    await button.click();
    assert.equal(panel.hidden, true);
    assert.equal(button.textContent, "Read reviews");
    await button.click();
    assert.equal(asked.length, 2); // not loaded again
});

test("reviews that fail to load say so and are tried again", async () => {
    let fail = true;
    const ui = dashboard(async url => url.includes("/reviews")
        ? (fail ? { ok: false, status: 502 } : { ok: true, json: async () => ({ reviews: [] }) })
        : { ok: true, json: async () => ({ tutors: [tutorWith({ count: 1, average: 4 })] }) });
    await ui.buttons[0].click();
    const card = ui.results.children[0].children[0];
    const [button, panel] = [card.children[2].children[2], card.children[3]];
    await button.click();
    assert.match(panel.children[0].textContent, /^Couldn't load the reviews/);
    fail = false;
    await button.click();
    await button.click();
    assert.equal(panel.children[0].textContent, "No reviews yet.");
});

// Reporting a review (YGPT-89)

async function openReviews(onPost) {
    const posts = [];
    const ui = dashboard(async (url, options = {}) => {
        if (options.method === "POST") { posts.push({ url, options }); return onPost(); }
        if (url.includes("/reviews")) return { ok: true, json: async () => ({ reviews: [
            { id: "r1", rating: 1, reviewerName: "sam", createdAt: "2026-12-20T10:00:00+00:00", comment: "Bad", canReport: true },
            { id: "r2", rating: 5, reviewerName: "me", createdAt: "2026-12-21T10:00:00+00:00", comment: null, canReport: false }] }) };
        return { ok: true, json: async () => ({ tutors: [tutorWith({ count: 2, average: 3 })] }) };
    });
    await ui.buttons[0].click();
    const card = ui.results.children[0].children[0];
    await card.children[2].children[2].click();
    const [first, second] = card.children[3].children[0].children;
    return { first, second, posts };
}

test("only reviews someone can report have a Report button", async () => {
    const { first, second } = await openReviews();
    assert.equal(first.children[0].children[2].textContent, "Report");
    assert.equal(second.children[0].children.length, 2);
});

test("Report opens a form under the review and sends the reason and details", async () => {
    const { first, posts } = await openReviews(async () => ({ ok: true, json: async () => ({ reported: true }) }));
    const open = first.children[0].children[2];
    await open.click();
    assert.equal(open.hidden, true);
    assert.equal(open.attributes["aria-expanded"], "true");
    const form = first.children[2];
    assert.equal(form.children[0].textContent, "Why are you reporting this review?");
    assert.deepEqual(form.children[1].children.map(option => option.textContent), ["Harassment", "Spam", "Inappropriate", "Something else"]);
    form.children[1].value = "inappropriate";
    form.children[3].value = "  Personal remarks ";
    await form.children[4].children[0].click();
    assert.equal(posts[0].url, "/api/dashboard/reviews/r1/report");
    assert.equal(posts[0].options.headers["X-CSRFToken"], "page-token");
    assert.deepEqual(JSON.parse(posts[0].options.body), { reason: "inappropriate", details: "Personal remarks" });
    assert.equal(form.children[0].textContent, "Thanks. Your report was sent to the admins.");
});

test("a refused report says why and can be sent again", async () => {
    const { first } = await openReviews(async () => ({ ok: false, status: 409, json: async () => ({ error: "You have already reported this" }) }));
    await first.children[0].children[2].click();
    const form = first.children[2];
    const send = form.children[4].children[0];
    await send.click();
    assert.equal(form.children[5].textContent, "You have already reported this");
    assert.equal(send.disabled, false);
});

test("Cancel closes the report form", async () => {
    const { first } = await openReviews();
    const open = first.children[0].children[2];
    await open.click();
    await first.children[2].children[4].children[1].click();
    assert.equal(first.children.length, 2);
    assert.equal(open.hidden, false);
    assert.equal(open.attributes["aria-expanded"], "false");
});

// Reviews on the profile (YGPT-89)

async function profile(role, reply) {
    const urls = [];
    const section = new Element("section");
    section.dataset.userId = "me-1";
    section.dataset.role = role;
    const summary = new Element("p");
    const body = new Element("div");
    const document = {
        addEventListener: (_, callback) => callback(),
        querySelectorAll: () => [],
        getElementById: id => ({ "profile-reviews": section, "profile-reviews-summary": summary, "profile-reviews-body": body })[id] || null,
        createElement: tag => new Element(tag),
        querySelector: () => ({ dataset: { csrf: "t" } })
    };
    const code = fs.readFileSync(path.join(__dirname, "..", "frontend_shared", "static", "dashboard.js"), "utf8");
    vm.runInNewContext(code, { document, console: { error() {} }, fetch: async url => { urls.push(url); return reply(); } });
    await new Promise(resolve => setTimeout(resolve, 0));
    return { urls, section, summary, body };
}

test("a tutor's profile shows the reviews students gave them, each reportable", async () => {
    const { urls, summary, body, section } = await profile("tutor", () => ({ ok: true, json: async () => ({
        reviews: [{ id: "r1", rating: 4, reviewerName: "sam", createdAt: "2026-12-20T10:00:00+00:00", comment: "Clear", canReport: true },
                  { id: "r2", rating: 2, createdAt: "2026-12-19T10:00:00+00:00", comment: null, canReport: true }],
        summary: { count: 2, average: 3 } }) }));
    assert.deepEqual(urls, ["/api/dashboard/users/me-1/reviews?as=tutor"]);
    assert.equal(summary.textContent, "\u2605 3.0 out of 5 from 2 students");
    const [first, second] = body.children[0].children;
    assert.match(first.children[0].children[1].textContent, /^4 out of 5 · sam · /);
    assert.equal(first.children[1].textContent, "Clear");
    assert.match(second.children[0].children[1].textContent, /^2 out of 5 · A student · /);
    assert.equal(first.children[0].children[2].textContent, "Report");
    assert.equal(section.attributes["aria-busy"], "false");
});

test("a student's profile shows tutors' reviews, or says how they get some", async () => {
    const { urls, summary, body } = await profile("student", () => ({ ok: true, json: async () => ({ reviews: [], summary: { count: 0, average: null } }) }));
    assert.deepEqual(urls, ["/api/dashboard/users/me-1/reviews?as=student"]);
    assert.equal(summary.textContent, "");
    assert.equal(body.children[0].textContent, "No reviews yet. Your tutors can review you for 14 days after each completed session.");
});

test("the profile says when reviews can't be loaded", async () => {
    const { body } = await profile("student", () => ({ ok: false, status: 502, json: async () => ({}) }));
    assert.equal(body.children[0].textContent, "Couldn't load your reviews. Refresh the page to try again.");
});
