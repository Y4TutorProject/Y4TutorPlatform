const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const { JSDOM } = require('jsdom');

const AT = '2026-12-07T10:00:00Z';
const REPORT = {
  id: 'r1', reportedUserId: 'u1', reportedUsername: 'tutor', collegeId: 'c1', level: 'college', status: 'open', canAct: true,
  reportCount: 1, reasons: ['spam'], reports: [], notes: [], history: [], createdAt: AT, updatedAt: AT, resolution: null,
};
const TICKETS = `<section id="tickets" data-scope="college"><select id="ticket-status-filter"><option value="">All</option></select>
  <p id="tickets-status"></p><ul id="ticket-list"></ul><div id="ticket-detail" tabindex="-1" hidden></div></section>`;
const settle = () => new Promise(resolve => setTimeout(resolve, 10));

async function load(script, body, reply) {
  const posts = [];
  const { window } = new JSDOM(`<body>${body}</body>`, { runScripts: 'outside-only', url: 'http://localhost/' });
  window.console.warn = () => {};
  window.fetch = async (url, options = {}) => {
    if (url.endsWith('/auth/csrf')) return { ok: true, json: async () => ({ csrf_token: 'token' }) };
    if (options.method === 'POST') posts.push({ url, token: options.headers['X-CSRFToken'], body: JSON.parse(options.body) });
    const data = reply(url, options);
    return data ? { ok: true, json: async () => data } : { ok: false, status: 503, json: async () => ({ error: 'Unavailable' }) };
  };
  window.eval(['auth.js', script].map(file => fs.readFileSync(`frontend_shared/static/${file}`, 'utf8').replace('"use strict";', '')).join('\n'));
  if (window.document.readyState !== 'loading') window.document.dispatchEvent(new window.Event('DOMContentLoaded'));
  await settle();
  const click = async text => {
    [...window.document.querySelectorAll('button')].find(button => button.textContent.includes(text)).click();
    await settle();
  };
  return { window, document: window.document, posts, click };
}

async function openReport(report = REPORT) {
  const page = await load('tickets.js', TICKETS, url => {
    if (url.includes('help-tickets')) return { tickets: [] };
    return url.split('?')[0].endsWith('/tickets') ? { tickets: [report] } : report;
  });
  await page.click('tutor');
  page.choose = value => {
    const select = page.document.getElementById('ticket-user-action');
    select.value = value;
    select.dispatchEvent(new page.window.Event('change'));
  };
  return page;
}

test('a mute needs a message and sends how long it lasts', async () => {
  const { document, posts, click, choose } = await openReport();
  const message = document.getElementById('ticket-user-message');
  const days = document.getElementById('ticket-mute-days');
  assert.equal(message.parentElement.hidden, true);
  choose('mute');
  assert.equal(message.parentElement.hidden, false);
  assert.equal(days.parentElement.hidden, false);
  await click('Resolve');
  assert.equal(posts.length, 0);
  assert.match(document.querySelector('.ticket-action-status').textContent, /Write a message to tutor/);
  message.value = ' Stop spamming. ';
  days.value = '7';
  await click('Resolve');
  assert.deepEqual(posts[0].body, { status: 'resolved', note: '', action: 'mute', userMessage: 'Stop spamming.', muteDays: 7 });
});

test('a warning sends its message without a length', async () => {
  const { document, posts, click, choose } = await openReport();
  choose('warn');
  assert.equal(document.getElementById('ticket-mute-days').parentElement.hidden, true);
  document.getElementById('ticket-user-message').value = 'Be polite.';
  await click('Resolve');
  assert.deepEqual(posts[0].body, { status: 'resolved', note: '', action: 'warn', userMessage: 'Be polite.' });
});

test('suspending asks first', async () => {
  const { window, posts, click, choose } = await openReport();
  choose('suspend');
  window.confirm = () => false;
  await click('Resolve');
  assert.equal(posts.length, 0);
  window.confirm = () => true;
  await click('Resolve');
  assert.deepEqual(posts[0].body, { status: 'resolved', note: '', action: 'suspend' });
});

test('a resolved ticket and the history say what happened', async () => {
  const resolution = { byUsername: 'admin', byId: 'a1', action: 'warn', userMessage: '<b>Be polite</b>', suspendedUser: false, at: AT };
  const history = [{ id: 'r0', status: 'resolved', reportCount: 1, reasons: ['spam'], createdAt: AT, resolution: { action: 'mute', mutedUntil: AT } }];
  const { document } = await openReport({ ...REPORT, status: 'resolved', resolution, history });
  const detail = document.getElementById('ticket-detail');
  assert.match(detail.textContent, /Resolved by admin and warned tutor/);
  assert.match(detail.textContent, /<b>Be polite<\/b>/);
  assert.match(document.querySelector('.ticket-history').textContent, /Muted/);
});

const NOTICES = '<div id="moderation-notices" hidden></div>';

test('warnings and mutes are shown, and a warning can be acknowledged', async () => {
  const { document, posts, click } = await load('moderation_notices.js', NOTICES, (url, options) =>
    options.method === 'POST' ? { acknowledged: true }
      : { warnings: [{ id: 'w1', message: '<img src=x>', createdAt: AT }], mute: { message: 'Spam', expiresAt: AT } });
  const area = document.getElementById('moderation-notices');
  assert.equal(area.hidden, false);
  assert.equal(area.querySelector('img'), null);
  assert.match(area.textContent, /can't send messages until.*Spam.*warning from an admin.*<img src=x>/);
  await click('I understand');
  assert.deepEqual(posts, [{ url: '/api/moderation/sanctions/me/w1/acknowledge', token: 'token', body: {} }]);
  assert.equal(area.children.length, 1);
});

test('nothing is shown without notices or when moderation is down', async () => {
  for (const reply of [() => ({ warnings: [], mute: null }), () => null]) {
    const { document } = await load('moderation_notices.js', NOTICES, reply);
    assert.equal(document.getElementById('moderation-notices').hidden, true);
  }
});
