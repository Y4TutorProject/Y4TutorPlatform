"use strict";

// The Tickets page for college and platform admins: tickets made from reports, and help
// tickets people raised themselves. Both are worked on the same way.
// Reads and changes tickets through the moderation API with the users session.
document.addEventListener("DOMContentLoaded", () => {
  const section = document.getElementById("tickets");
  if (!section) return;
  const REPORTS = "/api/moderation/tickets";
  const HELP = "/api/moderation/help-tickets";
  const MUTES = "/api/moderation/mutes";
  const RESTRICTIONS = "/api/moderation/restrictions";
  const list = document.getElementById("ticket-list");
  const detail = document.getElementById("ticket-detail");
  const status = document.getElementById("tickets-status");
  const filter = document.getElementById("ticket-status-filter");
  const muted = { list: document.getElementById("muted-list"), status: document.getElementById("muted-status") };
  const restricted = { list: document.getElementById("restricted-list"), status: document.getElementById("restricted-status") };
  const isPlatform = section.dataset.scope === "platform";
  const STATUS_LABELS = { open: "Open", in_progress: "In progress", resolved: "Resolved", dismissed: "Dismissed" };
  const REASON_LABELS = { harassment: "Harassment", spam: "Spam", inappropriate: "Inappropriate", other: "Other",
    // Raised automatically by the reviews service (YGPT-89).
    low_ratings: "Gets many low ratings", harsh_reviews: "Gives many low ratings" };
  let selectedId = null;
  // Tickets only hold a college ID. Names are given to platform admins, who see every college.
  const collegeNames = JSON.parse(section.dataset.collegeNames || "{}");

  function withCollege(text, ticket) {
    const college = collegeNames[ticket.collegeId];
    return college ? `${text} · ${college}` : text;
  }

  function raisedBy(ticket) {
    return `Raised by ${person(ticket.requesterUsername, ticket.requesterId)}`;
  }

  // Who the ticket is with, when that is not obvious from the page.
  function holderBadges(ticket) {
    if (ticket.escalatedAt) return [badge("Escalated", "escalated")];
    if (isPlatform && ticket.level === "college") return [badge("With college", "college")];
    if (!isPlatform && ticket.level === "platform") return [badge("With platform admins", "college")];
    return [];
  }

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
  async function change(url, body) {
    const { csrf_token } = await requestJSON("/api/users/auth/csrf");
    return requestJSON(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf_token },
      body: JSON.stringify(body || {}),
    });
  }

  function notifyTicketUpdated(ticket) {
    fetch(`/api/dashboard/help-tickets/${encodeURIComponent(ticket.id)}/notify`, {
      method: "POST",
      headers: { "X-CSRFToken": section.dataset.notificationCsrf },
    }).then((response) => {
      if (!response.ok) throw new Error(`Notification request failed (${response.status})`);
    }).catch((error) => {
      console.error("Unable to send ticket notification:", error);
    });
  }

  const euro = cents => new Intl.NumberFormat("en-IE", { style: "currency", currency: "EUR" }).format(cents / 100);

  // The session payment a dispute is holding, for the admins deciding it.
  function paymentFacts(payment) {
    const student = person(payment.studentUsername, payment.studentId);
    const tutor = person(payment.tutorUsername, payment.tutorId);
    const what = payment.kind === "complaint"
      ? `${student} reported a problem with a session with ${tutor}, who rejected it.`
      : `${tutor} disputes refunding ${student}, who cancelled less than 24 hours before the session.`;
    return node("p", `${what} The ${euro(payment.amount)} payment is on hold until this ticket is resolved. Both of them can read and reply to this ticket.`, "ticket-payment");
  }

  const REFUND_REASONS = {
    cancelled: "cancelled", late_cancellation: "late cancellation", complaint_accepted: "complaint accepted by the tutor",
    complaint_unanswered: "complaint the tutor did not answer", dispute: "admin refunded in full",
    partial_refund: "admin refunded part", chargeback: "chargeback by the bank",
  };

  // Each person's refunds, complaints and chargebacks, so admins can spot someone gaming refunds.
  function historyPanel(history) {
    const panel = node("div", null, "ticket-refund-history");
    if (!history) {
      panel.append(node("p", "Refund history could not be loaded. Try again soon.", "ticket-facts"));
      return panel;
    }
    for (const entry of history) {
      const name = person(entry.username, entry.userId);
      const heading = node("h5", name);
      if (entry.flagged) heading.append(" ", badge("Flagged: chargeback as a student", "escalated"));
      const roles = node("dl", null, "ticket-history-roles");
      for (const [role, data] of [["As a student", entry.asStudent], ["As a tutor", entry.asTutor]]) {
        if (!data.paidSessions && !data.refunds && !data.chargebacks) continue;
        roles.append(node("dt", role), node("dd", [
          `${data.paidSessions} paid ${data.paidSessions === 1 ? "session" : "sessions"}`,
          `${data.refunds} ${data.refunds === 1 ? "refund" : "refunds"} (${euro(data.refundedTotal)})`,
          `${data.complaints} ${data.complaints === 1 ? "complaint" : "complaints"}`,
          `${data.refundDisputes} disputed ${data.refundDisputes === 1 ? "refund" : "refunds"}`,
          `${data.chargebacks} ${data.chargebacks === 1 ? "chargeback" : "chargebacks"}`,
          `${data.last30Days} refunds or chargebacks in the last 30 days`].join(" · ")));
      }
      if (!roles.children.length) roles.append(node("dd", "No paid sessions yet."));
      panel.append(heading, roles);
      if (entry.recent.length) {
        const list = node("ul", null, "ticket-history-recent");
        for (const item of entry.recent) {
          list.append(node("li", `${when(item.at)} · ${euro(item.amount)} · ${REFUND_REASONS[item.reason] || item.reason} · as the ${item.role}`));
        }
        panel.append(list);
      }
    }
    return panel;
  }

  // What an automatic ticket from the payments service is about.
  function automaticFacts(automatic) {
    const what = { pair: "A student and tutor with repeated refunds together.", person: "One person with frequent refunds.",
      chargeback: "A student's bank took back a payment." }[automatic.kind];
    const review = automatic.underReview
      ? " The student's account is under review: they cannot use it until this ticket is resolved." : "";
    return node("p", `${what} Opened automatically. Nobody else can see this ticket.${review}`, "ticket-payment");
  }

  // For a student under review after a chargeback. Only platform admins can close an account.
  function accountFields() {
    const outcome = choice("ticket-account-outcome", "When resolving, what happens to the student's account?", [
      ["reinstate", "Let them back in"],
      ["close", `Close their account, and cancel and refund their upcoming sessions${isPlatform ? "" : " (platform admins only: escalate it)"}`],
    ]);
    return {
      parts: outcome.parts,
      read() {
        const accountOutcome = outcome.select.value;
        const question = accountOutcome === "close"
          ? "Close this student's account? Their upcoming sessions are cancelled and refunded, and they cannot sign up again with this email."
          : "Let this student use their account again?";
        if (!window.confirm(question)) throw new Error("Not resolved.");
        return { accountOutcome };
      },
    };
  }

  function accountOutcomeText(resolution) {
    if (resolution.account === "reinstate") return ", letting the student back in";
    if (resolution.account !== "close") return "";
    const count = resolution.cancelledSessions;
    return `, closing the student's account${count ? ` and cancelling ${count} upcoming ${count === 1 ? "session" : "sessions"}, which are refunded` : ""}`;
  }

  function paymentOutcomeText(decision, amount, resolution) {
    if (!decision) return "";
    if (resolution.byTutor) return ", by the tutor accepting the complaint and refunding the student";
    if (resolution.tutorDidNotAnswer) return " because the tutor did not answer, refunding the student";
    if (decision.outcome === "refund") return resolution.lateCancellation ? ", refunding the student less the cancellation fee" : ", refunding the student in full";
    if (decision.outcome === "partial_refund") return `, refunding ${euro(decision.refundAmount)} and paying the tutor the rest of ${euro(amount)}`;
    return ", paying the tutor";
  }

  // What happens to the payment when a dispute is resolved.
  // A tutor disputing a late cancellation gets at most half the price (decision 036).
  function paymentFields(payment) {
    const late = payment.kind === "refund_dispute";
    const least = late ? payment.amount - Math.floor(payment.amount / 2) : 1;
    const outcome = choice("ticket-payment-outcome", "When resolving, what happens to the payment?", late ? [
      ["refund", "Refund the student less the usual cancellation fee. The tutor gets nothing"],
      ["partial_refund", `Pay the tutor part of it, up to half (${euro(payment.amount - least)}), and refund the student the rest`],
    ] : [
      ["pay_tutor", "Pay the tutor"], ["refund", `Refund the student in full (${euro(payment.amount)})`],
      ["partial_refund", "Refund part of it, and pay the tutor the rest"],
    ]);
    const label = node("label", "Refund to the student (€)", "form-label mt-3");
    label.htmlFor = "ticket-refund-amount";
    const amount = node("input", null, "form-control");
    Object.assign(amount, { id: "ticket-refund-amount", type: "number", min: String(least / 100), step: "0.01", max: String((payment.amount - 1) / 100) });
    const amountBox = node("div");
    amountBox.append(label, amount);
    const update = () => { amountBox.hidden = outcome.select.value !== "partial_refund"; };
    outcome.select.addEventListener("change", update);
    update();
    return {
      parts: [...outcome.parts, amountBox],
      read() {
        const paymentOutcome = outcome.select.value;
        if (paymentOutcome !== "partial_refund") {
          const question = paymentOutcome !== "refund" ? "Pay the tutor for this session?"
            : late ? "Refund the student less the cancellation fee? The tutor gets nothing." : `Refund the student ${euro(payment.amount)}?`;
          if (!window.confirm(question)) throw new Error("Not resolved.");
          return { paymentOutcome };
        }
        const refundAmount = Math.round(Number(amount.value) * 100);
        if (!(refundAmount >= least && refundAmount < payment.amount)) {
          throw new Error(late ? `Enter a refund of at least ${euro(least)} and less than ${euro(payment.amount)}.` : `Enter a refund of less than ${euro(payment.amount)}.`);
        }
        if (!window.confirm(`Refund the student ${euro(refundAmount)} and pay the tutor the rest?`)) throw new Error("Not resolved.");
        return { paymentOutcome, refundAmount };
      },
    };
  }

  function badge(text, kind) {
    return node("span", text, `ticket-badge ticket-badge-${kind}`);
  }

  async function loadList() {
    status.textContent = "Loading tickets…";
    try {
      const wanted = filter.value;
      const query = wanted && wanted !== "active" ? `status=${encodeURIComponent(wanted)}` : "";
      const [reported, raised] = await Promise.all([
        requestJSON(`${REPORTS}?${query}`), requestJSON(`${HELP}?view=queue&${query}`),
      ]);
      let tickets = [...reported.tickets.map(t => ({ ...t, base: REPORTS })), ...raised.tickets.map(t => ({ ...t, base: HELP }))]
        .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
      if (wanted === "active") tickets = tickets.filter(t => t.status === "open" || t.status === "in_progress");
      list.replaceChildren(...tickets.map(ticketItem));
      status.textContent = tickets.length ? "" : "No tickets to show.";
    } catch (error) {
      list.replaceChildren();
      failed(error);
    }
  }

  // Fills one of the lists of people below the tickets.
  async function loadPeople(url, field, people, itemFor, emptyText, message) {
    try {
      const found = (await requestJSON(url))[field];
      people.list.replaceChildren(...found.map(itemFor));
      people.status.textContent = message || (found.length ? "" : emptyText);
    } catch (error) {
      people.list.replaceChildren();
      people.status.textContent = errorMessage(error);
      if (error.status === 401) window.location.replace("/login");
    }
  }

  const loadMuted = message => loadPeople(MUTES, "mutes", muted, mutedItem, "Nobody is muted.", message);
  const loadRestricted = message => loadPeople(RESTRICTIONS, "restrictions", restricted, restrictedItem,
    "Nobody is suspended, banned or removed as a tutor.", message);

  // One person, with their ticket and a button that undoes what was done to them.
  // undo is { text, question, run }, or null if this admin cannot undo it.
  function personItem(name, parts, ticketId, undo, status) {
    const item = node("li", null, "muted-user");
    const details = node("div", null, "muted-user-details");
    details.append(node("strong", name), ...parts);
    const buttons = node("div", null, "ticket-buttons");
    if (ticketId) {
      const view = node("button", "View ticket", "btn btn-sm btn-outline-secondary");
      view.type = "button";
      view.setAttribute("aria-label", `View the ticket about ${name}`);
      view.addEventListener("click", () => openTicket(REPORTS, ticketId));
      buttons.append(view);
    }
    if (undo) {
      const button = node("button", undo.text, "btn btn-sm btn-dark");
      button.type = "button";
      button.setAttribute("aria-label", `${undo.text}: ${name}`);
      button.addEventListener("click", async () => {
        if (!window.confirm(undo.question)) return;
        button.disabled = true;
        status.textContent = "Saving…";
        try {
          await undo.run();
        } catch (error) {
          status.textContent = errorMessage(error);
          if (error.status === 401) window.location.replace("/login");
          button.disabled = false;
        }
      });
      buttons.append(button);
    }
    item.append(details, buttons);
    return item;
  }

  function mutedItem(mute) {
    const name = person(mute.username, mute.userId);
    const by = mute.mutedByUsername ? ` · Muted by ${mute.mutedByUsername}` : "";
    return personItem(name, [
      node("p", mute.message),
      node("span", withCollege(`Until ${when(mute.mutedUntil)}${by}`, mute), "ticket-item-meta"),
    ], mute.ticketId, {
      text: "Unmute",
      question: `Unmute ${name}? They will be able to send messages straight away.`,
      run: async () => {
        await change(`${MUTES}/${encodeURIComponent(mute.userId)}/end`);
        await loadMuted(`${name} can send messages again.`);
      },
    }, muted.status);
  }

  function restrictedItem(restriction) {
    const name = person(restriction.username, restriction.userId);
    const { label, undo, question, done } = {
      suspended: { label: "Suspended", undo: "Lift suspension", question: `Lift ${name}'s suspension? They will be able to sign in again.`, done: `${name} can sign in again.` },
      banned: { label: "Banned", undo: "Lift ban", question: `Lift ${name}'s ban? They will be able to sign in again. Cancelled sessions stay cancelled.`, done: `${name} can sign in again.` },
      tutor_removed: { label: "Tutor status removed", undo: "Restore tutor status", question: `Make ${name} a tutor again? Cancelled sessions stay cancelled.`, done: `${name} is a tutor again.` },
    }[restriction.type];
    const by = restriction.at ? `${restriction.byUsername ? `By ${restriction.byUsername} · ` : ""}${when(restriction.at)}` : "No ticket";
    const top = node("p");
    top.append(badge(label, "escalated"));
    return personItem(name, [top, node("span", withCollege(by, restriction), "ticket-item-meta")], restriction.ticketId,
      restriction.canUndo ? {
        text: undo,
        question,
        run: async () => {
          await change(`${RESTRICTIONS}/${encodeURIComponent(restriction.userId)}/undo`, { type: restriction.type });
          await loadRestricted(done);
        },
      } : null, restricted.status);
  }

  function ticketItem(ticket) {
    const item = node("li");
    const button = node("button", null, "ticket-item");
    button.type = "button";
    button.setAttribute("aria-current", String(ticket.id === selectedId));
    const top = node("span", null, "ticket-item-top");
    const isHelp = ticket.base === HELP;
    top.append(node("strong", isHelp ? ticket.subject : person(ticket.reportedUsername, ticket.reportedUserId)),
      badge(STATUS_LABELS[ticket.status], ticket.status));
    top.append(...holderBadges(ticket));
    button.append(top, node("span", withCollege(isHelp ? raisedBy(ticket) : reportSummary(ticket), ticket), "ticket-item-meta"),
      node("span", `Updated ${when(ticket.updatedAt)}`, "ticket-item-meta"));
    button.addEventListener("click", () => openTicket(ticket.base, ticket.id));
    item.append(button);
    return item;
  }

  function reportSummary(ticket) {
    const reasons = ticket.reasons.map(r => REASON_LABELS[r] || r).join(", ");
    return `${ticket.reportCount} ${ticket.reportCount === 1 ? "report" : "reports"} · ${reasons}`;
  }

  async function openTicket(base, id) {
    selectedId = id;
    for (const button of list.querySelectorAll(".ticket-item")) button.setAttribute("aria-current", "false");
    try {
      renderDetail({ ...await requestJSON(`${base}/${encodeURIComponent(id)}`), base });
      detail.hidden = false;
      detail.focus();
      loadList();
    } catch (error) {
      failed(error);
    }
  }

  function renderDetail(ticket) {
    const isHelp = ticket.base === HELP;
    const name = isHelp ? null : person(ticket.reportedUsername, ticket.reportedUserId);
    const heading = node("div", null, "ticket-detail-heading");
    heading.append(node("h3", isHelp ? ticket.subject : `Reported: ${name}`), badge(STATUS_LABELS[ticket.status], ticket.status));
    heading.append(...holderBadges(ticket));

    const facts = node("p", withCollege(`${isHelp ? `${raisedBy(ticket)} · ` : ""}Opened ${when(ticket.createdAt)}`, ticket), "ticket-facts");
    if (ticket.escalatedAt) facts.textContent += ` · Escalated ${when(ticket.escalatedAt)}`;
    if (isPlatform && !ticket.collegeId) facts.textContent += " · No college";

    const parts = [heading, facts, ...(ticket.payment ? [paymentFacts(ticket.payment)] : []),
      ...(ticket.automatic ? [automaticFacts(ticket.automatic)] : []),
      node("h4", isHelp ? "Messages" : "Reports"), isHelp ? messageList(ticket) : reportList(ticket)];
    // Report tickets have a history of their own, about earlier reports.
    if (isHelp && "history" in ticket) parts.push(node("h4", "Refund history"), historyPanel(ticket.history));
    if (!isHelp) parts.push(node("h4", "Report history"), historyList(ticket, name));
    // A college admin reads a ticket they raised as its requester, so it comes without notes.
    const raisedByMe = !ticket.notes;
    if (!raisedByMe) parts.push(node("h4", "Internal notes"), noteList(ticket));
    if (ticket.resolution) {
      const by = person(ticket.resolution.byUsername, ticket.resolution.byId);
      parts.push(node("p", `${STATUS_LABELS[ticket.status]} by ${by}${outcomeText(ticket.resolution, name)}${ticket.resolution.hiddenReview ? " and hid the review" : ""}${paymentOutcomeText(ticket.resolution.payment, ticket.payment && ticket.payment.amount, { ...ticket.resolution, lateCancellation: Boolean(ticket.payment && ticket.payment.kind === "refund_dispute") })}${accountOutcomeText(ticket.resolution)} · ${when(ticket.resolution.at)}`, "ticket-outcome"));
      if (ticket.resolution.userMessage) parts.push(node("h4", `Message sent to ${name}`), node("p", ticket.resolution.userMessage, "text-break"));
    } else if (raisedByMe) {
      parts.push(replyForm(ticket, "Reply to platform admins"));
    } else if (!ticket.canAct) {
      parts.push(node("p", isPlatform
        ? "This ticket is with the college's admins. You can act on it if they escalate it."
        : "This ticket is with platform admins. You can still read it.", "ticket-outcome"));
    } else {
      // Nobody raised an automatic ticket, so there is nobody to reply to.
      if (isHelp && !ticket.automatic) parts.push(replyForm(ticket, ticket.payment ? "Reply to the student and tutor (they can both see this)"
        : `Reply to ${person(ticket.requesterUsername, ticket.requesterId)} (they can see this)`));
      parts.push(actions(ticket, name));
    }
    detail.replaceChildren(...parts);
  }

  // What happened to the reported person. Older tickets only say whether they were suspended.
  function outcomeText(resolution, name) {
    const undone = resolution.undoneAt ? `, undone by ${resolution.undoneByUsername || "an admin"} on ${when(resolution.undoneAt)}` : "";
    if (resolution.suspendedUser) return ` and suspended ${name}${undone}`;
    const count = resolution.cancelledSessions;
    const cancelled = count ? `, cancelling ${count} upcoming session${count === 1 ? "" : "s"}` : "";
    if (resolution.action === "ban") return ` and banned ${name}${cancelled}${undone}`;
    if (resolution.action === "remove_tutor") return ` and removed ${name}'s tutor status${cancelled}${undone}`;
    if (resolution.action === "warn") return ` and warned ${name}`;
    if (resolution.action === "mute") {
      const ended = resolution.unmutedAt ? `, unmuted early by ${resolution.unmutedByUsername || "an admin"} on ${when(resolution.unmutedAt)}` : "";
      return ` and muted ${name} until ${when(resolution.mutedUntil)}${ended}`;
    }
    return "";
  }

  function choice(id, labelText, options) {
    const label = node("label", labelText, "form-label mt-3");
    label.htmlFor = id;
    const select = node("select", null, "form-select");
    select.id = id;
    for (const [value, text] of options) {
      const option = node("option", text);
      option.value = value;
      select.append(option);
    }
    return { select, parts: [label, select] };
  }

  // What to do to the reported person when resolving. Suspended and banned
  // people cannot sign in to read a message; the other actions need one.
  function userActionFields(name) {
    const action = choice("ticket-user-action", `When resolving, what should happen to ${name}?`, [
      ["", "No action"], ["warn", "Warn them"], ["mute", "Stop them sending messages"], ["suspend", "Suspend their account"],
      ...(isPlatform ? [["remove_tutor", "Remove their tutor status and cancel sessions they teach"], ["ban", "Ban them and cancel their sessions"]] : []),
    ]);
    const days = choice("ticket-mute-days", "For how long?", [["1", "1 day"], ["7", "7 days"], ["30", "30 days"]]);
    const label = node("label", `Message to ${name} (they will see this)`, "form-label mt-3");
    label.htmlFor = "ticket-user-message";
    const message = node("textarea", null, "form-control");
    message.id = "ticket-user-message";
    message.rows = 3;
    message.maxLength = 1000;
    const daysBox = node("div");
    daysBox.append(...days.parts);
    const messageBox = node("div");
    messageBox.append(label, message);
    const update = () => {
      daysBox.hidden = action.select.value !== "mute";
      messageBox.hidden = !["warn", "mute", "remove_tutor"].includes(action.select.value);
    };
    action.select.addEventListener("change", update);
    update();
    return {
      parts: [...action.parts, daysBox, messageBox],
      // The fields to send, after checking them with the admin.
      read() {
        const kind = action.select.value;
        if (!kind) return {};
        if (kind === "suspend" || kind === "ban") {
          const question = kind === "suspend"
            ? `Suspend ${name}'s account? They will be signed out and unable to sign in.`
            : `Ban ${name} from the platform? They will be signed out and unable to sign in, and their upcoming sessions will be cancelled. Only platform admins can lift the ban.`;
          if (!window.confirm(question)) throw new Error("Not resolved.");
          return { action: kind };
        }
        const userMessage = message.value.trim();
        if (!userMessage) throw new Error(`Write a message to ${name} first.`);
        return { action: kind, userMessage, ...(kind === "mute" ? { muteDays: Number(days.select.value) } : {}) };
      },
    };
  }

  // Other tickets about the same person, so admins can see whether this has happened before.
  function historyList(ticket, name) {
    if (!ticket.history.length) return node("p", `No other tickets about ${name}.`, "ticket-muted");
    const history = node("ul", null, "ticket-history");
    for (const other of ticket.history) {
      const item = node("li");
      const button = node("button", null, "ticket-item");
      button.type = "button";
      const top = node("span", null, "ticket-item-top");
      top.append(node("strong", reportSummary(other)), badge(STATUS_LABELS[other.status], other.status));
      const action = other.resolution && (other.resolution.suspendedUser ? "suspend" : other.resolution.action);
      if (action) top.append(badge({ warn: "Warned", mute: "Muted", suspend: "Suspended", ban: "Banned", remove_tutor: "Tutor removed" }[action], "escalated"));
      button.append(top, node("span", withCollege(`Opened ${when(other.createdAt)}`, other), "ticket-item-meta"));
      button.addEventListener("click", () => openTicket(REPORTS, other.id));
      item.append(button);
      history.append(item);
    }
    return history;
  }

  function noteList(ticket) {
    const notes = node("ul", null, "ticket-notes");
    for (const note of ticket.notes) {
      const item = node("li");
      item.append(node("p", note.text), node("small", `${person(note.authorUsername, note.authorId)} · ${when(note.createdAt)}`));
      notes.append(item);
    }
    if (!ticket.notes.length) notes.append(node("li", "No notes yet.", "ticket-muted"));
    return notes;
  }

  function messageList(ticket) {
    const messages = node("ol", null, "ticket-messages");
    for (const message of ticket.messages) {
      const item = node("li", null, message.fromAdmin ? "from-admin" : "");
      item.append(node("p", message.text),
        node("small", `${person(message.authorUsername, message.authorId)}${message.fromAdmin ? " (admin)" : ""} · ${when(message.createdAt)}`));
      messages.append(item);
    }
    return messages;
  }

  function reportList(ticket) {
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
        copy.append(node("small", `${ticket.source === "review" ? "Written" : "Sent"} ${when(report.content.sentAt)}`));
      }
      item.append(copy);
      reports.append(item);
    }
    return reports;
  }

  function replyForm(ticket, labelText) {
    const form = node("form", null, "ticket-actions");
    const label = node("label", labelText, "form-label");
    label.htmlFor = "ticket-reply";
    const reply = node("textarea", null, "form-control");
    reply.id = "ticket-reply";
    reply.rows = 3;
    reply.maxLength = 2000;
    reply.required = true;
    const buttons = node("div", null, "ticket-buttons");
    const submit = node("button", "Send reply", "btn btn-dark");
    submit.type = "submit";
    buttons.append(submit);
    const message = node("p", null, "ticket-action-status");
    message.setAttribute("role", "status");
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (submit.disabled) return;
      const note = document.getElementById("ticket-note");
      if (note && note.value.trim()) {
        message.textContent = "Save or clear your note first.";
        return;
      }
      submit.disabled = true;
      message.textContent = "Sending…";
      try {
        await change(`${ticket.base}/${encodeURIComponent(ticket.id)}/replies`, { message: reply.value });
        if (ticket.base === HELP) notifyTicketUpdated(ticket);
        await openTicket(ticket.base, ticket.id);
      } catch (error) {
        message.textContent = errorMessage(error);
        if (error.status === 401) window.location.replace("/login");
        submit.disabled = false;
      }
    });
    form.append(node("h4", "Reply"), label, reply, buttons, message);
    return form;
  }

  function actions(ticket, name) {
    const isHelp = ticket.base === HELP; // nobody is reported, so there is nobody to act against
    const underReview = Boolean(ticket.automatic && ticket.automatic.underReview);
    const userAction = isHelp ? (ticket.payment ? paymentFields(ticket.payment) : underReview ? accountFields() : null)
      : userActionFields(name);
    const form = node("form", null, "ticket-actions");
    form.noValidate = true;
    const label = node("label", "Note (only admins see this)", "form-label");
    label.htmlFor = "ticket-note";
    const note = node("textarea", null, "form-control");
    note.id = "ticket-note";
    note.rows = 3;
    note.maxLength = 2000;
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
          const reply = document.getElementById("ticket-reply");
          if (reply && reply.value.trim()) throw new Error("Send or clear your reply first.");
          await run();
          await openTicket(ticket.base, ticket.id);
        } catch (error) {
          message.textContent = errorMessage(error);
          if (error.status === 401) window.location.replace("/login");
          for (const other of buttons.querySelectorAll("button")) other.disabled = false;
        }
      });
      return item;
    }

    const path = `${ticket.base}/${encodeURIComponent(ticket.id)}`;
    const text = () => note.value.trim();
    // Help tickets notify the requester after a status change. Notes and escalations do not.
    const updateStatus = async (body) => {
      await change(`${path}/status`, body);
      if (isHelp) notifyTicketUpdated(ticket);
    };
    buttons.append(button("Add note", "btn-outline-secondary", () => {
      if (!text()) throw new Error("Write a note first.");
      return change(`${path}/notes`, { note: text() });
    }));
    if (ticket.status === "open") {
      buttons.append(button("Start working on it", "btn-outline-secondary",
        () => updateStatus({ status: "in_progress", note: text() })));
    }
    if (!isPlatform) {
      buttons.append(button("Escalate to platform admins", "btn-outline-secondary",
        () => change(`${path}/escalate`, { note: text() })));
    }
    // A held payment or an account under review needs a decision, so these can only be resolved.
    if (!ticket.payment && !underReview) {
      buttons.append(button("Dismiss", "btn-outline-secondary",
        () => updateStatus({ status: "dismissed", note: text() })));
    }
    buttons.append(button("Resolve", "btn-dark", async () => {
      const chosen = userAction ? userAction.read() : {};
      await updateStatus({ status: "resolved", note: text(), ...chosen, ...(hide && hide.checked ? { hideReview: true } : {}) });
      if (chosen.action === "mute") loadMuted();
      else if (chosen.action) loadRestricted();
    }));

    // A ticket about one review can hide it when resolved (YGPT-89).
    let hide = null;
    const hideParts = [];
    if (ticket.canHideReview) {
      const box = node("div", null, "form-check mt-3");
      hide = node("input", null, "form-check-input");
      hide.type = "checkbox";
      hide.id = "ticket-hide-review";
      const hideLabel = node("label", "When resolving, hide this review. It stays stored, but nobody sees it and it no longer counts in ratings.", "form-check-label");
      hideLabel.htmlFor = hide.id;
      box.append(hide, hideLabel);
      hideParts.push(box);
    }

    form.append(node("h4", "Actions"), label, note, ...(userAction ? userAction.parts : []), ...hideParts, buttons, message);
    return form;
  }

  filter.addEventListener("change", loadList);
  loadList();
  loadMuted();
  loadRestricted();
});
