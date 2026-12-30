{
  const viewRequests = document.getElementById("view-requests");
  const moduleButtons = viewRequests.querySelectorAll(".request-module-btn");
  const selectedModule = document.getElementById("request-selected-module");
  const results = document.getElementById("request-results");
  let activeRequest = 0;

  function element(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function showState(title, message) {
    const state = element("div", "tutor-state");
    state.append(element("h3", "", title), element("p", "", message));
    results.replaceChildren(state);
  }

  function requestCard(request) {
    const card = element("article", "tutor-card");
    card.append(
      element("h3", "tutor-name", request.status || "Status unavailable"),
      element("p", "mt-3", request.description || "No description provided.")
    );

    const proposeButton = element("button", "btn btn-primary mt-3", "Propose");
    proposeButton.type = "button";
    const proposalStatus = element("p", "session-status");
    proposalStatus.setAttribute("role", "status");
    proposeButton.addEventListener("click", () => {
      if (typeof request.id !== "string" || !request.id.trim()) {
        proposalStatus.textContent = "Cannot propose: the request ID is missing.";
        return;
      }
      const form = document.createElement("form");
      form.method = "POST";
      form.action = viewRequests.dataset.proposeUrl.replace("__request_id__", encodeURIComponent(request.id));
      const csrf = document.createElement("input");
      csrf.type = "hidden";
      csrf.name = "csrf_token";
      csrf.value = viewRequests.dataset.csrf;
      form.append(csrf);
      document.body.append(form);
      proposeButton.disabled = true;
      form.submit();
    });
    const details = element("dl", "row mb-0");
    const budget = typeof request.budget === "number" && Number.isFinite(request.budget)
      ? `€${request.budget.toFixed(2)}` : "Not specified";
    const time = typeof request.preferredTime === "string" && request.preferredTime
      ? request.preferredTime.replace("T", " ") : "Not specified";
    [
      ["Preferred time", time],
      ["Location", request.location || "Not specified"],
      ["Budget", budget],
    ].forEach(([label, value]) => {
      details.append(element("dt", "col-sm-5", label), element("dd", "col-sm-7", value));
    });
    card.append(details, proposeButton, proposalStatus);
    return card;
  }

  moduleButtons.forEach(button => {
    button.addEventListener("click", async () => {
      const requestId = ++activeRequest;
      moduleButtons.forEach(item => item.setAttribute("aria-pressed", String(item === button)));
      selectedModule.textContent = button.querySelector(".module-name").textContent.trim();
      results.setAttribute("aria-busy", "true");
      showState("Loading requests", "Loading requests for this module.");

      try {
        const response = await fetch(button.dataset.url);
        if (!response.ok || response.redirected) {
          throw new Error(`Request failed with status ${response.status}`);
        }
        const requests = await response.json();
        if (!Array.isArray(requests)) throw new Error("Invalid requests response");
        if (requestId !== activeRequest) return;

        if (requests.length === 0) {
          showState("No requests found", "There are no requests for this module yet.");
        } else {
          const grid = element("div", "tutor-grid");
          requests.forEach(request => grid.append(requestCard(request)));
          results.replaceChildren(grid);
        }
      } catch (error) {
        if (requestId !== activeRequest) return;
        showState("Couldn't load requests", "Please try selecting this module again.");
        console.error("Error fetching requests:", error);
      } finally {
        if (requestId === activeRequest) results.setAttribute("aria-busy", "false");
      }
    });
  });
}
