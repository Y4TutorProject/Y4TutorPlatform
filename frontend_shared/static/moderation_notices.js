"use strict";

// Shows the signed-in user's unread warnings and current mute at the top of every page.
document.addEventListener("DOMContentLoaded", async () => {
  const area = document.getElementById("moderation-notices");
  if (!area) return;
  const base = "/api/moderation/sanctions/me";

  function notice(kind, title, message) {
    const box = document.createElement("div");
    box.className = `alert alert-${kind} mt-3 mb-0`;
    const heading = document.createElement("strong");
    heading.textContent = title;
    const text = document.createElement("p");
    text.className = "mb-0 text-break";
    text.textContent = message;
    box.append(heading, text);
    return box;
  }

  function cancelledNotice(session) {
    const start = new Date(session.startTime);
    const time = Number.isNaN(start.getTime()) ? "" : ` on ${start.toLocaleString()}`;
    const other = session.withUsername ? ` with ${session.withUsername}` : "";
    return notice("info", "Your session was cancelled", `Your session${other}${time} will not go ahead.`);
  }

  function warningNotice(warning) {
    const box = warning.type === "session_cancelled" ? cancelledNotice(warning.session)
      : notice("warning", warning.type === "remove_tutor" ? "An admin removed your tutor status" : "You have a warning from an admin", warning.message);
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn btn-sm btn-dark mt-2";
    button.textContent = "I understand";
    const status = document.createElement("p");
    status.className = "mb-0";
    status.setAttribute("role", "status");
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        const { csrf_token } = await requestJSON("/api/users/auth/csrf");
        await requestJSON(`${base}/${encodeURIComponent(warning.id)}/acknowledge`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRFToken": csrf_token },
          body: "{}",
        });
        box.remove();
        area.hidden = !area.children.length;
      } catch (error) {
        status.textContent = errorMessage(error);
        button.disabled = false;
      }
    });
    box.append(button, status);
    return box;
  }

  try {
    const { warnings, mute } = await requestJSON(base);
    const notices = warnings.map(warningNotice);
    if (mute) {
      notices.unshift(notice("danger", `You can't send messages until ${new Date(mute.expiresAt).toLocaleString()}`, mute.message));
    }
    area.replaceChildren(...notices);
    area.hidden = !notices.length;
  } catch (error) {
    // The page still works without notices, and messaging checks mutes itself.
    console.warn("Could not load moderation notices:", error.message);
  }
});
