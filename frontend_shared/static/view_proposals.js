document.addEventListener("DOMContentLoaded", async () => {
    const section = document.querySelector("section[data-proposal-fetch-url]");
    const results = document.getElementById("proposal-results");
    const filters = section.querySelectorAll("[data-proposal-status]");
    let proposals = null;
    let selectedStatus = "Pending";

    function renderProposals() {
        results.replaceChildren();
        const matching = proposals.filter(proposal => proposal.status === selectedStatus);
        if (matching.length === 0) {
            results.textContent = `No ${selectedStatus.replace("_", " ").toLowerCase()} proposals.`;
            return;
        }
        matching.forEach(proposal => {
            const card = document.createElement("article");
            card.className = "tutor-card";
            const title = document.createElement("h3");
            title.className = "tutor-name";
            title.textContent = `Proposal: ${proposal.status || "Status unavailable"}`;
            const status = document.createElement("p");
            status.className = "mt-3";
            status.textContent = `Request: ${proposal.requestId || "Unavailable"}`;
            card.append(title, status);

            const request = proposal.requestDetails;
            if (request && typeof request === "object" && !Array.isArray(request)) {
                const description = document.createElement("p");
                description.textContent = request.description || "No description provided.";
                card.append(description);

                const details = document.createElement("dl");
                details.className = "row mb-0";
                const time = typeof request.preferredTime === "string" && request.preferredTime
                    ? request.preferredTime.replace("T", " ") : "Not specified";
                const budget = typeof request.budget === "number" && Number.isFinite(request.budget)
                    ? `€${request.budget.toFixed(2)}` : "Not specified";
                [
                    ["Preferred time", time],
                    ["Location", request.location || "Not specified"],
                    ["Budget", budget],
                ].forEach(([label, value]) => {
                    const term = document.createElement("dt");
                    term.className = "col-sm-5";
                    term.textContent = label;
                    const definition = document.createElement("dd");
                    definition.className = "col-sm-7";
                    definition.textContent = value;
                    details.append(term, definition);
                });
                card.append(details);
            } else {
                const unavailable = document.createElement("p");
                unavailable.textContent = "Request details are unavailable.";
                card.append(unavailable);
            }

            const withdraw = document.createElement("button");
            withdraw.type = "button";
            withdraw.className = "btn btn-outline-danger mt-3";
            withdraw.textContent = "Withdraw proposal";
            withdraw.disabled = proposal.status === "Withdrawn";
            const accept = document.createElement("button");
            accept.type = "button";
            accept.className = "btn btn-primary mt-3 ms-2";
            accept.textContent = "Accept session";
            accept.disabled = proposal.status === "Withdrawn";
            const actionStatus = document.createElement("p");
            actionStatus.className = "session-status";
            actionStatus.setAttribute("role", "status");

            function submitAction(action) {
                if (typeof proposal.id !== "string" || !proposal.id.trim()) {
                    actionStatus.textContent = "Cannot continue: the proposal ID is missing.";
                    return;
                }
                if (action === "accept" &&
                    (typeof proposal.requestId !== "string" || !proposal.requestId.trim())) {
                    actionStatus.textContent = "Cannot accept: the request ID is missing.";
                    return;
                }
                const actionUrl = action === "accept" ? section.dataset.proposalAcceptUrl :
                    section.dataset.proposalWithdrawUrl;
                if (!actionUrl) {
                    actionStatus.textContent = "This action is unavailable. Please refresh the page.";
                    return;
                }
                const form = document.createElement("form");
                form.method = "POST";
                form.action = action === "accept" ? actionUrl :
                    actionUrl.replace("__proposal_id__", encodeURIComponent(proposal.id));
                const fields = { csrf_token: section.dataset.csrf };
                if (action === "accept") {
                    fields.request_id = proposal.requestId;
                    fields.proposal_id = proposal.id;
                }
                Object.entries(fields).forEach(([name, value]) => {
                    const input = document.createElement("input");
                    input.type = "hidden";
                    input.name = name;
                    input.value = value;
                    form.append(input);
                });
                document.body.append(form);
                withdraw.disabled = true;
                accept.disabled = true;
                form.submit();
            }

            withdraw.addEventListener("click", () => submitAction("withdraw"));
            accept.addEventListener("click", () => submitAction("accept"));
            card.append(withdraw);
            if (proposal.status === "Pending_Confirmation" || proposal.status === "Withdrawn") {
                card.append(accept);
            }
            card.append(actionStatus);
            results.append(card);
        });
    }

    filters.forEach(button => button.addEventListener("click", () => {
        selectedStatus = button.dataset.proposalStatus;
        filters.forEach(item => item.setAttribute("aria-pressed", String(item === button)));
        if (proposals) renderProposals();
    }));

    try {
        const response = await fetch(section.dataset.proposalFetchUrl);
        if (!response.ok || response.redirected) {
            throw new Error(`Failed to fetch proposals (${response.status})`);
        }
        const data = await response.json();
        if (!Array.isArray(data)) {
            throw new Error("Invalid proposals response");
        }
        proposals = data;
        renderProposals();
    } catch (error) {
        console.error("Could not load proposals:", error);
        results.textContent = "Could not load proposals. Please refresh the page to try again.";
    } finally {
        results.setAttribute("aria-busy", "false");
    }
});
