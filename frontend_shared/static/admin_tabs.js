"use strict";

// The badges at the top add up what was imported from the college system ("lms") and
// what was added by hand or CSV ("manual"). They show a dash until both are known.
const adminCounts = {};
function showAdminCounts(source, counts) {
  adminCounts[source] = counts;
  const { lms, manual } = adminCounts;
  for (const name of ["courses", "modules", "assignments"]) {
    document.getElementById(`count-${name}`).textContent =
      lms && manual ? (lms[name] + manual[name]).toLocaleString("en-IE") : "–";
  }
}

// Shows one section of the college admin dashboard at a time. The address ends in
// the section's name, so a refresh, a link or the Back button opens the right one.
function setupAdminTabs() {
  const tabs = [...document.querySelectorAll('.admin-tabs [role="tab"]')];
  if (!tabs.length) return;
  const nameOf = tab => tab.id.replace("tab-", "");

  function show(selected) {
    for (const tab of tabs) {
      const isSelected = tab === selected;
      tab.setAttribute("aria-selected", String(isSelected));
      tab.tabIndex = isSelected ? 0 : -1;
      document.getElementById(tab.getAttribute("aria-controls")).hidden = !isSelected;
    }
  }

  function showFromAddress() {
    show(tabs.find(tab => `#${nameOf(tab)}` === window.location.hash) || tabs[0]);
  }

  function open(tab) {
    if (tab.getAttribute("aria-selected") === "true") return;
    window.history.pushState(null, "", `#${nameOf(tab)}`);
    show(tab);
  }

  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => open(tab));
    tab.addEventListener("keydown", event => {
      const next = { ArrowRight: index + 1, ArrowLeft: index - 1 + tabs.length, Home: 0, End: tabs.length - 1 }[event.key];
      if (next === undefined) return;
      event.preventDefault();
      const target = tabs[next % tabs.length];
      open(target);
      target.focus();
    });
  });
  window.addEventListener("popstate", showFromAddress);
  window.addEventListener("hashchange", showFromAddress);
  showFromAddress();
}

setupAdminTabs();
