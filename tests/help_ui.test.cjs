const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const { JSDOM } = require('jsdom');

const FILTER = '<option value="active">Active</option><option value="resolved">Resolved</option>';
const HELP_PAGE = `<form id="help-form"><input name="subject"><textarea name="message"></textarea>
  <button type="submit">Raise ticket</button><p id="help-form-status"></p></form>
  <select id="help-filter">${FILTER}</select><p id="help-status"></p><ul id="help-list"></ul><div id="help-detail" tabindex="-1" hidden></div>`;
const dashboard = scope => `<section id="tickets" data-scope="${scope}"
  data-college-names='${scope === "platform" ? '{"c1":"North College"}' : "{}"}'><select id="ticket-status-filter">${FILTER}</select>
  <p id="tickets-status"></p><ul id="ticket-list"></ul><div id="ticket-detail" tabindex="-1" hidden></div><p id="muted-status"></p><ul id="muted-list"></ul><p id="restricted-status"></p><ul id="restricted-list"></ul></section>`;
const AT = '2026-12-07T10:00:00Z';
const TICKET = {
  id: 't1', requesterId: 's1', requesterUsername: 'student', collegeId: 'c1', subject: '<b>Login</b>', level: 'college',
  status: 'open', canAct: true, createdAt: AT, updatedAt: AT, notes: [], escalatedAt: null, resolution: null,
  messages: [{ authorId: 's1', authorUsername: 'student', fromAdmin: false, text: '<img src=x>', createdAt: AT }],
};
const REPORT = {
  id: 'r1', reportedUserId: 'u1', reportedUsername: 'tutor', collegeId: 'c1', level: 'college', status: 'open', canAct: true,
  reportCount: 1, reasons: ['spam'], reports: [], notes: [], history: [], createdAt: AT, updatedAt: '2026-12-07T11:00:00Z',
};
const HELP = '/api/moderation/help-tickets';
const settle = () => new Promise(resolve => setTimeout(resolve, 10));

async function load(script, body, { ticket = TICKET, report = REPORT, failPost = false } = {}) {
  const posts = [];
  const opened = [];
  const { window } = new JSDOM(`<body>${body}</body>`, { runScripts: 'outside-only', url: 'http://localhost/help' });
  window.fetch = async (url, options = {}) => {
    const reply = data => ({ ok: true, json: async () => data });
    if (url.endsWith('/auth/csrf')) return reply({ csrf_token: 'token' });
    if (options.method === 'POST') {
      posts.push({ url, token: options.headers['X-CSRFToken'], body: JSON.parse(options.body) });
      if (failPost) return { ok: false, status: 429, json: async () => ({ error: 'Try later.' }) };
    }
    const path = url.split('?')[0];
    opened.push(path);
    if (path === '/api/moderation/restrictions') return reply({ restrictions: [] });
    if (path === '/api/moderation/mutes') return reply({ mutes: [] });
    if (path === '/api/moderation/tickets') return reply({ tickets: [REPORT] });
    if (path.startsWith('/api/moderation/tickets/')) return reply(report);
    return reply(path === HELP && options.method !== 'POST' ? { tickets: [ticket] } : ticket);
  };
  window.eval(['auth.js', script].map(file => fs.readFileSync(`frontend_shared/static/${file}`, 'utf8').replace('"use strict";', '')).join('\n'));
  if (window.document.readyState !== 'loading') window.document.dispatchEvent(new window.Event('DOMContentLoaded'));
  await settle();
  const { document } = window;
  return {
    document, posts, opened,
    click: async text => {
      [...document.querySelectorAll('button')].find(button => button.textContent.includes(text)).click();
      await settle();
    },
    submit: async form => {
      form.dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }));
      await settle();
    },
  };
}

test('raises a ticket with the CSRF token and opens it', async () => {
  const { document, posts, submit } = await load('help.js', HELP_PAGE);
  const form = document.getElementById('help-form');
  form.elements.subject.value = 'Login';
  form.elements.message.value = 'Help';
  await submit(form);
  assert.deepEqual(posts, [{ url: HELP, token: 'token', body: { subject: 'Login', message: 'Help' } }]);
  assert.equal(form.elements.message.value, '');
  const detail = document.getElementById('help-detail');
  assert.equal(detail.hidden, false);
  assert.equal(detail.querySelector('h3').textContent, '<b>Login</b>');
  assert.equal(detail.querySelector('img'), null);
});

test('keeps what was typed when raising a ticket fails', async () => {
  const { document, submit } = await load('help.js', HELP_PAGE, { failPost: true });
  const form = document.getElementById('help-form');
  form.elements.message.value = 'Help';
  await submit(form);
  assert.equal(form.elements.message.value, 'Help');
  assert.equal(document.getElementById('help-form-status').textContent, 'Try later.');
  assert.equal(form.querySelector('button').disabled, false);
});

test('finished tickets cannot be replied to', async () => {
  const { document, click } = await load('help.js', HELP_PAGE, { ticket: { ...TICKET, status: 'dismissed' } });
  assert.equal(document.querySelectorAll('.ticket-item').length, 0);
  const filter = document.getElementById('help-filter');
  filter.value = 'resolved';
  filter.dispatchEvent(new document.defaultView.Event('change'));
  await settle();
  await click('Login');
  assert.equal(document.querySelector('.help-reply'), null);
  assert.match(document.getElementById('help-detail').textContent, /is dismissed/);
});

