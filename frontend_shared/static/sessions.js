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
  const rescheduledId = returned.get("rescheduled");
  // A session can be tipped for unless its payment was refunded or is disputed.
  const TIPPABLE = ["held", "payout_due", "paid_out"];
  // Completed sessions this person can still review, by session ID (YGPT-124, YGPT-126).
  let toReview = new Map();
  // Reviews sent from this page, so each card says so straight away.
  const reviewed = new Set();
  const RATINGS = ["Poor", "Fair", "Good", "Very good", "Excellent"];
  const MAX_COMMENT = 1000;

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

  // What cancelling costs, from payments: {fixedFee, early, late}. The fixed fee covers payment and hosting
  // costs. Less than 24 hours before, the platform's share is kept as well. The tutor gets none of it.
  // Shown before paying as a short summary, without the parts of each fee.
  function feeTerms(fee) {
    if (!fee) return "After that, a cancellation fee applies, or a late cancellation fee less than 24 hours before the start.";
    return `After that:\nCancellation fee: ${euro(fee.early)}\nLate cancellation fee: ${euro(fee.late)} (less than 24 hours before the start)`;
  }

  // Shown before a student pays, as paying books the session. EU consumer law gives 14 days to cancel.
  // The terms and conditions (YGPT-169) need to say the same.
  const RIGHT_TO_CANCEL = "You can cancel for free within 14 days of booking.";

  // Whether the student can still cancel for a full refund, within 14 days of paying.
  const coolingOff = (item, at = new Date()) => Boolean(item.payment && item.payment.coolingOffEndsAt && new Date(item.payment.coolingOffEndsAt) > at);

  // When the student's cancellation counts from: when they asked to reschedule instead, if they did.
  function askedAt(item) {
    const move = item.session && item.session.reschedule;
    return move && move.insteadOfCancelling && move.cancelAskedAt ? new Date(move.cancelAskedAt) : new Date();
  }

  function cancelQuestion(item) {
    const at = askedAt(item);
    if (coolingOff(item, at)) {
      return `Cancel this session? You booked less than 14 days ago, so you will get a full refund. From ${when(item.payment.coolingOffEndsAt)} a cancellation fee applies.`;
    }
    const late = new Date(item.startTime) - at < DAY;
    const fee = item.cancellationFee;
    if (!fee) return "Cancel this session? A cancellation fee for payment and hosting costs is kept, and the platform's share as well if it is less than 24 hours before the start.";
    if (!late) return `Cancel this session? You will be refunded ${euro(item.price - fee.early)}. A ${euro(fee.early)} cancellation fee for payment and hosting costs is kept.`;
    return `Cancel this session? It starts in less than 24 hours, so a ${euro(fee.late)} cancellation fee is kept, including the platform's share, and you get ${euro(item.price - fee.late)} back. `
      + `If your tutor accepts your reason, only the ${euro(fee.early)} fixed fee is kept. They can instead ask an admin for part of the payment, but you always get at least half back.`;
  }

  // A new time one person asked for: [text, buttons]. Without one, the button to ask.
  // A new time one person asked for: [text, buttons]. Without one, the button to ask.
  // A tutor accepting can set a new price. The student then accepts it, paying any extra, or keeps the old time.
  function moveActions(item, path, tutor) {
    const move = item.session.reschedule;
    const other = tutor ? "student" : "tutor";
    const length = new Date(item.endTime) - new Date(item.startTime);
    const ask = (label, extra = {}, sendLabel = "Send new time") => ({
      label, asksTime: true, sendLabel,
      run: start => send(`/sessions/${path}/reschedule`, {
        startTime: start.toISOString(), endTime: new Date(start.getTime() + length).toISOString(), ...extra }),
    });
    const reply = (accept, extra = {}) => () => send(`/sessions/${path}/reschedule/answer`, { accept, ...extra });
    if (!move) return ["", [ask("Reschedule")]];
    const time = `${when(move.startTime)} to ${when(move.endTime)}`;
    const waitingOn = move.proposedBy === "tutor" || move.tutorAccepted ? "student" : "tutor";
    if (waitingOn !== (tutor ? "tutor" : "student")) {
      if (tutor && move.tutorAccepted) {
        return [`You accepted the move to ${time} at ${euro(move.price)}, instead of ${euro(item.price)}. Waiting for the student to accept the new price.`,
          [{ label: "Take back", run: reply(false) }]];
      }
      const instead = move.insteadOfCancelling && !tutor
        ? " You asked instead of cancelling. If it is not agreed before the start, the session is cancelled and refunded as if you cancelled when you asked." : "";
      return [`You asked to move this to ${time}. Waiting for the ${other} to answer.${instead}`, [{ label: "Take back request", run: reply(false) }]];
    }
    if (tutor) {
      const instead = move.insteadOfCancelling ? " instead of cancelling. If you decline, the session is cancelled" : "";
      return [`The student asked to move this to ${time}${instead}.`, [
        { label: "Accept new time", primary: true, run: reply(true) },
        { label: "Accept at a new price", asksPrice: { label: "New price (€)", hidden: true }, sendLabel: "Send new price",
          run: price => send(`/sessions/${path}/reschedule/answer`, { accept: true, price }) },
        ask("Propose another time"),
        { label: "Decline new time", ...(move.insteadOfCancelling ? { question: "Decline? The session is cancelled, and the student is refunded under the cancellation rules from when they asked." } : {}),
          run: reply(false) }]];
    }
    const price = move.price;
    if (price != null && price > item.price) {
      return [`Your tutor ${move.tutorAccepted ? "accepted the move" : "asked to move this"} to ${time} at ${euro(price)}, instead of ${euro(item.price)}. You pay ${euro(price)} and your first payment of ${euro(item.price)} is refunded. Or keep the original time.`, [
        { label: `Accept and pay ${euro(price)}`, primary: true, leaves: true,
          run: async () => window.location.assign((await send(`/sessions/${path}/reschedule/pay`)).url) },
        { label: "Keep the original time", run: reply(false) }]];
    }
    const cheaper = price != null ? ` at ${euro(price)}, instead of ${euro(item.price)}. The ${euro(item.price - price)} difference is refunded` : "";
    return [`Your tutor ${move.tutorAccepted ? "accepted the move" : "asked to move this"} to ${time}${cheaper}.`, [
      { label: "Accept new time", primary: true, run: reply(true) },
      ...(move.tutorAccepted ? [] : [ask("Propose another time")]),
      { label: move.tutorAccepted ? "Keep the original time" : "Decline new time", run: reply(false) }]];
  }

  // What an admin decided about a disputed payment, or "".
  function decisionText(payment, tutor) {
    const reason = payment && payment.refundReason;
    if (reason === "cancelled_after_review") {
      return tutor ? "The student cancelled after their account review, so they get a full refund."
        : "You cancelled after your account review, so you get a full refund.";
    }
    if (reason === "cooling_off") {
      return tutor ? "The student cancelled within 14 days of booking, so they get a full refund and this session is not paid."
        : "You cancelled within 14 days of booking, so you get a full refund.";
    }
    if (reason === "student_cancelled" && !payment.disputeDecision) {
      const fee = payment.cancellationFee;
      if (fee.waivedByTutor) return tutor ? "You let the student's late cancellation go." : `You cancelled, and your tutor accepted your reason, so only the ${euro(fee.total)} fixed fee is kept. The rest is refunded.`;
      if (tutor) return "The student cancelled, so this session is not paid.";
      return `You cancelled, so a ${euro(fee.total)} cancellation fee is kept${fee.late ? ", including the platform's share" : ""}. The rest is refunded.`;
    }
    if (reason === "complaint_accepted") return tutor ? "You accepted the student's complaint." : "Your tutor accepted your complaint.";
    if (reason === "complaint_unanswered") return tutor ? "You did not answer the student's complaint in time." : "Your tutor did not answer your complaint in time.";
    const decision = payment && payment.disputeDecision;
    if (!decision) return "";
    if (decision.outcome === "refund") {
      return payment.disputeKind === "refund_dispute" ? "An admin decided the student is refunded less the cancellation fee, and the tutor is not paid."
        : "An admin decided the student is refunded in full.";
    }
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

  // Adds the button to review the other person, while the session's review window is open.
  function withReview(item, [label, style, text, actions]) {
    if (reviewed.has(item.id)) return [label, style, `${text} Thanks, your review was sent.`.trim(), actions];
    const open = toReview.get(item.id);
    if (!open) return [label, style, text, actions];
    const other = item.role === "tutor" ? "student" : "tutor";
    return [label, style, `${text} You can review your ${other} until ${when(open.closesAt)}.`.trim(), [{
      label: `Review your ${other}`, primary: true, asksReview: true, sendLabel: "Send review",
      run: async review => {
        await send("/reviews", { sessionId: item.id, ...review });
        reviewed.add(item.id);
      },
    }, ...actions]];
  }

  // The sessions waiting for a review. Without them the sessions still show.
  async function loadReviewWindows() {
    try {
      const { windows } = await requestJSON("/api/dashboard/reviews/pending");
      return new Map((Array.isArray(windows) ? windows : []).map(window => [window.sessionId, window]));
    } catch (error) {
      return new Map();
    }
  }

  // What to show for a request or session: [label, badge style, explanation, buttons].
  function describe(item) {
    const tutor = item.role === "tutor";
    const payment = item.payment ? item.payment.status : "awaiting_payment";
    const started = new Date(item.startTime) <= new Date();
    const path = encodeURIComponent(item.id);
    const refund = {
      refund_pending: ["Refunding", "refund", "The refund is being made.", []],
      fee_refund_pending: ["Refunding", "refund", tutor ? "The student cancelled, so this session is not paid." : "The refund, less the cancellation fee, is being made.", []],
      refunded: ["Refunded", "refund", tutor ? "The student was refunded." : "Your payment was refunded. It can take a few days to reach your account.", []],
      disputed: ["Refund disputed", "disputed", tutor
        ? "You asked an admin for part of the payment. It is on hold until they decide. You can follow it and reply on the Help page."
        : "Your tutor asked an admin for part of the payment. It is on hold until they decide, and you will get at least half back. You can follow it and reply on the Help page.", []],
    }[payment];

    // The student's bank is taking the payment back, at any stage.
    if (payment === "chargeback") {
      return ["On hold", "disputed", tutor ? "The student's bank is disputing this payment, so it is on hold until the bank decides."
        : "Your bank is disputing this payment. It is on hold until your bank decides.", []];
    }
    if (payment === "charged_back") {
      return ["Charged back", "refund", tutor ? "The student's bank took this payment back." : "Your bank took this payment back.", []];
    }
    if (item.session && item.session.status === "booked" && item.session.hold) {
      const hold = item.session.hold;
      const cancelAsTutor = { label: "Cancel session", question: "Cancel this session? The student gets a full refund.",
        run: () => send(`/sessions/${path}/cancel`) };
      if (hold.status === "held") {
        if (!tutor) return ["On hold", "disputed", "Your account is under review, so this session is on hold.", []];
        return hold.pendingChangeAt
          ? ["Do not attend", "disputed", "The student's account is under review, so this session is pending rescheduling or cancellation. You will see here what they choose.", [cancelAsTutor]]
          : ["On hold", "disputed", "The student's account is under review, so this session is on hold. If it still is 72 hours before, you will be told not to attend.", [cancelAsTutor]];
      }
      const [moveText, moveButtons] = moveActions(item, path, tutor);
      if (tutor) {
        return ["Waiting", "waiting", `${hold.pendingChangeAt ? "Do not attend yet. " : ""}The student's account review is over. They are choosing whether to go ahead at the planned time, reschedule or cancel. ${moveText}`.trim(),
          item.session.reschedule ? moveButtons : [cancelAsTutor]];
      }
      const choices = [
        ...(started ? [] : [{ label: "Continue as planned", primary: true, run: () => send(`/sessions/${path}/continue`) }]),
        ...moveButtons,
        { label: "Cancel session", question: "Cancel this session? You will get a full refund.", run: () => send(`/sessions/${path}/cancel`) }];
      return ["Choose", "waiting", `Your account review is over. Do you want to go ahead with this session${started ? "" : " at the planned time"}, reschedule it or cancel it? Cancelling gets you a full refund. ${moveText}`.trim(), choices];
    }
    if (item.session && item.session.status === "booked") {
      const [moveText, moveButtons] = started ? ["", []] : moveActions(item, path, tutor);
      const free = !tutor && !started && coolingOff(item) ? ` You can cancel for a full refund until ${when(item.payment.coolingOffEndsAt)}.` : "";
      const cancel = { label: tutor ? "Cancel session" : "Cancel anyway", question: tutor ? "Cancel this session? The student gets a full refund." : cancelQuestion(item),
        run: () => send(`/sessions/${path}/cancel`) };
      const length = new Date(item.endTime) - new Date(item.startTime);
      // A student is offered a free reschedule before they cancel.
      const offerMove = !tutor && !item.session.reschedule ? { label: "Cancel session", choices: {
        text: "Would you rather reschedule? Moving the session is free, and your tutor needs to accept the new time. If they decline, the session is cancelled as if you cancelled now.",
        actions: [
          { label: "Reschedule instead", asksTime: true, sendLabel: "Ask your tutor", primary: true,
            run: start => send(`/sessions/${path}/reschedule`, { startTime: start.toISOString(),
              endTime: new Date(start.getTime() + length).toISOString(), insteadOfCancelling: true }) },
          cancel, { label: "Back", back: true }] } } : { ...cancel, label: "Cancel session" };
      return ["Booked", "booked", `Paid in full.${free} ${moveText}`.trim(), [
        ...moveButtons,
        ...(started ? [] : [offerMove]),
        ...(testButtons ? [{ label: "Test: complete now", run: () => send(`/sessions/${path}/test-complete`) }] : [])]];
    }
    if (item.session && item.session.status === "completed") return withReview(item, withTip(item, path, (() => {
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
    })()));
    if (item.session && payment === "refund_review") {
      const fee = item.payment.cancellationFee;
      const until = when(item.payment.refundReviewEndsAt);
      const amount = item.payment.amount;
      if (!tutor) return ["Cancelled", "refund", `You cancelled less than 24 hours before the start. Your tutor has until ${until} to accept your reason, so only the ${euro(fee.fixedFee)} fixed fee is kept, or ask an admin for part of the payment. Otherwise you get ${euro(amount - fee.total)} back.`, []];
      return ["Cancelled", "refund", `The student cancelled less than 24 hours before the start. If they had a good reason, let it go, and they only pay the ${euro(fee.fixedFee)} fixed fee. Or ask an admin for part of the payment, up to half (${euro(Math.floor(amount / 2))}). If you do neither by ${until}, the usual cancellation fee is kept and you are not paid.`, [
        { label: "Let it go", question: `Let the late cancellation go? The student gets ${euro(amount - fee.fixedFee)} back and you are not paid.`,
          run: () => send(`/sessions/${path}/refund`, { accept: true }) },
        { label: "Ask for part of the payment", asksText: "Why should you be paid part of it? Your college's admins will read this, and the payment is held until they decide.",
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
      question: `Book this session for ${euro(item.price)}?\n\n${RIGHT_TO_CANCEL} ${feeTerms(item.cancellationFee)}`,
      run: async () => window.location.assign((await send(`/proposals/${path}/pay`)).url),
    }, close("Decline")]];
  }

  // What other tutors rated the student, shown to a tutor on a request before it is booked (YGPT-129).
  function studentRating(item) {
    const rating = item.otherRating;
    if (item.role !== "tutor" || item.session || !rating) return "";
    if (!rating.count) return "This student has no reviews from tutors yet.";
    return `Rated ${rating.average.toFixed(1)} out of 5 by tutors · ${rating.count} ${rating.count === 1 ? "review" : "reviews"}`;
  }

  // The review form, opened in place by the review button: 1 to 5 stars and an optional comment.
  function reviewForm(item, error) {
    const tutor = item.role === "tutor";
    const box = node("fieldset", "", "session-review");
    box.hidden = true;
    box.append(node("legend", `How was your session with ${item.displayName}?`));
    const stars = node("div", "", "review-stars");
    const inputs = RATINGS.map((word, index) => {
      const label = node("label");
      const input = node("input");
      Object.assign(input, { type: "radio", name: `rating-${item.id}`, value: String(index + 1) });
      input.addEventListener("change", () => { error.textContent = ""; });
      const glyphs = node("span", "★".repeat(index + 1), "review-star-glyphs");
      glyphs.setAttribute("aria-hidden", "true");
      label.append(input, glyphs, node("span", `${index + 1} – ${word}`));
      return label;
    });
    stars.append(...inputs);
    const commentLabel = node("label", `Comment (optional). ${tutor
      ? "Tutors will see it when this student asks them for a session."
      : "Other students will see it on your tutor's profile."}`, "session-message");
    const comment = node("textarea", "", "form-control");
    Object.assign(comment, { rows: 3, maxLength: MAX_COMMENT });
    const count = node("small", `0 of ${MAX_COMMENT} characters`, "review-count");
    comment.addEventListener("input", () => { count.textContent = `${comment.value.length} of ${MAX_COMMENT} characters`; });
    commentLabel.append(comment);
    box.append(stars, commentLabel, count);
    const checked = () => box.querySelector("input[type=radio]:checked");
    return { box, comment, first: inputs[0].querySelector("input"), rating: () => checked() ? Number(checked().value) : null };
  }

  // `shown` replaces what describe() gives, for a step such as "Would you rather reschedule?".
  function card(item, shown) {
    const [label, style, text, actions] = shown || describe(item);
    const row = node("li", "", "session-item");
    const top = node("div", "", "session-item-top");
    top.append(node("h3", item.moduleName), node("span", label, `session-badge session-badge-${style || "closed"}`));
    row.append(top, node("p", `${item.role === "tutor" ? "Student" : "Tutor"}: ${item.displayName} · ${when(item.startTime)} to ${when(item.endTime)}${item.price ? ` · ${euro(item.price)}` : ""}`, "session-facts"));
    const rating = studentRating(item);
    if (rating) row.append(node("p", rating, "session-rating"));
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
    let time = null;
    if (actions.some(action => action.asksTime)) {
      const label = node("label", "New start time (the session keeps its length)", "session-price");
      label.hidden = true;
      time = node("input", "", "form-control");
      Object.assign(time, { type: "datetime-local", required: true });
      label.append(time);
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
    let review = null;
    if (actions.some(action => action.asksReview)) review = reviewForm(item, error);
    if (review) row.append(review.box);
    for (const action of actions) {
      const button = node("button", action.label, action.primary ? "btn btn-dark" : "btn btn-outline-secondary");
      button.type = "button";
      button.addEventListener("click", async () => {
        if (action.choices) {
          row.replaceWith(card(item, [label, style, action.choices.text, action.choices.actions]));
          return;
        }
        if (action.back) {
          row.replaceWith(card(item));
          return;
        }
        const field = action.asksText ? message : action.asksPrice ? price : action.asksTime ? time : null;
        const box = action.asksReview ? review.box : field && field.parentElement;
        if (box && box.hidden) {
          // The first click opens the box. The second sends what was written.
          box.hidden = false;
          button.textContent = action.sendLabel;
          (action.asksReview ? review.first : field).focus();
          return;
        }
        if (action.question && !window.confirm(action.question)) return;
        if (action.asksPrice && !price.reportValidity()) return;
        if (action.asksTime && (!time.value || new Date(time.value) <= new Date())) {
          error.textContent = "Choose a time in the future.";
          return;
        }
        if (action.asksText && !message.value.trim()) {
          error.textContent = "Write what happened first.";
          return;
        }
        if (action.asksReview && !review.rating()) {
          error.textContent = "Choose a rating from 1 to 5 stars.";
          review.first.focus();
          return;
        }
        buttons.querySelectorAll("button").forEach(other => { other.disabled = true; });
        error.textContent = "";
        try {
          await action.run(action.asksText ? message.value.trim() : action.asksTime ? new Date(time.value)
            : action.asksReview ? { rating: review.rating(), comment: review.comment.value.trim() || null }
              : price && Math.round(Number(price.value) * 100));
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
      const [data, windows] = await Promise.all([requestJSON("/api/dashboard/sessions/mine"), loadReviewWindows()]);
      toReview = windows;
      const sessions = data.sessions.filter(item => item.role === list.dataset.role);
      list.replaceChildren(...sessions.map(item => card(item)));
      const busy = sessions.some(item => {
        const payment = item.payment && item.payment.status;
        return payment === "confirming" || payment === "refund_pending" || payment === "partial_refund_pending"
          || payment === "fee_refund_pending" || (item.payment && item.payment.reprice && item.payment.reprice.status === "reprice_paid")
          || (payment === "complaint_review" && new Date(item.payment.complaintReviewEndsAt) <= new Date())
          || (payment === "held" && (!item.session || item.session.status === "cancelled"
            || (item.session.status === "completed" && !item.payment.disputeEndsAt)));
      });
      const waiting = sessions.some(item => (item.id === paidId && item.payment && item.payment.status === "awaiting_payment")
        || (item.id === tippedId && item.payment && item.payment.tip && item.payment.tip.status === "awaiting_payment")
        || (item.id === rescheduledId && item.payment && item.payment.reprice && item.payment.reprice.status === "awaiting_payment"));
      const doNotAttend = sessions.filter(item => item.role === "tutor" && item.session && item.session.status === "booked"
        && item.session.hold && item.session.hold.pendingChangeAt).length;
      pageStatus.textContent = waiting ? "Checking your payment…" : doNotAttend
        ? `Do not attend ${doNotAttend === 1 ? "1 session" : `${doNotAttend} sessions`} below: it is pending rescheduling or cancellation.`
        : sessions.length ? reviewPrompt(sessions) : "No sessions yet.";
      if ((busy || waiting) && refreshes++ < MAX_REFRESHES) timer = setTimeout(load, 2000);
      else if (waiting) pageStatus.textContent = "Your payment has not been confirmed yet. Reload this page in a minute before paying again.";
    } catch (error) {
      pageStatus.textContent = errorMessage(error);
      if (error.status === 401) window.location.replace("/login");
    }
  }

  // Asks for a review once a session is completed, at the top of the list.
  function reviewPrompt(sessions) {
    const waiting = sessions.filter(item => item.session && item.session.status === "completed"
      && toReview.has(item.id) && !reviewed.has(item.id)).length;
    if (!waiting) return "";
    const other = list.dataset.role === "tutor" ? "student" : "tutor";
    return waiting === 1 ? `How did your session go? You can review your ${other} below.`
      : `How did your sessions go? You can review ${waiting} sessions below.`;
  }

  document.addEventListener("session-requested", load);
  load();
});
