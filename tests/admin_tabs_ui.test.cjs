const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const { JSDOM } = require('jsdom');

const NAMES = ['courses', 'people', 'applications'];

function load(hash = '') {
  const tabs = NAMES.map(name => `<button id="tab-${name}" role="tab" aria-controls="panel-${name}"></button>`).join('');
  const panels = NAMES.map(name => `<div id="panel-${name}"></div>`).join('');
  const { window } = new JSDOM(`<div class="admin-tabs">${tabs}</div>${panels}`,
    { url: `https://app.test/admin-dashboard${hash}`, runScripts: 'outside-only' });
  window.eval(fs.readFileSync('frontend_shared/static/admin_tabs.js', 'utf8'));
  const get = id => window.document.getElementById(id);
  return {
    window,
    tab: name => get(`tab-${name}`),
    shown: () => NAMES.filter(name => !get(`panel-${name}`).hidden),
    selected: () => NAMES.filter(name => get(`tab-${name}`).getAttribute('aria-selected') === 'true' && get(`tab-${name}`).tabIndex === 0),
  };
}

test('the first section opens unless the address names another', () => {
  assert.deepEqual(load().shown(), ['courses']);
  assert.deepEqual(load('#unknown').shown(), ['courses']);
  const page = load('#applications');
  assert.deepEqual(page.shown(), ['applications']);
  assert.deepEqual(page.selected(), ['applications']);
});

test('choosing a tab shows its section, and Back returns', async () => {
  const page = load();
  page.tab('people').click();
  assert.deepEqual(page.shown(), ['people']);
  assert.equal(page.window.location.hash, '#people');
  const back = new Promise(resolve => page.window.addEventListener('popstate', resolve));
  page.window.history.back();
  await back;
  assert.deepEqual(page.shown(), ['courses']);
});

test('arrow, Home and End keys move between tabs', () => {
  const page = load();
  for (const [from, key, to] of [['courses', 'ArrowLeft', 'applications'], ['applications', 'ArrowRight', 'courses'],
    ['courses', 'End', 'applications'], ['applications', 'Home', 'courses'], ['courses', 'ArrowRight', 'people']]) {
    page.tab(from).dispatchEvent(new page.window.KeyboardEvent('keydown', { key }));
    assert.deepEqual(page.selected(), [to]);
    assert.equal(page.window.document.activeElement, page.tab(to));
  }
});

test('the badges add imported and manual totals once both are known', () => {
  const { window } = load();
  const names = ['courses', 'modules', 'assignments'];
  window.document.body.insertAdjacentHTML('beforeend', names.map(name => `<strong id="count-${name}"></strong>`).join(''));
  const badges = () => names.map(name => window.document.getElementById(`count-${name}`).textContent);
  // Scripts run by jsdom's eval keep strict-mode functions to themselves, so call it in the same eval.
  window.eval(`${fs.readFileSync('frontend_shared/static/admin_tabs.js', 'utf8')}; window.showAdminCounts = showAdminCounts;`);
  window.showAdminCounts('manual', { courses: 1, modules: 2, assignments: 3 });
  assert.deepEqual(badges(), ['–', '–', '–']);
  window.showAdminCounts('lms', { courses: 100, modules: 954, assignments: 1926 });
  assert.deepEqual(badges(), ['101', '956', '1,929']);
  window.showAdminCounts('lms', null);
  assert.deepEqual(badges(), ['–', '–', '–']);
});
