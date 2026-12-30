document.addEventListener("DOMContentLoaded", async () => {
    const section = document.querySelector("section[data-proposal-fetch-url]");
    const results = document.getElementById("proposal-results");

    try {
        const response = await fetch(section.dataset.proposalFetchUrl);
        if (!response.ok || response.redirected) {
            throw new Error(`Failed to fetch proposals (${response.status})`);
        }
        const proposals = await response.json();
        if (!Array.isArray(proposals)) {
            throw new Error("Invalid proposals response");
        }
        results.replaceChildren();
        if (proposals.length === 0) {
            results.textContent = "You haven't sent any proposals yet.";
            return;
        }
        proposals.forEach(proposal => {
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

            const withdrawButton = document.createElement("button");
            withdrawButton.type = "button";
            withdrawButton.className = "btn btn-outline-danger mt-3";
            withdrawButton.textContent = proposal.status === "Withdrawn" ? "Withdrawn" : "Withdraw proposal";
            withdrawButton.disabled = proposal.status === "Withdrawn";
            const withdrawStatus = document.createElement("p");
            withdrawStatus.className = "session-status";
            withdrawStatus.setAttribute("role", "status");
            withdrawButton.addEventListener("click", () => {
                if (typeof proposal.id !== "string" || !proposal.id.trim()) {
                    withdrawStatus.textContent = "Cannot withdraw: the proposal ID is missing.";
                    return;
                }
                const form = document.createElement("form");
                form.method = "POST";
                form.action = section.dataset.proposalWithdrawUrl.replace(
                    "__proposal_id__", encodeURIComponent(proposal.id)
                );
                const csrf = document.createElement("input");
                csrf.type = "hidden";
                csrf.name = "csrf_token";
                csrf.value = section.dataset.csrf;
                form.append(csrf);
                document.body.append(form);
                withdrawButton.disabled = true;
                form.submit();
            });
            card.append(withdrawButton, withdrawStatus);
            results.append(card);
        });
    } catch (error) {
        console.error("Could not load proposals:", error);
        results.textContent = "Could not load proposals. Please refresh the page to try again.";
    } finally {
        results.setAttribute("aria-busy", "false");
    }
});
