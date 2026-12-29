const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const { JSDOM } = require('jsdom');

const AT = '2026-12-07T10:00:00Z';
const REPORT = {
  id: 'r1', reportedUserId: 'u1', reportedUsername: 'tutor', collegeId: 'c1', level: 'college', status: 'open', canAct: true,
  reportCount: 1, reasons: ['spam'], reports: [], notes: [], history: [], createdAt: AT, updatedAt: AT, resolution: null,
};
const ticketsPage = scope => `<section id="tickets" data-scope="${scope}"><select id="ticket-status-filter"><option value="">All</option></select>
  <p id="tickets-status"></p><ul id="ticket-list"></ul><div id="ticket-detail" tabindex="-1" hidden></div>
  <p id="muted-status"></p><ul id="muted-list"></ul><p id="restricted-status"></p><ul id="restricted-list"></ul></section>`;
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

async function openReport(report = REPORT, mutes = [], { scope = 'college', restrictions = [] } = {}) {
  const page = await load('tickets.js', ticketsPage(scope), url => {
    if (url.includes('help-tickets')) return { tickets: [] };
    if (url.includes('/restrictions')) return url.endsWith('/undo') ? (restrictions = [], { undone: true }) : { restrictions };
    if (url.includes('/mutes')) return url.endsWith('/end') ? (mutes = [], { unmuted: true }) : { mutes };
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

test('admins see who is muted and can unmute them', async () => {
  const mute = { userId: 'u9', username: '<b>sam</b>', ticketId: 'r1', message: 'Spam', mutedUntil: AT, mutedByUsername: 'admin' };
  const { window, document, posts, click } = await openReport(REPORT, [mute]);
  const list = document.getElementById('muted-list');
  assert.match(list.textContent, /<b>sam<\/b>.*Spam.*Until.*Muted by admin/);
  window.confirm = () => false;
  await click('Unmute');
  assert.equal(posts.length, 0);
  window.confirm = () => true;
  await click('Unmute');
  assert.deepEqual(posts, [{ url: '/api/moderation/mutes/u9/end', token: 'token', body: {} }]);
  assert.equal(list.children.length, 0);
  assert.match(document.getElementById('muted-status').textContent, /can send messages again/);
});

test('the list says when nobody is muted, and tickets say who unmuted someone', async () => {
  const resolution = { byUsername: 'admin', action: 'mute', mutedUntil: AT, unmutedAt: AT, unmutedByUsername: 'boss', at: AT };
  const { document } = await openReport({ ...REPORT, status: 'resolved', resolution });
  assert.equal(document.getElementById('muted-status').textContent, 'Nobody is muted.');
  assert.match(document.getElementById('ticket-detail').textContent, /muted tutor until .*, unmuted early by boss/);
});

test('only platform admins are offered bans and tutor removal', async () => {
  const options = page => [...page.document.getElementById('ticket-user-action').options].map(option => option.value);
  assert.deepEqual(options(await openReport()), ['', 'warn', 'mute', 'suspend']);
  const page = await openReport(REPORT, [], { scope: 'platform' });
  assert.deepEqual(options(page), ['', 'warn', 'mute', 'suspend', 'remove_tutor', 'ban']);
  page.choose('remove_tutor');
  page.document.getElementById('ticket-user-message').value = 'Missed sessions.';
  await page.click('Resolve');
  assert.deepEqual(page.posts[0].body, { status: 'resolved', note: '', action: 'remove_tutor', userMessage: 'Missed sessions.' });
});

test('banning asks first', async () => {
  const { window, posts, click, choose } = await openReport(REPORT, [], { scope: 'platform' });
  choose('ban');
  window.confirm = () => false;
  await click('Resolve');
  assert.equal(posts.length, 0);
  window.confirm = () => true;
  await click('Resolve');
  assert.deepEqual(posts[0].body, { status: 'resolved', note: '', action: 'ban' });
});

test('restricted people are listed and can be let back in by the right admins', async () => {
  const restrictions = [
    { userId: 'u8', username: 'bea', type: 'banned', canUndo: false, ticketId: null, at: null },
    { userId: 'u9', username: '<b>sam</b>', type: 'suspended', canUndo: true, ticketId: 'r1', byUsername: 'admin', at: AT },
  ];
  const { window, document, posts, click } = await openReport(REPORT, [], { restrictions });
  const [banned, suspended] = document.getElementById('restricted-list').children;
  assert.match(banned.textContent, /bea.*Banned/);
  assert.equal(banned.querySelector('button'), null);
  assert.match(suspended.textContent, /<b>sam<\/b>.*Suspended.*By admin/);
  window.confirm = () => true;
  await click('Lift suspension');
  assert.deepEqual(posts, [{ url: '/api/moderation/restrictions/u9/undo', token: 'token', body: { type: 'suspended' } }]);
  assert.match(document.getElementById('restricted-status').textContent, /can sign in again/);
});

test('a ticket says when a ban was undone', async () => {
  const resolution = { byUsername: 'admin', action: 'ban', suspendedUser: false, cancelledSessions: 2, at: AT, undoneAt: AT, undoneByUsername: 'boss' };
  const { document } = await openReport({ ...REPORT, status: 'resolved', resolution });
  assert.match(document.getElementById('ticket-detail').textContent, /banned tutor, cancelling 2 upcoming sessions, undone by boss/);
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

test('a removed tutor is told', async () => {
  const { document } = await load('moderation_notices.js', NOTICES, () =>
    ({ warnings: [{ id: 'w1', type: 'remove_tutor', message: 'Missed sessions.', createdAt: AT }], mute: null }));
  assert.match(document.getElementById('moderation-notices').textContent, /removed your tutor status.*Missed sessions/);
});

test('someone is told their session was cancelled', async () => {
  const cancelled = session => load('moderation_notices.js', NOTICES, () =>
    ({ warnings: [{ id: 'x1', type: 'session_cancelled', message: null, createdAt: AT, session }], mute: null }));
  const { document } = await cancelled({ startTime: AT, withUsername: '<b>sam</b>' });
  assert.match(document.getElementById('moderation-notices').textContent, /session was cancelled.*with <b>sam<\/b> on .* will not go ahead/);
  const unknown = await cancelled({ startTime: 'soon', withUsername: null });
  assert.match(unknown.document.getElementById('moderation-notices').textContent, /Your session will not go ahead/);
});

test('nothing is shown without notices or when moderation is down', async () => {
  for (const reply of [() => ({ warnings: [], mute: null }), () => null]) {
    const { document } = await load('moderation_notices.js', NOTICES, reply);
    assert.equal(document.getElementById('moderation-notices').hidden, true);
  }
});

const DISPUTE = {
  id: 'h1', subject: 'Complaint about a session', requesterId: 's1', requesterUsername: 'student', collegeId: 'c1', level: 'college',
  status: 'open', canAct: true, notes: [], createdAt: AT, updatedAt: AT, resolution: null,
  messages: [{ authorId: 's1', authorUsername: 'student', fromAdmin: false, text: 'The tutor never joined.', createdAt: AT }],
  payment: { sessionId: 'p1', kind: 'complaint', tutorId: 't1', studentId: 's1', amount: 2500, tutorUsername: 'tutor', studentUsername: 'student' },
};

async function openDispute(ticket = DISPUTE, answers = []) {
  const page = await load('tickets.js', ticketsPage('college'), url => {
    if (url.includes('/restrictions')) return { restrictions: [] };
    if (url.includes('/mutes')) return { mutes: [] };
    if (url.includes('help-tickets')) return url.split('?')[0].endsWith('/help-tickets') ? { tickets: [ticket] } : ticket;
    return { tickets: [] };
  });
  page.window.confirm = () => answers.length ? answers.shift() : true;
  await page.click(ticket.subject);
  return page;
}

test('a dispute shows the held payment and cannot be dismissed', async () => {
  const { document } = await openDispute();
  assert.match(document.getElementById('ticket-detail').textContent,
    /student reported a problem with a session with tutor, who rejected it\. The €25\.00 payment is on hold.*Both of them can read and reply/);
  assert.match(document.getElementById('ticket-detail').textContent, /Reply to the student and tutor/);
  const labels = [...document.querySelectorAll('#ticket-detail button')].map(button => button.textContent);
  assert.ok(labels.includes('Resolve'));
  assert.ok(!labels.includes('Dismiss'));
});

test('resolving a dispute sends the payment decision', async () => {
  const page = await openDispute();
  await page.click('Resolve');
  assert.deepEqual(page.posts.at(-1).body, { status: 'resolved', note: '', paymentOutcome: 'pay_tutor' });

  const partial = await openDispute();
  const outcome = partial.document.getElementById('ticket-payment-outcome');
  outcome.value = 'partial_refund';
  outcome.dispatchEvent(new partial.window.Event('change'));
  const amount = partial.document.getElementById('ticket-refund-amount');
  assert.equal(amount.parentElement.hidden, false);
  amount.value = '25';
  await partial.click('Resolve');
  assert.equal(partial.posts.length, 0);
  assert.match(partial.document.getElementById('ticket-detail').textContent, /less than €25\.00/);
  amount.value = '10.50';
  await partial.click('Resolve');
  assert.deepEqual(partial.posts.at(-1).body, { status: 'resolved', note: '', paymentOutcome: 'partial_refund', refundAmount: 1050 });

  const refused = await openDispute(DISPUTE, [false]);
  await refused.click('Resolve');
  assert.equal(refused.posts.length, 0);
});

test('a disputed late cancellation gives the tutor at most half', async () => {
  const late = { ...DISPUTE, payment: { ...DISPUTE.payment, kind: 'refund_dispute' } };
  const page = await openDispute(late);
  const options = [...page.document.querySelectorAll('#ticket-payment-outcome option')].map(option => option.value);
  assert.deepEqual(options, ['refund', 'partial_refund']);
  const outcome = page.document.getElementById('ticket-payment-outcome');
  outcome.value = 'partial_refund';
  outcome.dispatchEvent(new page.window.Event('change'));
  const amount = page.document.getElementById('ticket-refund-amount');
  amount.value = '10';
  await page.click('Resolve');
  assert.equal(page.posts.length, 0);
  assert.match(page.document.getElementById('ticket-detail').textContent, /at least €12\.50/);
  amount.value = '15';
  await page.click('Resolve');
  assert.deepEqual(page.posts.at(-1).body, { status: 'resolved', note: '', paymentOutcome: 'partial_refund', refundAmount: 1500 });
});

test('a resolved dispute says what happened to the payment', async () => {
  const resolution = { byId: 'a1', byUsername: 'admin', at: AT, payment: { outcome: 'partial_refund', refundAmount: 1000 } };
  const { document } = await openDispute({ ...DISPUTE, status: 'resolved', canAct: false, resolution });
  assert.match(document.getElementById('ticket-detail').textContent, /refunding €10\.00 and paying the tutor the rest of €25\.00/);
});

const STUDENT_HISTORY = {
  userId: 's1', username: 'student', flagged: true,
  asStudent: { paidSessions: 4, refunds: 2, refundedTotal: 5000, complaints: 1, refundDisputes: 0, chargebacks: 1, last30Days: 3 },
  asTutor: { paidSessions: 0, refunds: 0, refundedTotal: 0, complaints: 0, refundDisputes: 0, chargebacks: 0, last30Days: 0 },
  recent: [{ sessionId: 'p1', role: 'student', otherUserId: 't1', at: AT, amount: 2500, reason: 'chargeback' }],
};
const TUTOR_HISTORY = { ...STUDENT_HISTORY, userId: 't1', username: '<b>tutor</b>', flagged: false, recent: [],
  asStudent: STUDENT_HISTORY.asTutor, asTutor: { ...STUDENT_HISTORY.asStudent, chargebacks: 0 } };

test('admins see each person\'s refund history on a dispute', async () => {
  const { document } = await openDispute({ ...DISPUTE, history: [STUDENT_HISTORY, TUTOR_HISTORY] });
  const text = document.getElementById('ticket-detail').textContent;
  assert.match(text, /Refund history/);
  assert.match(text, /student Flagged: chargeback as a student/);
  assert.match(text, /As a student4 paid sessions · 2 refunds \(€50\.00\) · 1 complaint · 0 disputed refunds · 1 chargeback · 3 refunds or chargebacks in the last 30 days/);
  assert.match(text, /€25\.00 · chargeback by the bank · as the student/);
  assert.match(text, /<b>tutor<\/b>As a tutor4 paid sessions/);  // names are text, not HTML
  assert.equal(document.querySelectorAll('.ticket-refund-history .ticket-badge').length, 1);
});

test('the history says when it could not be loaded', async () => {
  const { document } = await openDispute({ ...DISPUTE, history: null });
  assert.match(document.getElementById('ticket-detail').textContent, /Refund history could not be loaded/);
});

test('an automatic ticket has no one to reply to, but can be dismissed', async () => {
  const automatic = {
    ...DISPUTE, id: 'alert-1', subject: 'Refunds between the same student and tutor', requesterId: 'automatic',
    requesterUsername: 'Automatic check', payment: null, history: [STUDENT_HISTORY, TUTOR_HISTORY],
    automatic: { kind: 'pair', people: ['s1', 't1'], count: 2, sessionIds: ['a', 'b'], chargeback: null },
    messages: [{ authorId: 'automatic', authorUsername: 'Automatic check', fromAdmin: false, text: 'Two refunds.', createdAt: AT }],
  };
  const { document } = await openDispute(automatic);
  const text = document.getElementById('ticket-detail').textContent;
  assert.match(text, /A student and tutor with repeated refunds together\. Opened automatically\. Nobody else can see this ticket/);
  assert.equal(document.querySelector('#ticket-detail .help-reply, #ticket-detail .ticket-reply'), null);
  assert.doesNotMatch(text, /Reply to/);
  const labels = [...document.querySelectorAll('#ticket-detail button')].map(button => button.textContent);
  assert.ok(labels.includes('Dismiss') && labels.includes('Resolve'));
});

const UNDER_REVIEW = {
  ...DISPUTE, id: 'alert-2', subject: "Chargeback: a student's bank took back a payment", requesterId: 'automatic',
  requesterUsername: 'Automatic check', payment: null, history: [STUDENT_HISTORY],
  automatic: { kind: 'chargeback', people: ['s1', 't1'], count: 1, sessionIds: ['p1'], underReview: 's1',
    chargeback: { amount: 2500, reason: 'fraudulent', tip: false, paidOut: false } },
};

test('a chargeback ticket decides the student\'s account and cannot be dismissed', async () => {
  const page = await openDispute(UNDER_REVIEW);
  const { document } = page;
  assert.match(document.getElementById('ticket-detail').textContent, /account is under review: they cannot use it/);
  const labels = [...document.querySelectorAll('#ticket-detail button')].map(button => button.textContent);
  assert.ok(!labels.includes('Dismiss'));
  const select = document.getElementById('ticket-account-outcome');
  assert.deepEqual([...select.options].map(option => option.value), ['reinstate', 'close']);
  assert.match(select.options[1].textContent, /platform admins only: escalate it/);
  select.value = 'close';
  await page.click('Resolve');
  const sent = page.posts.at(-1);
  assert.match(sent.url, /alert-2\/status$/);
  assert.equal(sent.body.accountOutcome, 'close');
});

test('a resolved chargeback ticket says what happened to the account', async () => {
  const resolution = { byId: 'p1', byUsername: 'platform', at: AT, account: 'close', cancelledSessions: 2 };
  const { document } = await openDispute({ ...UNDER_REVIEW, status: 'resolved', resolution });
  assert.match(document.getElementById('ticket-detail').textContent,
    /closing the student's account and cancelling 2 upcoming sessions, which are refunded/);
});

// Reviews (YGPT-89)

const REVIEW_TICKET = { ...REPORT, source: 'review', targetId: 'rev-1', canHideReview: true, reasons: ['harassment'],
  reports: [{ id: 'p1', reason: 'harassment', details: 'Unfair', reporterUsername: 'student', createdAt: AT,
    content: { text: '★☆☆☆☆ 1 out of 5. Rude', fileName: null, sentAt: AT } }] };

test('a ticket about a review can hide it when resolved', async () => {
  const { document, posts, click, choose } = await openReport(REVIEW_TICKET);
  const hide = document.getElementById('ticket-hide-review');
  assert.match(document.querySelector('label[for="ticket-hide-review"]').textContent, /hide this review/);
  assert.match(document.getElementById('ticket-detail').textContent, /Written /);
  hide.checked = true;
  choose('warn');
  document.getElementById('ticket-user-message').value = 'Keep reviews fair.';
  await click('Resolve');
  assert.deepEqual(posts[0].body, { status: 'resolved', note: '', action: 'warn', userMessage: 'Keep reviews fair.', hideReview: true });
});

test('resolving without ticking it leaves the review', async () => {
  const { posts, click } = await openReport(REVIEW_TICKET);
  await click('Resolve');
  assert.deepEqual(posts[0].body, { status: 'resolved', note: '' });
});

test('only tickets about one review offer hiding', async () => {
  const { document } = await openReport({ ...REVIEW_TICKET, canHideReview: false });
  assert.equal(document.getElementById('ticket-hide-review'), null);
});

test('automatic review tickets have readable reasons, and a hidden review is told', async () => {
  const automatic = { ...REVIEW_TICKET, canHideReview: false, reasons: ['low_ratings'], status: 'resolved',
    reports: [{ ...REVIEW_TICKET.reports[0], reason: 'low_ratings', reporterUsername: 'Automatic review check' }],
    resolution: { byUsername: 'admin', byId: 'a1', at: AT, hiddenReview: true } };
  const { document } = await openReport(automatic);
  assert.match(document.getElementById('ticket-list').textContent, /Gets many low ratings/);
  const text = document.getElementById('ticket-detail').textContent;
  assert.match(text, /Automatic review check · Gets many low ratings/);
  assert.match(text, /Resolved by admin and hid the review/);
});
