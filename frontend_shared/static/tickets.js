"use strict";

// Moderation tickets on the college admin and platform dashboards.
// Reads and changes tickets through the moderation API with the users session.
document.addEventListener("DOMContentLoaded", () => {
  const section = document.getElementById("tickets");
  if (!section) return;
  const base = "/api/moderation/tickets";
  const list = document.getElementById("ticket-list");
  const detail = document.getElementById("ticket-detail");
  const status = document.getElementById("tickets-status");
  const filter = document.getElementById("ticket-status-filter");
  const isPlatform = section.dataset.scope === "platform";
  const STATUS_LABELS = { open: "Open", in_progress: "In progress", resolved: "Resolved", dismissed: "Dismissed" };
  const REASON_LABELS = { harassment: "Harassment", spam: "Spam", inappropriate: "Inappropriate", other: "Other" };
  let selectedId = null;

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

  function failed(error) {
    status.textContent = errorMessage(error);
    if (error.status === 401) window.location.replace("/login");
  }

  // Changes need the users CSRF token, the same as the academic admin forms.
  async function change(path, body) {
    const { csrf_token } = await requestJSON("/api/users/auth/csrf");
    return requestJSON(base + path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf_token },
      body: JSON.stringify(body || {}),
    });
  }

  function badge(text, kind) {
    return node("span", text, `ticket-badge ticket-badge-${kind}`);
  }

  async function loadList() {
    status.textContent = "Loading tickets…";
    try {
      const wanted = filter.value;
      const query = wanted && wanted !== "active" ? `?status=${encodeURIComponent(wanted)}` : "";
      let { tickets } = await requestJSON(base + query);
      if (wanted === "active") tickets = tickets.filter(t => t.status === "open" || t.status === "in_progress");
      list.replaceChildren(...tickets.map(ticketItem));
      status.textContent = tickets.length ? "" : "No tickets to show.";
    } catch (error) {
      list.replaceChildren();
      failed(error);
    }
  }

  function ticketItem(ticket) {
    const item = node("li");
    const button = node("button", null, "ticket-item");
    button.type = "button";
    button.setAttribute("aria-current", String(ticket.id === selectedId));
    const top = node("span", null, "ticket-item-top");
    top.append(node("strong", person(ticket.reportedUsername, ticket.reportedUserId)), badge(STATUS_LABELS[ticket.status], ticket.status));
    if (!isPlatform && ticket.level === "platform") top.append(badge("Escalated", "escalated"));
    const reasons = ticket.reasons.map(r => REASON_LABELS[r] || r).join(", ");
    const reportWord = ticket.reportCount === 1 ? "report" : "reports";
    button.append(top, node("span", `${ticket.reportCount} ${reportWord} · ${reasons}`, "ticket-item-meta"),
      node("span", `Updated ${when(ticket.updatedAt)}`, "ticket-item-meta"));
    button.addEventListener("click", () => openTicket(ticket.id));
    item.append(button);
    return item;
  }

  async function openTicket(id) {
    selectedId = id;
    for (const button of list.querySelectorAll(".ticket-item")) button.setAttribute("aria-current", "false");
    try {
      renderDetail(await requestJSON(`${base}/${encodeURIComponent(id)}`));
      detail.hidden = false;
      detail.focus();
      loadList();
    } catch (error) {
      failed(error);
    }
  }

  function renderDetail(ticket) {
    const name = person(ticket.reportedUsername, ticket.reportedUserId);
    const heading = node("div", null, "ticket-detail-heading");
    heading.append(node("h3", `Reported: ${name}`), badge(STATUS_LABELS[ticket.status], ticket.status));
    if (ticket.level === "platform" && ticket.collegeId) heading.append(badge("Escalated", "escalated"));

    const facts = node("p", `Opened ${when(ticket.createdAt)}`, "ticket-facts");
    if (ticket.escalatedAt) facts.textContent += ` · Escalated ${when(ticket.escalatedAt)}`;
    if (isPlatform && !ticket.collegeId) facts.textContent += " · No college";

    const reports = node("ol", null, "ticket-reports");
    for (const report of ticket.reports) {
      const item = node("li");
      item.append(node("p", `${person(report.reporterUsername, report.reporterId)} · ${REASON_LABELS[report.reason] || report.reason} · ${when(report.createdAt)}`, "ticket-report-meta"));
      if (report.details) item.append(node("p", report.details, "ticket-report-details"));
      const copy = node("blockquote", null, "ticket-message");
      if (!report.content) {
        copy.append(node("span", "The message copy could not be read.", "ticket-muted"));
      } else {
        if (report.content.fileName) copy.append(node("span", `File: ${report.content.fileName}`, "ticket-file"));
        if (report.content.text) copy.append(node("span", report.content.text));
        copy.append(node("small", `Sent ${when(report.content.sentAt)}`));
      }
      item.append(copy);
      reports.append(item);
    }

    const notes = node("ul", null, "ticket-notes");
    for (const note of ticket.notes) {
      const item = node("li");
      item.append(node("p", note.text), node("small", `${person(note.authorUsername, note.authorId)} · ${when(note.createdAt)}`));
      notes.append(item);
    }
    if (!ticket.notes.length) notes.append(node("li", "No notes yet.", "ticket-muted"));

    const parts = [heading, facts, node("h4", "Reports"), reports, node("h4", "Internal notes"), notes];
    if (ticket.resolution) {
      const by = person(ticket.resolution.byUsername, ticket.resolution.byId);
      const outcome = ticket.resolution.suspendedUser ? ` and suspended ${name}` : "";
      parts.push(node("p", `${STATUS_LABELS[ticket.status]} by ${by}${outcome} · ${when(ticket.resolution.at)}`, "ticket-outcome"));
    } else if (!ticket.canAct) {
      parts.push(node("p", "This ticket is with platform admins. You can still read it.", "ticket-outcome"));
    } else {
      parts.push(actions(ticket, name));
    }
    detail.replaceChildren(...parts);
  }

  function actions(ticket, name) {
    const form = node("form", null, "ticket-actions");
    form.noValidate = true;
    const label = node("label", "Note (only admins see this)", "form-label");
    label.htmlFor = "ticket-note";
    const note = node("textarea", null, "form-control");
    note.id = "ticket-note";
    note.rows = 3;
    note.maxLength = 2000;
    const suspendLabel = node("label", null, "form-check-label ticket-suspend");
    const suspend = node("input", null, "form-check-input");
    suspend.type = "checkbox";
    suspendLabel.append(suspend, document.createTextNode(` Also suspend ${name}'s account when resolving`));
    const buttons = node("div", null, "ticket-buttons");
    const message = node("p", null, "ticket-action-status");
    message.setAttribute("role", "status");

    function button(text, kind, run) {
      const item = node("button", text, `btn ${kind}`);
      item.type = "button";
      item.addEventListener("click", async () => {
        for (const other of buttons.querySelectorAll("button")) other.disabled = true;
        message.textContent = "Saving…";
        try {
          await run();
          await openTicket(ticket.id);
        } catch (error) {
          message.textContent = errorMessage(error);
          if (error.status === 401) window.location.replace("/login");
          for (const other of buttons.querySelectorAll("button")) other.disabled = false;
        }
      });
      return item;
    }

    const text = () => note.value.trim();
    buttons.append(button("Add note", "btn-outline-secondary", () => {
      if (!text()) throw new Error("Write a note first.");
      return change(`/${encodeURIComponent(ticket.id)}/notes`, { note: text() });
    }));
    if (ticket.status === "open") {
      buttons.append(button("Start working on it", "btn-outline-secondary",
        () => change(`/${encodeURIComponent(ticket.id)}/status`, { status: "in_progress", note: text() })));
    }
    if (!isPlatform) {
      buttons.append(button("Escalate to platform admins", "btn-outline-secondary",
        () => change(`/${encodeURIComponent(ticket.id)}/escalate`, { note: text() })));
    }
    buttons.append(button("Dismiss", "btn-outline-secondary",
      () => change(`/${encodeURIComponent(ticket.id)}/status`, { status: "dismissed", note: text() })));
    buttons.append(button("Resolve", "btn-dark", () => {
      if (suspend.checked && !window.confirm(`Suspend ${name}'s account? They will be signed out and unable to sign in.`)) {
        throw new Error("Not resolved.");
      }
      return change(`/${encodeURIComponent(ticket.id)}/status`,
        { status: "resolved", note: text(), suspendUser: suspend.checked });
    }));

    form.append(node("h4", "Actions"), label, note, suspendLabel, buttons, message);
    return form;
  }

  filter.addEventListener("change", loadList);
  loadList();
});
