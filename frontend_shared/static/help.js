"use strict";

// Raising and following help tickets on /help. Students raise them with their college admins;
// college admins raise them with platform admins. Admins work on them from tickets.js.
document.addEventListener("DOMContentLoaded", () => {
  const base = "/api/moderation/help-tickets";
  const STATUS_LABELS = { open: "Open", in_progress: "In progress", resolved: "Resolved", dismissed: "Dismissed" };

  function node(tag, text, className = "") {
    const item = document.createElement(tag);
    if (text !== undefined && text !== null) item.textContent = text;
    if (className) item.className = className;
    return item;
  }

  function when(timestamp) {
    const date = new Date(timestamp);
    return Number.isNaN(date.getTime()) ? "" : date.toLocaleString();
  }

  function person(username, id) {
    return username || `User ${String(id).slice(0, 8)}`;
  }

  function badge(status) {
    return node("span", STATUS_LABELS[status], `ticket-badge ticket-badge-${status}`);
  }

  function showError(element, error) {
    element.textContent = errorMessage(error);
    if (error.status === 401) window.location.replace("/login");
  }

  // Changes need the users CSRF token, the same as moderation tickets.
  async function send(path, body) {
    const { csrf_token } = await requestJSON("/api/users/auth/csrf");
    return requestJSON(base + path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf_token },
      body: JSON.stringify(body || {}),
    });
  }

  const form = document.getElementById("help-form");
  if (!form) return;
  const list = document.getElementById("help-list");
  const detail = document.getElementById("help-detail");
  const status = document.getElementById("help-status");
  const filter = document.getElementById("help-filter");
  let selectedId = null;

  async function load() {
    status.textContent = "Loading tickets…";
    try {
      const wanted = filter.value;
      const query = wanted && wanted !== "active" ? `?status=${encodeURIComponent(wanted)}` : "";
      let { tickets } = await requestJSON(base + query);
      if (wanted === "active") tickets = tickets.filter(t => t.status === "open" || t.status === "in_progress");
      list.replaceChildren(...tickets.map(listItem));
      status.textContent = tickets.length ? "" : "No tickets to show.";
    } catch (error) {
      list.replaceChildren();
      showError(status, error);
    }
  }

  function listItem(ticket) {
    const item = node("li");
    const button = node("button", null, "ticket-item");
    button.type = "button";
    button.setAttribute("aria-current", String(ticket.id === selectedId));
    const top = node("span", null, "ticket-item-top");
    top.append(node("strong", ticket.subject), badge(ticket.status));
    button.append(top, node("span", `Updated ${when(ticket.updatedAt)}`, "ticket-item-meta"));
    button.addEventListener("click", async () => {
      try {
        await show(await requestJSON(`${base}/${encodeURIComponent(ticket.id)}`));
      } catch (error) {
        showError(status, error);
      }
    });
    item.append(button);
    return item;
  }

  function show(ticket) {
    selectedId = ticket.id;
    const heading = node("div", null, "ticket-detail-heading");
    heading.append(node("h3", ticket.subject), badge(ticket.status));
    const facts = node("p", `Raised ${when(ticket.createdAt)}`, "ticket-facts");
    if (ticket.escalatedAt) facts.textContent += ` · Passed to platform admins ${when(ticket.escalatedAt)}`;
    const payment = ticket.payment;
    const role = id => (!payment ? "" : id === payment.tutorId ? " (tutor)" : id === payment.studentId ? " (student)" : "");
    const stage = payment && ticket.status !== "resolved" && node("p", payment.stage === "tutor"
      ? "Waiting for the tutor to accept or reject this. The tutor answers from their session on the dashboard."
      : "An admin will decide what happens to the payment. The student and tutor can both read and reply here.", "ticket-facts");
    const messages = node("ol", null, "ticket-messages");
    for (const message of ticket.messages) {
      const item = node("li", null, message.fromAdmin ? "from-admin" : "");
      const author = person(message.authorUsername, message.authorId);
      item.append(node("p", message.text),
        node("small", `${author}${message.fromAdmin ? " (admin)" : role(message.authorId)} · ${when(message.createdAt)}`));
      messages.append(item);
    }
    const finished = ticket.status === "resolved" || ticket.status === "dismissed";
    detail.replaceChildren(heading, facts, ...(stage ? [stage] : []), messages, finished
      ? node("p", `This ticket is ${ticket.status}. Raise a new one if you still need help.`, "ticket-outcome")
      : replyForm(ticket));
    detail.hidden = false;
    detail.focus();
    return load();
  }

  function replyForm(ticket) {
    const reply = node("textarea", null, "form-control");
    reply.id = "help-reply";
    reply.rows = 3;
    reply.maxLength = 2000;
    reply.required = true;
    const label = node("label", "Reply", "form-label");
    label.htmlFor = reply.id;
    const submit = node("button", "Send reply", "btn btn-dark mt-2");
    submit.type = "submit";
    const message = node("p", null, "ticket-action-status");
    message.setAttribute("role", "status");
    const replyTo = node("form", null, "help-reply");
    replyTo.append(label, reply, submit, message);
    onSubmit(replyTo, submit, message, async () => {
      await show(await send(`/${encodeURIComponent(ticket.id)}/replies`, { message: reply.value }));
    });
    return replyTo;
  }

  function onSubmit(target, submit, message, run) {
    target.addEventListener("submit", async event => {
      event.preventDefault();
      if (submit.disabled) return;
      submit.disabled = true;
      message.textContent = "Sending…";
      try {
        await run();
      } catch (error) {
        showError(message, error);
      } finally {
        submit.disabled = false;
      }
    });
  }

  const formStatus = document.getElementById("help-form-status");
  onSubmit(form, form.querySelector('button[type="submit"]'), formStatus, async () => {
    const ticket = await send("", { subject: form.elements.subject.value, message: form.elements.message.value });
    form.reset();
    formStatus.textContent = "Ticket raised.";
    filter.value = "active";
    await show(ticket);
  });
  filter.addEventListener("change", load);
  load();
});
