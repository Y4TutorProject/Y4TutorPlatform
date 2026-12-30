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
            card.className = "proposal-card";
            const title = document.createElement("h3");
            title.textContent = `Request ${proposal.requestId || "unavailable"}`;
            const status = document.createElement("p");
            status.textContent = `Status: ${proposal.status || "Unavailable"}`;
            card.append(title, status);
            results.append(card);
        });
    } catch (error) {
        console.error("Could not load proposals:", error);
        results.textContent = "Could not load proposals. Please refresh the page to try again.";
    } finally {
        results.setAttribute("aria-busy", "false");
    }
});