test('admins see raised tickets and reports in one list, newest first', async () => {
  const { document } = await load('tickets.js', dashboard('platform'));
  const items = [...document.querySelectorAll('.ticket-item')].map(item => item.textContent);
  assert.equal(items.length, 2);
  assert.match(items[0], /tutor.*With college.*1 report · Spam · North College/);
  assert.match(items[1], /Raised by student · North College/);
});

test('raised tickets have the report actions, with nobody to act against', async () => {
  const { document, posts, click } = await load('tickets.js', dashboard('college'));
  await click('Login');
  assert.equal(document.getElementById('ticket-user-action'), null);
  document.getElementById('ticket-note').value = 'On it';
  await click('Start working on it');
  await click('Escalate');
  await click('Dismiss');
  await click('Resolve');
  assert.deepEqual(posts.map(post => [post.url, post.body]), [
    [`${HELP}/t1/status`, { status: 'in_progress', note: 'On it' }],
    [`${HELP}/t1/escalate`, { note: '' }],
    [`${HELP}/t1/status`, { status: 'dismissed', note: '' }],
    [`${HELP}/t1/status`, { status: 'resolved', note: '' }],
  ]);
});

test('an unsent reply or note is not lost', async () => {
  const { document, posts, click, submit } = await load('tickets.js', dashboard('college'));
  await click('Login');
  const reply = document.getElementById('ticket-reply');
  const note = document.getElementById('ticket-note');
  reply.value = 'Fixed';
  await click('Resolve');
  note.value = 'Private';
  await submit(reply.form);
  assert.equal(posts.length, 0);
  note.value = '';
  await submit(reply.form);
  assert.deepEqual(posts.map(post => [post.url, post.body]), [[`${HELP}/t1/replies`, { message: 'Fixed' }]]);
});

test('reports use the report API and can be resolved without action', async () => {
  const { document, posts, click } = await load('tickets.js', dashboard('college'));
  await click('tutor');
  assert.ok(document.getElementById('ticket-user-action'));
  assert.equal(document.getElementById('ticket-reply'), null);
  await click('Resolve');
  assert.deepEqual(posts.map(post => [post.url, post.body]), [
    ['/api/moderation/tickets/r1/status', { status: 'resolved', note: '' }],
  ]);
});

test('platform admins read tickets that are with a college', async () => {
  const { document, click } = await load('tickets.js', dashboard('platform'), { ticket: { ...TICKET, canAct: false } });
  await click('Login');
  const detail = document.getElementById('ticket-detail');
  assert.match(detail.textContent, /with the college's admins/);
  assert.equal(detail.querySelector('button'), null);
});

test('college admins follow and reply to a ticket they raised', async () => {
  const { notes, ...mine } = { ...TICKET, level: 'platform', canAct: false };
  const { document, posts, click, submit } = await load('tickets.js', dashboard('college'), { ticket: mine });
  await click('Login');
  const detail = document.getElementById('ticket-detail');
  assert.match(detail.textContent, /With platform admins/);
  assert.doesNotMatch(detail.textContent, /Internal notes|Resolve/);
  const reply = document.getElementById('ticket-reply');
  reply.value = 'Any news?';
  await submit(reply.form);
  assert.equal(posts[0].url, `${HELP}/t1/replies`);
});

test('a report shows and opens other tickets about the same person', async () => {
  const history = [{
    id: 'r0', collegeId: 'c1', status: 'resolved', reportCount: 2, reasons: ['harassment', 'spam'],
    resolution: { suspendedUser: true }, createdAt: AT,
  }];
  const { document, opened, click } = await load('tickets.js', dashboard('platform'), { report: { ...REPORT, history } });
  await click('tutor');
  const entry = document.querySelector('.ticket-history button');
  assert.match(entry.textContent, /2 reports · Harassment, Spam.*Resolved.*Suspended.*North College/);
  entry.click();
  await settle();
  assert.ok(opened.includes('/api/moderation/tickets/r0'));
});

test('a first report says there is no history', async () => {
  const { document, click } = await load('tickets.js', dashboard('college'));
  await click('tutor');
  assert.match(document.getElementById('ticket-detail').textContent, /No other tickets about tutor\./);
});

test('both people in a session dispute see who said what and where it stands', async () => {
  const dispute = {
    ...TICKET, subject: 'Complaint about a session',
    payment: { sessionId: 'p1', kind: 'complaint', tutorId: 't1', studentId: 's1', amount: 2500, stage: 'tutor' },
    messages: [{ ...TICKET.messages[0], text: 'The tutor never joined.' },
      { authorId: 't1', authorUsername: 'tutor', fromAdmin: false, text: 'I was there.', createdAt: AT }],
  };
  for (const [stage, expected] of [['tutor', /Waiting for the tutor/], ['admins', /An admin will decide.*both read and reply/]]) {
    const { document, click } = await load('help.js', HELP_PAGE, { ticket: { ...dispute, payment: { ...dispute.payment, stage } } });
    await click('Complaint about a session');
    const text = document.getElementById('help-detail').textContent;
    assert.match(text, expected);
    assert.match(text, /student \(student\)/);
    assert.match(text, /tutor \(tutor\)/);
  }
});
