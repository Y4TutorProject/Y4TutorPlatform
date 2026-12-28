(() => {
  const badge = document.getElementById("notification-badge");
  if (!badge) return;

  async function updateCount() {
    try {
      const response = await fetch("/api/dashboard/notification-unread-count", {
        credentials: "same-origin",
      });
      if (!response.ok) throw new Error("Unable to retrieve notification count");
      const { count } = await response.json();
      if (!Number.isInteger(count) || count < 0) throw new Error("Invalid notification count");
      badge.textContent = count;
      badge.setAttribute("aria-label", `${count} unread notifications`);
      badge.hidden = count === 0;
    } catch (error) {
      console.error("Could not update notification badge", error);
      badge.textContent = "!";
      badge.setAttribute("aria-label", "Notification count unavailable");
      badge.hidden = false;
    }
  }

  async function initialize() {
    if (document.getElementById("notification-center-open")) {
      try {
        const response = await fetch("/api/dashboard/notification-center/read", {
          method: "POST",
          credentials: "same-origin",
          headers: { "X-CSRFToken": badge.dataset.csrf },
        });
        if (!response.ok) throw new Error("Unable to mark notifications as read");
        const { marked } = await response.json();
        if (!Number.isInteger(marked) || marked < 0) throw new Error("Invalid read response");
      } catch (error) {
        console.error("Could not mark notifications as read", error);
        document.getElementById("notification-read-error").hidden = false;
      }
    }
    await updateCount();
  }

  initialize();
  setInterval(updateCount, 60000);
})();
