const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const { JSDOM } = require('jsdom');

const read = file => fs.readFileSync(path.join(__dirname, '../frontend_shared/static', file), 'utf8');
const settle = () => new Promise(resolve => setTimeout(resolve, 20));
const MONEY = { sessions: 2, tips: 0, charged: 5000, cardFees: 154, accountFee: 246, payoutFee: 25, platformShare: 690, amount: 3885 };
const summary = changes => ({ account: 'ready', available: MONEY, minimum: 100, clearing: 0,
  nextAutomatic: '2027-01-15T00:00:00+00:00', updating: false, payouts: [], ...changes });

async function load(data, { testButtons = false, confirm = true, fail = false } = {}) {
  const dom = new JSDOM(`<body><section id="payouts" data-csrf="token" ${testButtons ? 'data-test-buttons' : ''}>
    <p id="payouts-status"></p><div id="payouts-content"></div></section></body>`,
    { runScripts: 'outside-only', url: 'http://localhost/dashboard' });
  const { window } = dom;
  const posts = [];
  window.confirm = () => confirm;
  window.fetch = async (url, options = {}) => {
    if (options.method !== 'POST') return { ok: true, json: async () => data };
    posts.push({ url, token: options.headers['X-CSRFToken'], body: JSON.parse(options.body) });
    return fail ? { ok: false, status: 409, json: async () => ({ error: 'Changed' }) }
      : { ok: true, json: async () => ({ url: 'http://localhost/dashboard#setup' }) };
  };
  window.eval(['auth.js', 'payouts.js'].map(read).join('\n'));
  window.document.dispatchEvent(new window.Event('DOMContentLoaded'));
  await settle();
  const buttons = () => [...window.document.querySelectorAll('button')];
  return { window, posts, text: () => window.document.body.textContent, labels: () => buttons().map(item => item.textContent),
    click: async label => { buttons().find(item => item.textContent === label).click(); await settle(); } };
}

test('a tutor sees the breakdown and can take the money out', async () => {
  const page = await load(summary());
  assert.match(page.text(), /Card fees-€1\.54Monthly account fee-€2\.46Platform share-€6\.90Payout fee-€0\.25You get€38\.85/);
  assert.match(page.text(), /15th of every month.*once per payout/);
  assert.deepEqual(page.labels(), ['Take out €38.85 now']);
  await page.click('Take out €38.85 now');
  assert.deepEqual(page.posts, [{ url: '/api/dashboard/payouts', token: 'token', body: { amount: 3885 } }]);
});

test('nothing is sent unless the tutor confirms', async () => {
  const page = await load(summary(), { confirm: false });
  await page.click('Take out €38.85 now');
  assert.deepEqual(page.posts, []);
  assert.deepEqual(page.labels(), ['Take out €38.85 now']);
});

test('a refused payout shows why', async () => {
  const page = await load(summary(), { fail: true });
  await page.click('Take out €38.85 now');
  assert.match(page.text(), /Changed/);
});

test('a tutor sets up payouts first', async () => {
  for (const [account, label] of [['none', 'Set up payouts'], ['incomplete', 'Continue payout setup']]) {
    const page = await load(summary({ account }));
    assert.deepEqual(page.labels(), [label]);
    await page.click(label);
    assert.equal(page.posts[0].url, '/api/dashboard/payouts/setup');
    assert.equal(page.window.location.hash, '#setup');
  }
});

test('small, clearing and past amounts are explained', async () => {
  const past = { ...MONEY, id: 'p', status: 'sent', automatic: true, createdAt: '2026-12-15T00:00:00+00:00' };
  const page = await load(summary({ available: { ...MONEY, amount: 40 }, clearing: 2500, payouts: [past] }));
  assert.deepEqual(page.labels(), []);
  assert.match(page.text(), /Payouts start at €1\.00/);
  assert.match(page.text(), /€25\.00 in payments is still clearing/);
  assert.match(page.text(), /€38\.85 · Monthly · Sent/);
  assert.match((await load(summary({ available: null }))).text(), /Nothing to take out yet/);
});

test('the monthly payout can be tested in development', async () => {
  const page = await load(summary(), { testButtons: true });
  await page.click('Test: pay out as if the 15th');
  assert.equal(page.posts[0].url, '/api/dashboard/payouts/test-automatic');
});

test('tips are shown apart from sessions, with no platform share', async () => {
  const page = await load(summary({ available: { ...MONEY, sessions: 1, tips: 500, charged: 3000 } }));
  assert.match(page.text(), /1 session€25\.00Tips, with no platform share€5\.00/);
});

test('money owed after a chargeback is explained and taken off', async () => {
  const page = await load(summary({ owed: 1200, available: { ...MONEY, owedBack: 1200, amount: 2685 } }));
  assert.match(page.text(), /you owe €12\.00\. It comes off your next payouts/);
  assert.match(page.text(), /Taken back after chargebacks-€12\.00You get€26\.85/);
});
