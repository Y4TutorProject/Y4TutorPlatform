"use strict";

// The list of requests and sessions on the student and tutor dashboards. data-role says which side to show.
document.addEventListener("DOMContentLoaded", () => {
  const list = document.getElementById("sessions-list");
  const pageStatus = document.getElementById("sessions-status");
  if (!list) return;
  const DAY = 24 * 60 * 60 * 1000;
  // Booking and refunds finish in the background, so look again a few times.
  const MAX_REFRESHES = 20;
  const testButtons = list.hasAttribute("data-test-buttons"); // only when DEV_MODE is on
  let refreshes = 0;
  let timer = null;
  // Set when Stripe sends the student back after paying for a session or a tip.
  const returned = new URLSearchParams(window.location.search);
  const paidId = returned.get("paid");
  const tippedId = returned.get("tipped");
  // A session can be tipped for unless its payment was refunded or is disputed.
  const TIPPABLE = ["held", "payout_due", "paid_out"];

  function node(tag, text, className = "") {
    const item = document.createElement(tag);
    if (text) item.textContent = text;
    if (className) item.className = className;
    return item;
  }

  const when = timestamp => new Date(timestamp).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const euro = cents => new Intl.NumberFormat("en-IE", { style: "currency", currency: "EUR" }).format(cents / 100);

  function send(path, body) {
    return requestJSON("/api/dashboard" + path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": list.dataset.csrf },
      body: JSON.stringify(body || {}),
    });
  }

  // Disputes are help tickets in the moderation service, which checks the users CSRF token.
  async function moderation(route, body) {
    const { csrf_token: token } = await requestJSON("/api/users/auth/csrf");
    return requestJSON("/api/moderation/help-tickets/session-disputes" + route, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": token },
      body: JSON.stringify(body),
    });
  }
  const dispute = (path, message) => moderation("", { sessionId: decodeURIComponent(path), message });
  const answer = (path, accept, message) => moderation("/answer", { sessionId: decodeURIComponent(path), accept, message });

  // What an admin decided about a disputed payment, or "".
  function decisionText(payment, tutor) {
    const reason = payment && payment.refundReason;
    if (reason === "complaint_accepted") return tutor ? "You accepted the student's complaint." : "Your tutor accepted your complaint.";
    if (reason === "complaint_unanswered") return tutor ? "You did not answer the student's complaint in time." : "Your tutor did not answer your complaint in time.";
    const decision = payment && payment.disputeDecision;
    if (!decision) return "";
    if (decision.outcome === "refund") return "An admin decided the student is refunded in full.";
    if (decision.outcome === "partial_refund") return `An admin decided the student is refunded ${euro(decision.refundAmount)} and the tutor is paid the rest.`;
    return "An admin decided the tutor is paid.";
  }

  // Adds the tip, or the button to give one, to a completed session.
  function withTip(item, path, [label, style, text, actions]) {
    const tutor = item.role === "tutor";
    const tip = item.payment && item.payment.tip;
    if (tip && tip.status !== "awaiting_payment") {
      const said = tutor
        ? `The student tipped you ${euro(tip.amount)}. ${tip.status === "paid_out" ? "It was paid out to you." : "It is added to your next payout."}`
        : `You tipped ${euro(tip.amount)}. Thank you!`;
      return [label, style, `${text} ${said}`.trim(), actions];
    }
    // disputeEndsAt shows payments has heard the session was completed.
    if (tutor || !item.payment || !item.payment.disputeEndsAt || !TIPPABLE.includes(item.payment.status)) {
      return [label, style, text, actions];
    }
    return [label, style, text, [{
      label: "Tip your tutor", sendLabel: "Pay tip", leaves: true,
      asksPrice: { label: "Tip (€1 to €100). All of it goes to your tutor, less the card fee.", min: "1", max: "100", hidden: true },
      run: async amount => window.location.assign((await send(`/sessions/${path}/tip`, { amount })).url),
    }, ...actions]];
  }

  // What to show for a request or session: [label, badge style, explanation, buttons].
  function describe(item) {
    const tutor = item.role === "tutor";
    const payment = item.payment ? item.payment.status : "awaiting_payment";
    const started = new Date(item.startTime) <= new Date();
    const path = encodeURIComponent(item.id);
    const refund = {
      refund_pending: ["Refunding", "refund", "The refund is being made.", []],
      refunded: ["Refunded", "refund", tutor ? "The student was refunded." : "Your payment was refunded. It can take a few days to reach your account.", []],
      disputed: ["Refund disputed", "disputed", "The tutor disputed the refund. The payment is on hold until an admin decides. You can follow it and reply on the Help page.", []],
    }[payment];

    // The student's bank is taking the payment back, at any stage.
    if (payment === "chargeback") {
      return ["On hold", "disputed", tutor ? "The student's bank is disputing this payment, so it is on hold until the bank decides."
        : "Your bank is disputing this payment. It is on hold until your bank decides.", []];
    }
    if (payment === "charged_back") {
      return ["Charged back", "refund", tutor ? "The student's bank took this payment back." : "Your bank took this payment back.", []];
    }
    if (item.session && item.session.status === "booked") {
      const late = new Date(item.startTime) - new Date() < DAY;
      const question = tutor ? "Cancel this session? The student gets a full refund."
        : late ? "Cancel this session? It starts in less than 24 hours, so your tutor can dispute the refund."
        : "Cancel this session? You will get a full refund.";
      return ["Booked", "booked", "Paid in full.", [
        ...(started ? [] : [{ label: "Cancel session", question, run: () => send(`/sessions/${path}/cancel`) }]),
        ...(testButtons ? [{ label: "Test: complete now", run: () => send(`/sessions/${path}/test-complete`) }] : [])]];
    }
    if (item.session && item.session.status === "completed") return withTip(item, path, (() => {
      const decided = decisionText(item.payment, tutor);
      if (payment === "complaint_review") {
        const until = when(item.payment.complaintReviewEndsAt);
        if (!tutor) return ["On hold", "disputed", `You reported a problem. Your tutor has until ${until} to accept it and refund you, or pass it to an admin. If they do not answer, you are refunded.`, []];
        return ["On hold", "disputed", `The student reported a problem with this session. You can read it on the Help page. Accept it to refund them in full, or reject it to pass it to an admin. If you do not answer by ${until}, the student is refunded.`, [
          { label: "Accept and refund", question: `Refund the student ${euro(item.price)} in full?`, run: () => answer(path, true) },
          { label: "Reject", asksText: "Why do you disagree? An admin will read this, and the student will see it too.",
            sendLabel: "Send to admins", run: message => answer(path, false, message) }]];
      }
      if (payment === "disputed") {
        return ["On hold", "disputed", `${tutor ? "You rejected the student's complaint" : "Your tutor rejected your complaint"}, so an admin will decide. The payment is on hold until then. You can follow it and reply on the Help page.`, []];
      }
      if (refund) return [refund[0], refund[1], `${decided} ${refund[2]}`.trim(), []];
      if (payment === "partial_refund_pending") return ["Completed", "refund", `${decided} The refund is being made.`, []];
      if (payment === "payout_due") {
        return ["Completed", "booked", `${decided || "The dispute period is over."} ${tutor ? "See Payouts for what you are owed." : ""}`.trim(), []];
      }
      if (payment === "paid_out") return ["Completed", "booked", `${decided} ${tutor ? "Paid out to you." : ""}`.trim(), []];
      const ends = payment === "held" && item.payment.disputeEndsAt;
      if (!ends) return ["Completed", "", "", []];
      const open = new Date(ends) > new Date();
      return ["Completed", "", `The payment is held until the dispute period ends on ${when(ends)}.`, [
        ...(!tutor && open ? [{
          label: "Report a problem", asksText: "What went wrong? Your college's admins will read this, and the payment is held until they decide.",
          sendLabel: "Send to admins", run: message => dispute(path, message),
        }] : []),
        ...(testButtons ? [{ label: "Test: skip dispute period", run: () => send(`/sessions/${path}/test-skip-dispute`) }] : [])]];
    })());
    if (item.session && payment === "refund_review") {
      const until = when(item.payment.refundReviewEndsAt);
      if (!tutor) return ["Cancelled", "refund", `You cancelled less than 24 hours before the start. You will be refunded unless your tutor disputes it by ${until}.`, []];
      return ["Cancelled", "refund", `The student cancelled less than 24 hours before the start. They will be refunded unless you dispute it by ${until}.`, [
        { label: "Accept refund", question: "Refund the student in full?", run: () => send(`/sessions/${path}/refund`, { accept: true }) },
        { label: "Dispute refund", asksText: "Why should the student not be refunded? Your college's admins will read this, and the payment is held until they decide.",
          sendLabel: "Send to admins", run: message => dispute(path, message) }]];
    }
    if (item.session) {
      const [label, style, text] = refund || ["Cancelled", "", ""];
      const by = { admin: "Cancelled by an admin.", tutor: "Cancelled by the tutor.", student: "Cancelled by the student." }[item.session.cancelledBy] || "";
      return [label, style, `${by} ${decisionText(item.payment, tutor) || text}`.trim(), []];
    }
    if (refund) return [refund[0], refund[1], `This session could not be booked. ${refund[2]}`, []];
    if (payment !== "awaiting_payment") return ["Confirming", "waiting", "Payment received. The session is being booked.", []];
    if (item.status === "closed") return ["Closed", "", `The ${item.closedBy} turned this down or cancelled it.`, []];
    if (!["requested", "open"].includes(item.status) || started) return ["Expired", "", "This was not booked in time.", []];
    const close = label => ({ label, run: () => send(`/proposals/${path}/close`) });
    if (item.status === "requested") {
      if (!tutor) return ["Requested", "waiting", "Waiting for the tutor to accept and set a price.", [close("Cancel request")]];
      return ["Requested", "waiting", "Set your price to accept. The session is booked when the student pays.", [
        { label: "Accept", primary: true, asksPrice: true, run: price => send(`/proposals/${path}/accept`, { price }) },
        close("Decline")]];
    }
    if (tutor) return ["Accepted", "waiting", "Waiting for the student to pay.", [close("Withdraw")]];
    return ["Accepted", "waiting", "Your tutor accepted. The session is booked once you pay.", [{
      label: `Pay ${euro(item.price)}`, primary: true, leaves: true,
      run: async () => window.location.assign((await send(`/proposals/${path}/pay`)).url),
    }, close("Decline")]];
  }

  function card(item) {
    const [label, style, text, actions] = describe(item);
    const row = node("li", "", "session-item");
    const top = node("div", "", "session-item-top");
    top.append(node("h3", item.moduleName), node("span", label, `session-badge session-badge-${style || "closed"}`));
    row.append(top, node("p", `${item.role === "tutor" ? "Student" : "Tutor"}: ${item.displayName} · ${when(item.startTime)} to ${when(item.endTime)}${item.price ? ` · ${euro(item.price)}` : ""}`, "session-facts"));
    if (text) row.append(node("p", text));
    const error = node("p", "", "session-error");
    error.setAttribute("role", "alert");
    const buttons = node("div", "", "session-buttons");
    let price = null;
    const pricing = actions.find(action => action.asksPrice);
    if (pricing) {
      // A tip's amount is hidden until its button is clicked. A tutor's price is always shown.
      const { label: text, min, max, hidden } = { label: "Price (€)", min: "0.5", max: "1000", hidden: false,
        ...(pricing.asksPrice === true ? {} : pricing.asksPrice) };
      const label = node("label", text, "session-price");
      label.hidden = hidden;
      price = node("input", "", "form-control");
      Object.assign(price, { type: "number", min, max, step: "0.01", required: true });
      label.append(price);
      buttons.append(label);
    }
    let message = null;
    const asking = actions.find(action => action.asksText);
    if (asking) {
      const label = node("label", asking.asksText, "session-message");
      label.hidden = true;
      message = node("textarea", "", "form-control");
      Object.assign(message, { rows: 3, maxLength: 2000, required: true });
      label.append(message);
      row.append(label);
    }
    for (const action of actions) {
      const button = node("button", action.label, action.primary ? "btn btn-dark" : "btn btn-outline-secondary");
      button.type = "button";
      button.addEventListener("click", async () => {
        const field = action.asksText ? message : action.asksPrice ? price : null;
        if (field && field.parentElement.hidden) {
          // The first click opens the box. The second sends what was written.
          field.parentElement.hidden = false;
          button.textContent = action.sendLabel;
          field.focus();
          return;
        }
        if (action.question && !window.confirm(action.question)) return;
        if (action.asksPrice && !price.reportValidity()) return;
        if (action.asksText && !message.value.trim()) {
          error.textContent = "Write what happened first.";
          return;
        }
        buttons.querySelectorAll("button").forEach(other => { other.disabled = true; });
        error.textContent = "";
        try {
          await action.run(action.asksText ? message.value.trim() : price && Math.round(Number(price.value) * 100));
          refreshes = 0;
          if (!action.leaves) {
            await load();
            document.dispatchEvent(new CustomEvent("session-changed"));
          }
        } catch (problem) {
          error.textContent = errorMessage(problem);
          buttons.querySelectorAll("button").forEach(other => { other.disabled = false; });
        }
      });
      buttons.append(button);
    }
    if (actions.length) row.append(buttons);
    row.append(error);
    return row;
  }

  async function load() {
    clearTimeout(timer);
    try {
      const sessions = (await requestJSON("/api/dashboard/sessions/mine")).sessions
        .filter(item => item.role === list.dataset.role);
      list.replaceChildren(...sessions.map(card));
      const busy = sessions.some(item => {
        const payment = item.payment && item.payment.status;
        return payment === "confirming" || payment === "refund_pending" || payment === "partial_refund_pending"
          || (payment === "complaint_review" && new Date(item.payment.complaintReviewEndsAt) <= new Date())
          || (payment === "held" && (!item.session || item.session.status === "cancelled"
            || (item.session.status === "completed" && !item.payment.disputeEndsAt)));
      });
      const waiting = sessions.some(item => (item.id === paidId && item.payment && item.payment.status === "awaiting_payment")
        || (item.id === tippedId && item.payment && item.payment.tip && item.payment.tip.status === "awaiting_payment"));
      pageStatus.textContent = waiting ? "Checking your payment…" : sessions.length ? "" : "No sessions yet.";
      if ((busy || waiting) && refreshes++ < MAX_REFRESHES) timer = setTimeout(load, 2000);
      else if (waiting) pageStatus.textContent = "Your payment has not been confirmed yet. Reload this page in a minute before paying again.";
    } catch (error) {
      pageStatus.textContent = errorMessage(error);
      if (error.status === 401) window.location.replace("/login");
    }
  }

  document.addEventListener("session-requested", load);
  load();
});
