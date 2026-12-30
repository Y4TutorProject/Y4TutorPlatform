"use strict";

// The dialog for requesting a session, opened from a tutor card or a chat.
let requestingTutor = null;

/** Open the dialog for a tutor ({id, name}) and the modules ([{id, name}]) to choose from. */
function openSessionRequest(tutor, modules, type = "direct") {
  requestingTutor = tutor;
  const form = document.getElementById("request-form");
  form.reset();
  form.elements.namedItem("type").value = type;
  document.getElementById("request-title").textContent = `Request a session with ${tutor.name}`;
  document.getElementById("request-status").textContent = "";
  document.getElementById("request-module").replaceChildren(...modules.map(module => {
    const option = document.createElement("option");
    option.value = module.id;
    option.textContent = module.name;
    return option;
  }));
  document.getElementById("request-dialog").showModal();
}

document.getElementById("request-cancel").addEventListener("click", () => document.getElementById("request-dialog").close());
document.getElementById("request-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.target;
  const button = form.querySelector("button[type=submit]");
  const field = name => form.elements.namedItem(name).value;
  const start = new Date(field("start"));
  const status = document.getElementById("request-status");
  button.disabled = true;
  status.textContent = "";
  try {
    await requestJSON("/api/dashboard/requests/request_session", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": form.dataset.csrf },
      body: JSON.stringify({
        type: field("type"),
        tutorId: requestingTutor.id,
        moduleId: field("moduleId"),
        startTime: start.toISOString(),
        endTime: new Date(start.getTime() + Number(field("minutes")) * 60000).toISOString(),
      }),
    });
    document.getElementById("request-dialog").close();
    document.dispatchEvent(new CustomEvent("session-requested"));
    const list = document.getElementById("sessions");
    if (list) list.scrollIntoView({ behavior: "smooth" });
  } catch (error) {
    status.textContent = errorMessage(error);
  } finally {
    button.disabled = false;
  }
});

// In Messages: show the session with this person, or a button to request one.
const chatSession = document.getElementById("chat-session");
if (chatSession) {
  const status = document.getElementById("chat-session-status");
  const button = document.getElementById("chat-request-session");
  let person = null;

  /** A request, an offer or a booked session that has not started yet. */
  function isCurrent(item) {
    if (new Date(item.startTime) <= new Date()) return false;
    return item.session ? item.session.status === "booked" : ["requested", "open"].includes(item.status);
  }

  async function showChatSession() {
    const shown = person;
    chatSession.hidden = true;
    try {
      const { sessions } = await requestJSON("/api/dashboard/sessions/mine");
      if (person !== shown) return; // another chat was opened meanwhile
      const current = sessions.filter(item => item.role === "student" && item.otherUserId === shown.id && isCurrent(item));
      const session = current.find(item => item.session) || current[0];
      button.hidden = Boolean(session);
      status.replaceChildren();
      if (session) {
        const label = session.session ? "Session booked" : session.status === "open" ? "Ready to pay" : "Session requested";
        const link = document.createElement("a");
        link.href = "/dashboard#sessions";
        link.textContent = "View";
        status.append(`${label}: ${new Date(session.startTime).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })} `, link);
      }
      chatSession.hidden = false;
    } catch (error) {
      console.error("Session lookup failed:", error); // the chat still works without it
    }
  }

  document.addEventListener("chat-opened", event => {
    const chat = document.getElementById(`chat-${event.detail.chatId}`);
    if (!chat) return;
    person = { id: chat.dataset.otherUserId, name: chat.dataset.displayName };
    showChatSession();
  });
  document.addEventListener("session-requested", showChatSession);
  button.addEventListener("click", async () => {
    const asked = person;
    button.disabled = true;
    status.textContent = "";
    try {
      const { modules } = await requestJSON(`/api/dashboard/sessions/tutors/${encodeURIComponent(asked.id)}/modules`);
      if (person !== asked) return;
      if (modules.length) openSessionRequest(asked, modules);
      else status.textContent = `${asked.name} does not tutor any of your modules. `;
    } catch (error) {
      if (person === asked) status.textContent = `${errorMessage(error)} `;
    } finally {
      button.disabled = false;
    }
  });
}
