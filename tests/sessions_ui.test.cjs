const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const { JSDOM } = require('jsdom');

const PAGE = `<form id="offer-form"><select name="studentId"><option value="s1">student</option></select>
  <select name="moduleId"><option value="m1">Databases</option></select><input name="start" type="datetime-local">
  <select name="minutes"><option value="90" selected>1.5 hours</option></select><input name="price" type="number">
  <button type="submit">Send offer</button><p id="offer-status"></p></form>
  <p id="sessions-status"></p><ul id="sessions-list" data-csrf="token"></ul>`;
const hours = count => new Date(Date.now() + count * 3600000).toISOString();
const item = (changes = {}) => ({
  id: 'p1', role: 'student', displayName: '<b>tutor</b>', moduleName: '<img src=x>', price: 2500, status: 'open',
  startTime: hours(72), endTime: hours(73), session: null, payment: null, ...changes,
});
const booked = (changes = {}) => item({
  status: 'confirmed', session: { status: 'booked' }, payment: { status: 'held' }, ...changes });
const cancelled = (payment, changes = {}) => item({
  status: 'confirmed', session: { status: 'cancelled', cancelledBy: 'student' }, payment, ...changes });
const settle = () => new Promise(resolve => setTimeout(resolve, 10));

async function load(sessions, { confirm = true, fail = false, search = '' } = {}) {
  const posts = [], questions = [], timers = [];
  const { window } = new JSDOM(`<body>${PAGE}</body>`, { runScripts: 'outside-only', url: `http://localhost/sessions${search}` });
  window.confirm = question => { questions.push(question); return confirm; };
  window.setTimeout = callback => { timers.push(callback); return timers.length; };
  window.fetch = async (url, options = {}) => {
    if (options.method === 'POST') {
      posts.push({ url, token: options.headers['X-CSRFToken'], body: JSON.parse(options.body) });
      if (fail) return { ok: false, status: 409, json: async () => ({ error: 'Too late' }) };
      return { ok: true, json: async () => ({ url: 'http://localhost/sessions#pay' }) };
    }
    return { ok: true, json: async () => ({ sessions }) };
  };
  window.eval(['auth.js', 'sessions.js'].map(file =>
    fs.readFileSync(`frontend_shared/static/${file}`, 'utf8').replace('"use strict";', '')).join('\n'));
  if (window.document.readyState !== 'loading') window.document.dispatchEvent(new window.Event('DOMContentLoaded'));
  await settle();
  const { document } = window;
  const buttons = () => [...document.querySelectorAll('#sessions-list button')];
  return {
    window, document, posts, questions, timers,
    labels: () => buttons().map(button => button.textContent),
    text: () => document.getElementById('sessions-list').textContent,
    click: async label => { buttons().find(button => button.textContent === label).click(); await settle(); },
  };
}

test('a student can pay for or decline an offer', async () => {
  const page = await load([item()]);
  assert.equal(page.document.querySelector('#sessions-list img, #sessions-list b'), null);
  assert.deepEqual(page.labels(), ['Accept and pay €25.00', 'Decline']);
  await page.click('Accept and pay €25.00');
  assert.deepEqual(page.posts, [{ url: '/api/dashboard/proposals/p1/pay', token: 'token', body: {} }]);
  assert.equal(page.window.location.hash, '#pay');
});

test('a tutor can only withdraw an open offer', async () => {
  const page = await load([item({ role: 'tutor' })]);
  assert.deepEqual(page.labels(), ['Withdraw offer']);
  await page.click('Withdraw offer');
  assert.equal(page.posts[0].url, '/api/dashboard/proposals/p1/close');
});

test('a new offer is sent in cents with UTC times', async () => {
  const page = await load([]);
  const form = page.document.getElementById('offer-form');
  form.elements.namedItem('start').value = '2999-12-01T10:00';
  form.elements.namedItem('price').value = '19.99';
  form.dispatchEvent(new page.window.Event('submit', { cancelable: true }));
  await settle();
  const start = new Date('2999-12-01T10:00');
  assert.deepEqual(page.posts[0].body, {
    studentId: 's1', moduleId: 'm1', price: 1999,
    startTime: start.toISOString(), endTime: new Date(start.getTime() + 90 * 60000).toISOString(),
  });
  assert.equal(page.document.getElementById('offer-status').textContent, 'Offer sent.');
});

test('cancelling explains the refund first', async () => {
  for (const [changes, expected] of [
    [{}, /You will get a full refund/],
    [{ startTime: hours(5) }, /your tutor can dispute the refund/],
    [{ role: 'tutor', startTime: hours(5) }, /The student gets a full refund/],
  ]) {
    const page = await load([booked(changes)], { confirm: false });
    await page.click('Cancel session');
    assert.match(page.questions[0], expected);
    assert.equal(page.posts.length, 0);
  }
  const started = await load([booked({ startTime: hours(-1) })]);
  assert.deepEqual(started.labels(), []);
});

test('only the tutor answers a late refund', async () => {
  const review = { status: 'refund_review', refundReviewEndsAt: hours(20) };
  const student = await load([cancelled(review)]);
  assert.match(student.text(), /unless your tutor disputes it/);
  assert.deepEqual(student.labels(), []);
  const tutor = await load([cancelled(review, { role: 'tutor' })]);
  assert.deepEqual(tutor.labels(), ['Accept refund', 'Dispute refund']);
  await tutor.click('Dispute refund');
  assert.deepEqual(tutor.posts[0], { url: '/api/dashboard/sessions/p1/refund', token: 'token', body: { accept: false } });
});

test('each state is explained', async () => {
  for (const [session, expected] of [
    [item({ payment: { status: 'confirming' } }), /Payment received/],
    [item({ status: 'failed', payment: { status: 'refunded' } }), /could not be booked\. Your payment was refunded/],
    [cancelled({ status: 'refunded' }), /Cancelled by the student\. Your payment was refunded/],
    [cancelled({ status: 'disputed' }), /on hold until an admin decides/],
    [item({ status: 'declined' }), /declined this offer/],
    [item({ startTime: hours(-1) }), /not paid for in time/],
    [booked({ session: { status: 'completed' } }), /Completed/],
  ]) {
    const page = await load([session]);
    assert.match(page.text(), expected);
    assert.deepEqual(page.labels(), []);
  }
});

test('the page refreshes only while something is in progress', async () => {
  assert.equal((await load([item({ payment: { status: 'confirming' } })])).timers.length, 1);
  assert.equal((await load([booked()])).timers.length, 0);
  const unpaid = item({ payment: { status: 'awaiting_payment' } });
  assert.equal((await load([unpaid])).timers.length, 0);
  const returned = await load([unpaid], { search: '?paid=p1' });
  assert.equal(returned.timers.length, 1);
  assert.equal(returned.document.getElementById('sessions-status').textContent, 'Checking your payment…');
});

test('a refused change shows the reason and can be tried again', async () => {
  const page = await load([booked()], { fail: true });
  await page.click('Cancel session');
  assert.equal(page.document.querySelector('.session-error').textContent, 'Too late');
  assert.equal(page.document.querySelector('#sessions-list button').disabled, false);
});
