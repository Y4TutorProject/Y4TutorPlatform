const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const { JSDOM } = require('jsdom');

const list = (role, testButtons) => `<p id="sessions-status"></p><ul id="sessions-list" ${testButtons ? 'data-test-buttons' : ''} data-role="${role}" data-csrf="token"></ul>`;
const DIALOG = `<dialog id="request-dialog"><form id="request-form" data-csrf="token"><h2 id="request-title"></h2>
  <select id="request-module" name="moduleId"></select><input name="start" type="datetime-local">
  <select name="minutes"><option value="90" selected>1.5 hours</option></select><p id="request-status"></p>
  <button type="button" id="request-cancel">Cancel</button><button type="submit">Send request</button></form></dialog>`;
const CHAT = `<button id="chat-c1" data-other-user-id="t1" data-display-name="tutor"></button>
  <div id="chat-session" hidden><span id="chat-session-status"></span><button id="chat-request-session" hidden>Request session</button></div>`;
const hours = count => new Date(Date.now() + count * 3600000).toISOString();
const item = (changes = {}) => ({
  id: 'p1', role: 'student', otherUserId: 't1', displayName: '<b>tutor</b>', moduleName: '<img src=x>', price: 2500, status: 'open',
  startTime: hours(72), endTime: hours(73), session: null, payment: null, ...changes,
});
const booked = (changes = {}) => item({
  status: 'confirmed', session: { status: 'booked' }, payment: { status: 'held' }, ...changes });
const cancelled = (payment, changes = {}) => item({
  status: 'confirmed', session: { status: 'cancelled', cancelledBy: 'student' }, payment, ...changes });
const settle = () => new Promise(resolve => setTimeout(resolve, 10));

