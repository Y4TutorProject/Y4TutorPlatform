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
  // Set when Stripe sends the student back after paying.
  const paidId = new URLSearchParams(window.location.search).get("paid");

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

  // What to show for a request or session: [label, badge style, explanation, buttons].
  function describe(item) {
    const tutor = item.role === "tutor";
    const payment = item.payment ? item.payment.status : "awaiting_payment";
    const started = new Date(item.startTime) <= new Date();
    const path = encodeURIComponent(item.id);
    const refund = {
      refund_pending: ["Refunding", "refund", "The refund is being made.", []],
      refunded: ["Refunded", "refund", tutor ? "The student was refunded." : "Your payment was refunded. It can take a few days to reach your account.", []],
      disputed: ["Refund disputed", "disputed", "The tutor disputed the refund. The payment is on hold until an admin decides.", []],
    }[payment];

    if (item.session && item.session.status === "booked") {
      const late = new Date(item.startTime) - new Date() < DAY;
      const question = tutor ? "Cancel this session? The student gets a full refund."
        : late ? "Cancel this session? It starts in less than 24 hours, so your tutor can dispute the refund."
        : "Cancel this session? You will get a full refund.";
      return ["Booked", "booked", "Paid in full.", [
        ...(started ? [] : [{ label: "Cancel session", question, run: () => send(`/sessions/${path}/cancel`) }]),
        ...(testButtons ? [{ label: "Test: complete now", run: () => send(`/sessions/${path}/test-complete`) }] : [])]];
    }
    if (item.session && item.session.status === "completed") {
      if (payment === "payout_due") {
        return ["Completed", "booked", tutor ? "The dispute period is over. See Payouts for what you are owed." : "", []];
      }
      if (payment === "paid_out") return ["Completed", "booked", tutor ? "Paid out to you." : "", []];
      const ends = payment === "held" && item.payment.disputeEndsAt;
      if (!ends) return ["Completed", "", "", []];
      return ["Completed", "", `The payment is held until the dispute period ends on ${when(ends)}.`,
        testButtons ? [{ label: "Test: skip dispute period", run: () => send(`/sessions/${path}/test-skip-dispute`) }] : []];
    }
    if (item.session && payment === "refund_review") {
      const until = when(item.payment.refundReviewEndsAt);
      if (!tutor) return ["Cancelled", "refund", `You cancelled less than 24 hours before the start. You will be refunded unless your tutor disputes it by ${until}.`, []];
      return ["Cancelled", "refund", `The student cancelled less than 24 hours before the start. They will be refunded unless you dispute it by ${until}.`, [
        { label: "Accept refund", question: "Refund the student in full?", run: () => send(`/sessions/${path}/refund`, { accept: true }) },
        { label: "Dispute refund", question: "Dispute this refund? The payment stays on hold until an admin decides.", run: () => send(`/sessions/${path}/refund`, { accept: false }) }]];
    }
    if (item.session) {
      const [label, style, text] = refund || ["Cancelled", "", ""];
      const by = { admin: "Cancelled by an admin.", tutor: "Cancelled by the tutor.", student: "Cancelled by the student." }[item.session.cancelledBy] || "";
      return [label, style, `${by} ${text}`.trim(), []];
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
    if (actions.some(action => action.asksPrice)) {
      const label = node("label", "Price (€)", "session-price");
      price = node("input", "", "form-control");
      Object.assign(price, { type: "number", min: "0.5", max: "1000", step: "0.01", required: true });
      label.append(price);
      buttons.append(label);
    }
    for (const action of actions) {
      const button = node("button", action.label, action.primary ? "btn btn-dark" : "btn btn-outline-secondary");
      button.type = "button";
      button.addEventListener("click", async () => {
        if (action.question && !window.confirm(action.question)) return;
        if (action.asksPrice && !price.reportValidity()) return;
        buttons.querySelectorAll("button").forEach(other => { other.disabled = true; });
        error.textContent = "";
        try {
          await action.run(price && Math.round(Number(price.value) * 100));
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
        return payment === "confirming" || payment === "refund_pending"
          || (payment === "held" && (!item.session || item.session.status === "cancelled"
            || (item.session.status === "completed" && !item.payment.disputeEndsAt)));
      });
      const waiting = sessions.some(item => item.id === paidId && item.payment && item.payment.status === "awaiting_payment");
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
