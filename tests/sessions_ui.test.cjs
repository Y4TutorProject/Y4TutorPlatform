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

async function load(sessions, { confirm = true, fail = false, search = '', role = sessions[0]?.role || 'student', chat = false, modules = [], testButtons = false, windows = null, reviewsDown = false } = {}) {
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
    if (url.endsWith('/reviews/pending')) {
      if (reviewsDown) return { ok: false, status: 502, json: async () => ({ error: 'This is unavailable right now. Try again soon.' }) };
      if (windows) return { ok: true, json: async () => ({ windows }) };
    }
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

// test('a request from a tutor card is sent with UTC times', async () => {
//   const page = await load([]);
//   page.window.openSessionRequest({ id: 't1', name: '<b>tutor</b>' }, [{ id: 'm1', name: '<i>Databases</i>' }]);
//   assert.equal(page.document.getElementById('request-dialog').open, true);
//   assert.equal(page.document.querySelector('#request-dialog b, #request-dialog i'), null);
//   await sendRequest(page);
//   const start = new Date('2999-12-01T10:00');
//   assert.deepEqual(page.posts, [{ url: '/api/dashboard/proposals', token: 'token', body: {
//     tutorId: 't1', moduleId: 'm1', startTime: start.toISOString(),
//     endTime: new Date(start.getTime() + 90 * 60000).toISOString(),
//   } }]);
//   assert.equal(page.document.getElementById('request-dialog').open, false);
// });

// test('a refused request keeps the dialog open with the reason', async () => {
//   const page = await load([], { fail: true });
//   page.window.openSessionRequest({ id: 't1', name: 'tutor' }, [{ id: 'm1', name: 'Databases' }]);
//   await sendRequest(page);
//   assert.equal(page.document.getElementById('request-dialog').open, true);
//   assert.equal(page.document.getElementById('request-status').textContent, 'Too late');
// });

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

// test('a chat offers a request when nothing is booked with that person', async () => {
//   for (const session of [
//     booked({ otherUserId: 't2' }), booked({ role: 'tutor' }), booked({ startTime: hours(-1) }),
//     cancelled({ status: 'refunded' }), item({ status: 'closed' }),
//   ]) assert.equal((await openChat([session])).button.hidden, false);

//   const page = await openChat([], { modules: [{ id: 'm1', name: 'Databases' }] });
//   page.button.click();
//   await settle();
//   assert.equal(page.document.getElementById('request-dialog').open, true);

//   const notTutor = await openChat([]);
//   notTutor.button.click();
//   await settle();
//   assert.match(notTutor.status(), /does not tutor any of your modules/);
// });

const FEE = { fixedFee: 200, early: 200, late: 575 };

test('cancelling explains the refund and cancellation fee first', async () => {
  for (const [changes, expected] of [
    [{ cancellationFee: FEE }, /refunded €23.00. A €2.00 cancellation fee for payment and hosting costs is kept/],
    [{ cancellationFee: FEE, startTime: hours(5) }, /It starts in less than 24 hours, so a €5.75 cancellation fee is kept, including the platform's share, and you get €19.25 back. If your tutor accepts your reason, only the €2.00 fixed fee is kept/],
    [{}, /A cancellation fee for payment and hosting costs is kept/],
    [{ role: 'tutor', startTime: hours(5) }, /The student gets a full refund/],
  ]) {
    const page = await load([booked(changes)], { confirm: false });
    await page.click('Cancel session');
    if (changes.role !== 'tutor') await page.click('Cancel anyway'); // after being offered a reschedule
    assert.match(page.questions[0], expected);
    assert.equal(page.posts.length, 0);
  }
  const started = await load([booked({ startTime: hours(-1) })]);
  assert.deepEqual(started.labels(), []);
});

test('within 14 days of booking, cancelling is free', async () => {
  const payment = { status: 'held', coolingOffEndsAt: hours(24 * 13) };
  const page = await load([booked({ cancellationFee: FEE, startTime: hours(5), payment })], { confirm: false });
  assert.match(page.text(), /You can cancel for a full refund until/);
  await page.click('Cancel session');
  await page.click('Cancel anyway');
  assert.match(page.questions[0], /You booked less than 14 days ago, so you will get a full refund. From .* a cancellation fee applies/);
  const tutor = await load([booked({ role: 'tutor', payment })]);
  assert.doesNotMatch(tutor.text(), /full refund until/);
  const over = await load([booked({ cancellationFee: FEE, payment: { status: 'held', coolingOffEndsAt: hours(-1) } })], { confirm: false });
  await over.click('Cancel session');
  await over.click('Cancel anyway');
  assert.match(over.questions[0], /A €2.00 cancellation fee/);
  const done = await load([cancelled({ status: 'refunded', refundReason: 'cooling_off' })]);
  assert.match(done.text(), /You cancelled within 14 days of booking, so you get a full refund/);
});

test('a cancellation fee refund is explained to both people', async () => {
  const refunding = await load([cancelled({ status: 'fee_refund_pending' })]);
  assert.match(refunding.text(), /The refund, less the cancellation fee, is being made/);
  const fee = { fixedFee: 200, platformFee: 375, late: true, total: 575 };
  const student = await load([cancelled({ status: 'refunded', refundReason: 'student_cancelled', cancellationFee: fee })]);
  assert.match(student.text(), /a €5.75 cancellation fee is kept, including the platform's share/);
  const tutor = await load([cancelled({ status: 'refunded', refundReason: 'student_cancelled', cancellationFee: fee }, { role: 'tutor' })]);
  assert.match(tutor.text(), /The student cancelled, so this session is not paid/);
  assert.deepEqual(tutor.labels(), []);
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
    [cancelled({ status: 'disputed' }), /on hold until they decide/],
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
  await page.click('Cancel anyway');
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

// Account review after a chargeback, and rescheduling (YGPT-147)

const held = (hold, changes = {}) => booked({ ...changes, session: { status: 'booked', hold, ...(changes.session || {}) } });

test('a held session is explained, and tutors are told not to attend 72 hours before', async () => {
  const student = await load([held({ status: 'held' })]);
  assert.match(student.text(), /Your account is under review, so this session is on hold/);
  assert.deepEqual(student.labels(), []);

  const tutor = await load([held({ status: 'held' }, { role: 'tutor' })]);
  assert.match(tutor.text(), /If it still is 72 hours before, you will be told not to attend/);
  assert.equal(tutor.document.getElementById('sessions-status').textContent, '');

  const soon = await load([held({ status: 'held', pendingChangeAt: hours(-1) }, { role: 'tutor' })]);
  assert.match(soon.text(), /Do not attend.*pending rescheduling or cancellation/);
  assert.match(soon.document.getElementById('sessions-status').textContent, /Do not attend 1 session/);
  assert.deepEqual(soon.labels(), ['Cancel session']);
});

test('a student let back in continues, reschedules or cancels for a full refund', async () => {
  const page = await load([held({ status: 'choose' }, { startTime: hours(5), endTime: hours(6) })]);
  assert.deepEqual(page.labels(), ['Continue as planned', 'Reschedule', 'Cancel session']);
  assert.match(page.text(), /Cancelling gets you a full refund/);
  await page.click('Cancel session');
  assert.match(page.questions[0], /full refund/);
  assert.equal(page.posts[0].url, '/api/dashboard/sessions/p1/cancel');
  await page.click('Continue as planned');
  assert.equal(page.posts[1].url, '/api/dashboard/sessions/p1/continue');

  const passed = await load([held({ status: 'choose' }, { startTime: hours(-5), endTime: hours(-4) })]);
  assert.deepEqual(passed.labels(), ['Reschedule', 'Cancel session']);
});

test('either person asks for a new time and the other accepts it', async () => {
  const page = await load([booked({ startTime: hours(72), endTime: hours(73.5) })]);
  assert.deepEqual(page.labels(), ['Reschedule', 'Cancel session']);
  await page.click('Reschedule');
  assert.equal(page.posts.length, 0);
  assert.equal(page.document.querySelector('input[type=datetime-local]').closest('label').hidden, false);
  await page.click('Send new time');
  assert.equal(page.posts.length, 0); // no time chosen yet
  page.document.querySelector('input[type=datetime-local]').value = '2999-01-01T10:00';
  await page.click('Send new time');
  const { url, body } = page.posts[0];
  assert.equal(url, '/api/dashboard/sessions/p1/reschedule');
  assert.equal(new Date(body.endTime) - new Date(body.startTime), 90 * 60000); // keeps its length

  const move = { proposedBy: 'student', startTime: hours(96), endTime: hours(97), at: hours(-1) };
  const tutor = await load([booked({ role: 'tutor', session: { status: 'booked', reschedule: move } })]);
  assert.match(tutor.text(), /The student asked to move this to/);
  assert.deepEqual(tutor.labels(), ['Accept new time', 'Accept at a new price', 'Propose another time', 'Decline new time', 'Cancel session']);
  await tutor.click('Accept new time');
  assert.deepEqual(tutor.posts[0], { url: '/api/dashboard/sessions/p1/reschedule/answer', token: 'token', body: { accept: true } });

  const asker = await load([booked({ session: { status: 'booked', reschedule: move } })]);
  assert.match(asker.text(), /Waiting for the tutor to answer/);
  await asker.click('Take back request');
  assert.deepEqual(asker.posts[0].body, { accept: false });
});

test('a cancellation after an account review is refunded in full', async () => {
  const done = await load([cancelled({ status: 'refunded', refundReason: 'cancelled_after_review' })]);
  assert.match(done.text(), /You cancelled after your account review, so you get a full refund/);
  const tutor = await load([cancelled({ status: 'refunded', refundReason: 'cancelled_after_review' }, { role: 'tutor' })]);
  assert.match(tutor.text(), /The student cancelled after their account review/);
});

test('before paying, the student is told the cancellation rules and the 14-day right', async () => {
  const page = await load([item({ cancellationFee: FEE })]);
  await page.click('Pay €25.00');
  assert.equal(page.questions[0], 'Book this session for €25.00?\n\nYou can cancel for free within 14 days of booking. After that:\n'
    + 'Cancellation fee: €2.00\nLate cancellation fee: €5.75 (less than 24 hours before the start)');
  assert.doesNotMatch(page.questions[0], /platform|hosting|share/);

  const noFee = await load([item()]);
  await noFee.click('Pay €25.00');
  assert.match(noFee.questions[0], /After that, a cancellation fee applies, or a late cancellation fee less than 24 hours before the start\.$/);

  const declined = await load([item()], { confirm: false });
  await declined.click('Pay €25.00');
  assert.equal(declined.posts.length, 0);
});


// Late cancellations and reschedules at a new price (decision 036)

test('a student is offered a free reschedule before cancelling', async () => {
  const page = await load([booked({ startTime: hours(72), endTime: hours(73) })]);
  await page.click('Cancel session');
  assert.match(page.text(), /Would you rather reschedule\? Moving the session is free/);
  assert.deepEqual(page.labels(), ['Reschedule instead', 'Cancel anyway', 'Back']);
  await page.click('Back');
  assert.deepEqual(page.labels(), ['Reschedule', 'Cancel session']);
  await page.click('Cancel session');
  await page.click('Reschedule instead');
  page.document.querySelector('input[type=datetime-local]').value = '2999-01-01T10:00';
  await page.click('Ask your tutor');
  assert.equal(page.posts[0].url, '/api/dashboard/sessions/p1/reschedule');
  assert.equal(page.posts[0].body.insteadOfCancelling, true);
});

test('the tutor accepts at a new price, declines or proposes another time', async () => {
  const move = { proposedBy: 'student', startTime: hours(96), endTime: hours(97), at: hours(-1), insteadOfCancelling: true, cancelAskedAt: hours(-1) };
  const page = await load([booked({ role: 'tutor', session: { status: 'booked', reschedule: move } })]);
  assert.match(page.text(), /instead of cancelling. If you decline, the session is cancelled/);
  await page.click('Accept at a new price');
  page.document.querySelector('.session-price input').value = '30';
  await page.click('Send new price');
  assert.deepEqual(page.posts[0], { url: '/api/dashboard/sessions/p1/reschedule/answer', token: 'token', body: { accept: true, price: 3000 } });
  await page.click('Decline new time');
  assert.match(page.questions[0], /The session is cancelled/);
});

test('a student pays a higher price or keeps the original time', async () => {
  const move = { proposedBy: 'student', startTime: hours(96), endTime: hours(97), at: hours(-1), tutorAccepted: true, price: 3000 };
  const page = await load([booked({ session: { status: 'booked', reschedule: move } })]);
  assert.match(page.text(), /at €30.00, instead of €25.00. You pay €30.00 and your first payment of €25.00 is refunded/);
  assert.deepEqual(page.labels(), ['Accept and pay €30.00', 'Keep the original time', 'Cancel session']);
  await page.click('Accept and pay €30.00');
  assert.equal(page.posts[0].url, '/api/dashboard/sessions/p1/reschedule/pay');
  const keeping = await load([booked({ session: { status: 'booked', reschedule: move } })]);
  await keeping.click('Keep the original time');
  assert.deepEqual(keeping.posts[0].body, { accept: false });

  const cheaper = await load([booked({ session: { status: 'booked', reschedule: { ...move, price: 2000 } } })]);
  assert.match(cheaper.text(), /The €5.00 difference is refunded/);
  assert.deepEqual(cheaper.labels(), ['Accept new time', 'Keep the original time', 'Cancel session']);
});

test('cancelling while a reschedule is waiting counts from when the student asked', async () => {
  const move = { proposedBy: 'student', startTime: hours(96), endTime: hours(97), at: hours(-48), insteadOfCancelling: true, cancelAskedAt: hours(-48) };
  const page = await load([booked({ startTime: hours(5), endTime: hours(6), cancellationFee: FEE, session: { status: 'booked', reschedule: move } })], { confirm: false });
  assert.match(page.text(), /If it is not agreed before the start, the session is cancelled/);
  await page.click('Cancel session');
  assert.match(page.questions[0], /refunded €23.00/); // asked two days before, so not late
});

test('the tutor lets a late cancellation go or asks for part of the payment', async () => {
  const review = { status: 'refund_review', amount: 2500, refundReviewEndsAt: hours(20), cancellationFee: { fixedFee: 200, platformFee: 375, late: true, total: 575 } };
  const student = await load([cancelled(review)]);
  assert.match(student.text(), /Otherwise you get €19.25 back/);
  assert.deepEqual(student.labels(), []);
  const tutor = await load([cancelled(review, { role: 'tutor' })]);
  assert.match(tutor.text(), /up to half \(€12.50\)/);
  assert.deepEqual(tutor.labels(), ['Let it go', 'Ask for part of the payment']);
  await tutor.click('Let it go');
  assert.match(tutor.questions[0], /The student gets €23.00 back/);
  assert.deepEqual(tutor.posts[0], { url: '/api/dashboard/sessions/p1/refund', token: 'token', body: { accept: true } });
  await tutor.click('Ask for part of the payment');
  tutor.document.querySelector('.session-message textarea').value = 'They did not answer my messages.';
  await tutor.click('Send to admins');
  assert.equal(tutor.posts[1].url, '/api/moderation/help-tickets/session-disputes');

  const waived = await load([cancelled({ status: 'refunded', refundReason: 'student_cancelled', cancellationFee: { fixedFee: 200, platformFee: 0, total: 200, waivedByTutor: true } })]);
  assert.match(waived.text(), /your tutor accepted your reason, so only the €2.00 fixed fee is kept/);
});

// Reviews after a completed session (YGPT-86, YGPT-87)

const completed = (changes = {}) => item({
  status: 'confirmed', startTime: hours(-3), endTime: hours(-2), session: { status: 'completed' }, payment: null, ...changes });
const reviewWindow = (changes = {}) => ({ sessionId: 'p1', role: 'student', otherUserId: 't1', closesAt: hours(300), ...changes });

test('a student is asked to review their tutor once the session is completed', async () => {
  const page = await load([completed()], { windows: [reviewWindow()] });
  assert.equal(page.document.getElementById('sessions-status').textContent,
    'How did your session go? You can review your tutor below.');
  assert.match(page.text(), /You can review your tutor until /);
  assert.deepEqual(page.labels(), ['Review your tutor']);
});

test('the review form opens in place, needs a rating and sends stars and a comment', async () => {
  const page = await load([completed()], { windows: [reviewWindow()] });
  const form = page.document.querySelector('.session-review');
  assert.equal(form.hidden, true);
  await page.click('Review your tutor');
  assert.equal(form.hidden, false);
  assert.equal(form.querySelector('legend').textContent, 'How was your session with <b>tutor</b>?');
  assert.equal(page.document.querySelector('#sessions-list b'), null);
  assert.deepEqual([...form.querySelectorAll('.review-stars label')].map(label => label.textContent.replace(/★/g, '')),
    ['1 – Poor', '2 – Fair', '3 – Good', '4 – Very good', '5 – Excellent']);
  assert.match(form.textContent, /Other students will see it on your tutor's profile/);
  assert.equal(page.document.activeElement, form.querySelector('input[value="1"]'));

  await page.click('Send review');
  assert.equal(page.posts.length, 0);
  assert.equal(page.document.querySelector('.session-error').textContent, 'Choose a rating from 1 to 5 stars.');

  form.querySelector('input[value="4"]').checked = true;
  const comment = form.querySelector('textarea');
  comment.value = '  Explained joins well.  ';
  comment.dispatchEvent(new page.window.Event('input'));
  assert.equal(form.querySelector('.review-count').textContent, '25 of 1000 characters');
  await page.click('Send review');
  assert.deepEqual(page.posts, [{ url: '/api/dashboard/reviews', token: 'token',
    body: { sessionId: 'p1', rating: 4, comment: 'Explained joins well.' } }]);
});

test('a sent review is thanked and the button goes', async () => {
  const page = await load([completed()], { windows: [reviewWindow()] });
  await page.click('Review your tutor');
  page.document.querySelector('.session-review input[value="5"]').checked = true;
  await page.click('Send review');
  assert.match(page.text(), /Thanks, your review was sent\./);
  assert.deepEqual(page.labels(), []);
  assert.equal(page.document.getElementById('sessions-status').textContent, '');
});

test('an empty comment is sent as none', async () => {
  const page = await load([completed()], { windows: [reviewWindow()] });
  await page.click('Review your tutor');
  page.document.querySelector('.session-review input[value="2"]').checked = true;
  await page.click('Send review');
  assert.deepEqual(page.posts[0].body, { sessionId: 'p1', rating: 2, comment: null });
});

test('a refused review shows the reason and can be sent again', async () => {
  const page = await load([completed()], { windows: [reviewWindow()], fail: true });
  await page.click('Review your tutor');
  page.document.querySelector('.session-review input[value="3"]').checked = true;
  await page.click('Send review');
  assert.equal(page.document.querySelector('.session-error').textContent, 'Too late');
  assert.equal(page.document.querySelector('#sessions-list button').disabled, false);
  assert.doesNotMatch(page.text(), /Thanks/);
});

test('a tutor reviews their student, who tutors will see it for', async () => {
  const page = await load([completed({ role: 'tutor' })], { windows: [reviewWindow({ role: 'tutor' })] });
  assert.equal(page.document.getElementById('sessions-status').textContent,
    'How did your session go? You can review your student below.');
  await page.click('Review your student');
  assert.match(page.document.querySelector('.session-review').textContent,
    /Tutors will see it when this student asks them for a session/);
});

test('several sessions to review are counted', async () => {
  const page = await load([completed(), completed({ id: 'p2' })],
    { windows: [reviewWindow(), reviewWindow({ sessionId: 'p2' })] });
  assert.equal(page.document.getElementById('sessions-status').textContent,
    'How did your sessions go? You can review 2 sessions below.');
});

test('no review button without an open window, or when reviews are down', async () => {
  for (const options of [{ windows: [] }, { reviewsDown: true }]) {
    const page = await load([completed()], options);
    assert.deepEqual(page.labels(), []);
    assert.match(page.text(), /Completed/);
  }
});

test('the review sits beside the tip for a student', async () => {
  const page = await load([completed({ payment: { status: 'held', disputeEndsAt: hours(100) } })],
    { windows: [reviewWindow()] });
  assert.deepEqual(page.labels(), ['Review your tutor', 'Tip your tutor', 'Report a problem']);
});

test('several sessions on one dashboard all show', async () => {
  const page = await load([item(), item({ id: 'p2' }), item({ id: 'p3', status: 'requested' })]);
  assert.equal(page.document.querySelectorAll('.session-item').length, 3);
  assert.equal(page.document.getElementById('sessions-status').textContent, '');
});

test('a tutor sees what other tutors rated the student on a request', async () => {
  const page = await load([
    item({ role: 'tutor', status: 'requested', price: null, otherRating: { count: 3, average: 4.333 } }),
    item({ id: 'p2', role: 'tutor', status: 'requested', price: null, otherRating: { count: 0, average: null } }),
    item({ id: 'p3', role: 'tutor', status: 'requested', price: null }),
    booked({ id: 'p4', role: 'tutor', otherRating: { count: 1, average: 2 } })], { role: 'tutor' });
  const ratings = [...page.document.querySelectorAll('.session-item')].map(row => row.querySelector('.session-rating')?.textContent ?? null);
  assert.deepEqual(ratings, ['Rated 4.3 out of 5 by tutors · 3 reviews', 'This student has no reviews from tutors yet.', null, null]);
});

test('a student does not see ratings on their own requests', async () => {
  const page = await load([item({ status: 'requested', price: null, otherRating: { count: 3, average: 4 } })]);
  assert.equal(page.document.querySelector('.session-rating'), null);
});