async function load(sessions, { confirm = true, fail = false, search = '', role = sessions[0]?.role || 'student', chat = false, modules = [], testButtons = false } = {}) {
  const posts = [], questions = [], timers = [];
  const { window } = new JSDOM(`<body>${chat ? CHAT : list(role, testButtons)}${DIALOG}</body>`, { runScripts: 'outside-only', url: `http://localhost/dashboard${search}` });
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; };
  window.Element.prototype.scrollIntoView = () => {};
  window.confirm = question => { questions.push(question); return confirm; };
  window.setTimeout = callback => { timers.push(callback); return timers.length; };
  window.fetch = async (url, options = {}) => {
    if (options.method === 'POST') {
      posts.push({ url, token: options.headers['X-CSRFToken'], body: JSON.parse(options.body) });
      if (fail) return { ok: false, status: 409, json: async () => ({ error: 'Too late' }) };
      return { ok: true, json: async () => ({ url: 'http://localhost/dashboard#pay' }) };
    }
    if (url.endsWith('/auth/csrf')) return { ok: true, json: async () => ({ csrf_token: 'users-token' }) };
    return { ok: true, json: async () => url.endsWith('/modules') ? { modules } : { sessions } };
  };
  window.eval(['auth.js', 'sessions.js', 'session_request.js'].map(file =>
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

test('a student can pay for or decline an accepted request', async () => {
  const page = await load([item()]);
  assert.equal(page.document.querySelector('#sessions-list img, #sessions-list b'), null);
  assert.deepEqual(page.labels(), ['Pay €25.00', 'Decline']);
  await page.click('Pay €25.00');
  assert.deepEqual(page.posts, [{ url: '/api/dashboard/proposals/p1/pay', token: 'token', body: {} }]);
  assert.equal(page.window.location.hash, '#pay');
});

test('a tutor can only withdraw an open offer', async () => {
  const page = await load([item({ role: 'tutor' })]);
  assert.deepEqual(page.labels(), ['Withdraw']);
  await page.click('Withdraw');
  assert.equal(page.posts[0].url, '/api/dashboard/proposals/p1/close');
});

test('a tutor accepts a request by setting a price', async () => {
  const page = await load([item({ role: 'tutor', status: 'requested', price: null })]);
  assert.deepEqual(page.labels(), ['Accept', 'Decline']);
  assert.doesNotMatch(page.text(), /€0/);
  await page.click('Accept');
  assert.equal(page.posts.length, 0); // no price yet
  page.document.querySelector('.session-price input').value = '19.99';
  await page.click('Accept');
  assert.deepEqual(page.posts[0], { url: '/api/dashboard/proposals/p1/accept', token: 'token', body: { price: 1999 } });
});

test('a student waits for the tutor and can cancel the request', async () => {
  const page = await load([item({ status: 'requested', price: null })]);
  assert.match(page.text(), /Waiting for the tutor/);
  assert.deepEqual(page.labels(), ['Cancel request']);
});

test('each dashboard shows only its own side', async () => {
  const page = await load([item(), item({ id: 'p2', role: 'tutor' })], { role: 'tutor' });
  assert.deepEqual(page.labels(), ['Withdraw']);
});

async function sendRequest(page) {
  const form = page.document.getElementById('request-form');
  form.elements.namedItem('start').value = '2999-12-01T10:00';
  form.dispatchEvent(new page.window.Event('submit', { cancelable: true }));
  await settle();
}

test('a request from a tutor card is sent with UTC times', async () => {
  const page = await load([]);
  page.window.openSessionRequest({ id: 't1', name: '<b>tutor</b>' }, [{ id: 'm1', name: '<i>Databases</i>' }]);
  assert.equal(page.document.getElementById('request-dialog').open, true);
  assert.equal(page.document.querySelector('#request-dialog b, #request-dialog i'), null);
  await sendRequest(page);
  const start = new Date('2999-12-01T10:00');
  assert.deepEqual(page.posts, [{ url: '/api/dashboard/proposals', token: 'token', body: {
    tutorId: 't1', moduleId: 'm1', startTime: start.toISOString(),
    endTime: new Date(start.getTime() + 90 * 60000).toISOString(),
  } }]);
  assert.equal(page.document.getElementById('request-dialog').open, false);
});

test('a refused request keeps the dialog open with the reason', async () => {
  const page = await load([], { fail: true });
  page.window.openSessionRequest({ id: 't1', name: 'tutor' }, [{ id: 'm1', name: 'Databases' }]);
  await sendRequest(page);
  assert.equal(page.document.getElementById('request-dialog').open, true);
  assert.equal(page.document.getElementById('request-status').textContent, 'Too late');
});

async function openChat(sessions, options) {
  const page = await load(sessions, { chat: true, ...options });
  page.document.dispatchEvent(new page.window.CustomEvent('chat-opened', { detail: { chatId: 'c1' } }));
  await settle();
  return { ...page, button: page.document.getElementById('chat-request-session'),
    status: () => page.document.getElementById('chat-session-status').textContent };
}

test('a chat shows the current session instead of the request button', async () => {
  for (const [session, expected] of [
    [booked(), /^Session booked/],
    [item(), /^Ready to pay/],
    [item({ status: 'requested' }), /^Session requested/],
  ]) {
    const page = await openChat([session]);
    assert.equal(page.button.hidden, true);
    assert.match(page.status(), expected);
  }
});

test('a chat offers a request when nothing is booked with that person', async () => {
  for (const session of [
    booked({ otherUserId: 't2' }), booked({ role: 'tutor' }), booked({ startTime: hours(-1) }),
    cancelled({ status: 'refunded' }), item({ status: 'closed' }),
  ]) assert.equal((await openChat([session])).button.hidden, false);

  const page = await openChat([], { modules: [{ id: 'm1', name: 'Databases' }] });
  page.button.click();
  await settle();
  assert.equal(page.document.getElementById('request-dialog').open, true);

  const notTutor = await openChat([]);
  notTutor.button.click();
  await settle();
  assert.match(notTutor.status(), /does not tutor any of your modules/);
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
  assert.equal(tutor.posts.length, 0); // the first click asks why
  await tutor.click('Send to admins');
  assert.equal(tutor.posts.length, 0);
  assert.match(tutor.text(), /Write what happened first/);
  tutor.document.querySelector('.session-message textarea').value = ' They cancelled an hour before. ';
  await tutor.click('Send to admins');
  assert.deepEqual(tutor.posts[0], { url: '/api/moderation/help-tickets/session-disputes', token: 'users-token',
    body: { sessionId: 'p1', message: 'They cancelled an hour before.' } });
});

const done = (payment, role = 'student') => booked({ role, session: { status: 'completed' }, payment });

test('a student can report a problem during the dispute period', async () => {
  const held = { status: 'held', disputeEndsAt: hours(20) };
  const page = await load([done(held)]);
  assert.deepEqual(page.labels(), ['Tip your tutor', 'Report a problem']);
  await page.click('Report a problem');
  assert.match(page.text(), /payment is held until they decide/);
  page.document.querySelector('.session-message textarea').value = 'The tutor never joined.';
  await page.click('Send to admins');
  assert.deepEqual(page.posts[0], { url: '/api/moderation/help-tickets/session-disputes', token: 'users-token',
    body: { sessionId: 'p1', message: 'The tutor never joined.' } });
  assert.deepEqual((await load([done(held, 'tutor')], { role: 'tutor' })).labels(), []);
  assert.deepEqual((await load([done(held, 'tutor')], { role: 'tutor' })).labels(), []);
  assert.deepEqual((await load([done({ status: 'held', disputeEndsAt: hours(-1) })])).labels(), ['Tip your tutor']);
});

test('a student tips after a completed session', async () => {
  const page = await load([done({ status: 'payout_due', disputeEndsAt: hours(-1), tip: null })]);
  assert.equal(page.document.querySelector('.session-price').hidden, true);
  await page.click('Tip your tutor');
  assert.match(page.text(), /Tip \(€1 to €100\)\. All of it goes to your tutor, less the card fee/);
  const amount = page.document.querySelector('.session-price input');
  amount.value = '0.5';
  await page.click('Pay tip');
  assert.deepEqual(page.posts, []);  // below the minimum
  amount.value = '5';
  await page.click('Pay tip');
  assert.deepEqual(page.posts, [{ url: '/api/dashboard/sessions/p1/tip', token: 'token', body: { amount: 500 } }]);
  assert.equal(page.window.location.hash, '#pay');

  // An unpaid tip can be tried again. A paid one is shown to both people.
  const unpaid = { status: 'held', disputeEndsAt: hours(5), tip: { amount: 500, status: 'awaiting_payment' } };
  assert.deepEqual((await load([done(unpaid)])).labels(), ['Tip your tutor', 'Report a problem']);
  for (const [status, role, expected] of [
    ['payout_due', 'student', /You tipped €5\.00\. Thank you!/],
    ['payout_due', 'tutor', /The student tipped you €5\.00\. It is added to your next payout/],
    ['paid_out', 'tutor', /The student tipped you €5\.00\. It was paid out to you/]]) {
    const page = await load([done({ status: 'payout_due', disputeEndsAt: hours(-1), tip: { amount: 500, status } }, role)], { role });
    assert.match(page.text(), expected);
    assert.deepEqual(page.labels(), []);
  }
  for (const payment of [{ status: 'refunded', disputeEndsAt: hours(-1) }, { status: 'disputed', disputeEndsAt: hours(5) },
    { status: 'held' }]) {
    assert.ok(!(await load([done(payment)])).labels().includes('Tip your tutor'));
  }
});

test('returning from paying a tip waits for it', async () => {
  const page = await load([done({ status: 'payout_due', disputeEndsAt: hours(-1), tip: { amount: 500, status: 'awaiting_payment' } })],
    { search: '?tipped=p1' });
  assert.match(page.document.getElementById('sessions-status').textContent, /Checking your payment/);
  assert.equal(page.timers.length, 1);
});

test('the tutor accepts or rejects a complaint', async () => {
  const review = { status: 'complaint_review', complaintReviewEndsAt: hours(20) };
  const student = await load([done(review)]);
  assert.match(student.text(), /Your tutor has until .* If they do not answer, you are refunded/);
  assert.deepEqual(student.labels(), []);

  const tutor = await load([done(review, 'tutor')], { role: 'tutor' });
  assert.match(tutor.text(), /read it on the Help page/);
  assert.deepEqual(tutor.labels(), ['Accept and refund', 'Reject']);
  await tutor.click('Accept and refund');
  assert.match(tutor.questions[0], /Refund the student €25\.00 in full/);
  assert.deepEqual(tutor.posts[0], { url: '/api/moderation/help-tickets/session-disputes/answer', token: 'users-token',
    body: { sessionId: 'p1', accept: true } });

  const rejecting = await load([done(review, 'tutor')], { role: 'tutor' });
  await rejecting.click('Reject');
  rejecting.document.querySelector('.session-message textarea').value = 'I was there.';
  await rejecting.click('Send to admins');
  assert.deepEqual(rejecting.posts[0].body, { sessionId: 'p1', accept: false, message: 'I was there.' });
});

test('a dispute and its outcome are explained to both people', async () => {
  for (const [payment, role, expected] of [
    [{ status: 'disputed', disputeKind: 'complaint' }, 'student', /Your tutor rejected your complaint, so an admin will decide.*reply on the Help page/],
    [{ status: 'disputed', disputeKind: 'complaint' }, 'tutor', /You rejected the student's complaint/],
    [{ status: 'chargeback' }, 'student', /Your bank is disputing this payment/],
    [{ status: 'chargeback' }, 'tutor', /The student's bank is disputing this payment, so it is on hold/],
    [{ status: 'charged_back' }, 'tutor', /The student's bank took this payment back/],
    [{ status: 'refunded', refundReason: 'complaint_accepted' }, 'student', /Your tutor accepted your complaint\. Your payment was refunded/],
    [{ status: 'refund_pending', refundReason: 'complaint_unanswered' }, 'tutor', /You did not answer the student's complaint in time/],
    [{ status: 'refunded', disputeDecision: { outcome: 'refund' } }, 'student', /refunded in full\. Your payment was refunded/],
    [{ status: 'partial_refund_pending', disputeDecision: { outcome: 'partial_refund', refundAmount: 1000 } }, 'tutor', /refunded €10\.00 and the tutor is paid the rest\. The refund is being made/],
    [{ status: 'payout_due', disputeDecision: { outcome: 'pay_tutor' } }, 'tutor', /the tutor is paid\. See Payouts/],
  ]) {
    const page = await load([done(payment, role)], { role });
    assert.match(page.text(), expected);
    assert.deepEqual(page.labels(), []);
  }
  const cancelledForTutor = await load([cancelled({ status: 'payout_due', disputeDecision: { outcome: 'pay_tutor' } }, { role: 'tutor' })]);
  assert.match(cancelledForTutor.text(), /Cancelled by the student\. An admin decided the tutor is paid/);
});

test('each state is explained', async () => {
  for (const [session, expected] of [
    [item({ payment: { status: 'confirming' } }), /Payment received/],
    [item({ status: 'failed', payment: { status: 'refunded' } }), /could not be booked\. Your payment was refunded/],
    [cancelled({ status: 'refunded' }), /Cancelled by the student\. Your payment was refunded/],
    [cancelled({ status: 'disputed' }), /on hold until an admin decides/],
    [item({ status: 'closed', closedBy: 'tutor' }), /The tutor turned this down or cancelled it/],
    [item({ startTime: hours(-1) }), /not booked in time/],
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

test('test buttons complete a session and skip the dispute period in development only', async () => {
  // The tutor's card, which has no Report a problem button.
  const completed = booked({ role: 'tutor', session: { status: 'completed' }, payment: { status: 'held', disputeEndsAt: hours(20) } });
  for (const [session, label, url] of [
    [booked({ startTime: hours(-1) }), 'Test: complete now', '/api/dashboard/sessions/p1/test-complete'],
    [completed, 'Test: skip dispute period', '/api/dashboard/sessions/p1/test-skip-dispute'],
  ]) {
    assert.deepEqual((await load([session], { role: session.role })).labels(), []);
    const page = await load([session], { testButtons: true, role: session.role });
    assert.deepEqual(page.labels(), [label]);
    await page.click(label);
    assert.equal(page.posts[0].url, url);
  }
  assert.match((await load([completed], { role: 'tutor' })).text(), /held until the dispute period ends/);
});

test('the tutor is pointed to their payouts', async () => {
  const payment = { status: 'payout_due', amount: 2500 };
  const page = await load([booked({ role: 'tutor', session: { status: 'completed' }, payment })]);
  assert.match(page.text(), /See Payouts/);
});
