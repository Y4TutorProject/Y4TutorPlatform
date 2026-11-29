"use strict";

// Create a platform admin from the platform dashboard through the users API
document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("create-platform-admin-form");
  if (!form) return;
  const status = document.getElementById("platform-admin-status");
  const list = document.getElementById("platform-admin-list");

  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    status.textContent = "Creating account…";
    try {
      const { csrf_token } = await requestJSON("/api/users/auth/csrf");
      const { admin } = await requestJSON("/api/users/platform/admins", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrf_token },
        body: JSON.stringify({
          email: form.elements.email.value.trim(),
          username: form.elements.username.value.trim(),
          password: form.elements.password.value,
        }),
      });
      if (list) {
        const item = document.createElement("li");
        item.className = "list-group-item";
        item.textContent = `${admin.username} (${admin.email})`;
        list.append(item);
      }
      form.reset();
      status.textContent = `Created platform admin ${admin.username}.`;
    } catch (error) {
      status.textContent = errorMessage(error);
      if (error.status === 401) window.location.replace("/login");
    } finally {
      button.disabled = false;
    }
  });
});
