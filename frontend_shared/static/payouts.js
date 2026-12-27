"use strict";

// What a tutor is owed, taking it out early, and past payouts.
document.addEventListener("DOMContentLoaded", () => {
  const section = document.getElementById("payouts");
  if (!section) return;
  const content = document.getElementById("payouts-content");
  const status = document.getElementById("payouts-status");
  const testButtons = section.hasAttribute("data-test-buttons"); // only when DEV_MODE is on
  const MAX_REFRESHES = 20; // the payments worker sends payouts in the background
  let refreshes = 0;
  let timer = null;

  function node(tag, text, className = "") {
    const item = document.createElement(tag);
    if (text) item.textContent = text;
    if (className) item.className = className;
    return item;
  }

  const euro = cents => new Intl.NumberFormat("en-IE", { style: "currency", currency: "EUR" }).format(cents / 100);
  const day = timestamp => new Date(timestamp).toLocaleDateString([], { dateStyle: "medium", timeZone: "UTC" });

  function send(path, body) {
    return requestJSON("/api/dashboard/payouts" + path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": section.dataset.csrf },
      body: JSON.stringify(body || {}),
    });
  }

  function button(label, primary, run) {
    const item = node("button", label, primary ? "btn btn-dark" : "btn btn-outline-secondary");
    item.type = "button";
    item.addEventListener("click", async () => {
      item.disabled = true;
      status.textContent = "";
      try {
        await run();
      } catch (error) {
        await load();
        status.textContent = errorMessage(error);
      }
    });
    return item;
  }

  function breakdown(money) {
    const list = node("dl", "", "payout-breakdown");
    for (const [label, cents] of [
      [`${money.sessions} ${money.sessions === 1 ? "session" : "sessions"}`, money.charged - (money.tips || 0)],
      ["Tips, with no platform share", money.tips || 0],
      ["Card fees", -money.cardFees],
      ["Monthly account fee", -money.accountFee],
      ...(money.automatic ? [["Payout fee", -money.payoutFee]] : []),
      ["Platform share", -money.platformShare],
      ...(money.automatic ? [] : [["Payout fee", -money.payoutFee]]),
      ["Taken back after chargebacks", -(money.owedBack || 0)],
      ["You get", money.amount],
    ]) {
      if (cents) list.append(node("dt", label), node("dd", euro(cents)));
    }
    return list;
  }

  function show(data) {
    const money = data.available;
    const enough = money && money.amount >= data.minimum;
    const nextDay = day(data.nextAutomatic);
    const parts = [];
    if (data.account !== "ready") {
      parts.push(node("p", data.account === "none"
        ? "Set up payouts with Stripe to get paid. You will need your bank details."
        : "Stripe still needs some details, or is checking them, before you can be paid."));
    }
    if (money) {
      parts.push(node("p", `${euro(Math.max(money.amount, 0))} ready to take out`, "payout-amount"), breakdown(money));
      if (!enough) parts.push(node("p", `Payouts start at ${euro(data.minimum)}. This is kept until you have earned more.`));
    } else if (!data.updating) parts.push(node("p", "Nothing to take out yet."));
    if (data.owed) {
      parts.push(node("p", `A student's bank took back a payment you were already paid for, so you owe ${euro(data.owed)}. `
        + "It comes off your next payouts.", "payout-owed"));
    }
    if (data.clearing) parts.push(node("p", `${euro(data.clearing)} in payments is still clearing with Stripe, which can take a few days.`));
    parts.push(node("p", `Your money is paid out automatically on the 15th of every month, next on ${nextDay}. `
      + "You can take it out sooner, but the payout fee then comes from your share. It is charged once per payout, so fewer payouts cost you less.", "session-facts"));

    const buttons = node("div", "", "session-buttons");
    if (data.account !== "ready") {
      buttons.append(button(data.account === "none" ? "Set up payouts" : "Continue payout setup", true,
        async () => window.location.assign((await send("/setup")).url)));
    } else if (enough) {
      buttons.append(button(`Take out ${euro(money.amount)} now`, true, async () => {
        if (!window.confirm(`Take out ${euro(money.amount)} now? This payout's ${euro(money.payoutFee)} fee has been taken from your share.`)) return load();
        await send("", { amount: money.amount });
        refreshes = 0;
        await load();
      }));
      if (testButtons) buttons.append(button("Test: pay out as if the 15th", false, async () => {
        await send("/test-automatic");
        refreshes = 0;
        await load();
      }));
    }
    parts.push(buttons);

    if (data.payouts.length) {
      parts.push(node("h3", "Past payouts"));
      for (const payout of data.payouts) {
        const item = node("details", "", "payout-past");
        item.append(node("summary", `${day(payout.createdAt)} · ${euro(payout.amount)} · ${payout.automatic ? "Monthly" : "Early"} · ${payout.status === "sent" ? "Sent" : "Sending"}`),
          breakdown(payout));
        parts.push(item);
      }
    }
    content.replaceChildren(...parts);
  }

  async function load() {
    clearTimeout(timer);
    try {
      const data = await requestJSON("/api/dashboard/payouts/mine");
      show(data);
      if (data.updating && refreshes++ < MAX_REFRESHES) timer = setTimeout(load, 2000);
    } catch (error) {
      status.textContent = errorMessage(error);
    }
  }

  document.addEventListener("session-changed", () => { refreshes = 0; load(); });
  load();
});
