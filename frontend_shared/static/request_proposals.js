document.addEventListener("DOMContentLoaded", () => {
    const buttons = document.querySelectorAll(".view-request-proposals");
    const panel = document.getElementById("request-proposals");
    const results = document.getElementById("request-proposals-results");
    const moduleLabel = document.getElementById("request-proposals-module");
    let activeRequest = 0;

    async function jsonResponse(url) {
        const response = await fetch(url);
        if (!response.ok || response.redirected) {
            throw new Error(`Request failed with status ${response.status}`);
        }
        return response.json();
    }

    buttons.forEach(button => button.addEventListener("click", async () => {
        const current = ++activeRequest;
        if (button.getAttribute("aria-expanded") === "true") {
            button.setAttribute("aria-expanded", "false");
            panel.hidden = true;
            results.setAttribute("aria-busy", "false");
            return;
        }
        buttons.forEach(item => item.setAttribute("aria-expanded", String(item === button)));
        panel.hidden = false;
        moduleLabel.textContent = button.dataset.moduleName;
        results.setAttribute("aria-busy", "true");
        results.textContent = "Loading proposals...";
        panel.scrollIntoView({ behavior: "smooth", block: "start" });

        try {
            if (!button.dataset.url || !button.dataset.moduleId) {
                throw new Error("Request or module ID is missing");
            }
            const proposals = await jsonResponse(button.dataset.url);
            if (!Array.isArray(proposals)) throw new Error("Invalid proposals response");
            if (current !== activeRequest) return;
            if (!proposals.length) {
                results.textContent = "There are no proposals for this request yet.";
                return;
            }
            const data = await jsonResponse(
                `/api/dashboard/get_tutors?module_id=${encodeURIComponent(button.dataset.moduleId)}`
            );
            if (!Array.isArray(data.tutors)) throw new Error("Invalid tutors response");
            if (current !== activeRequest) return;

            const tutors = new Map(data.tutors.map(tutor => [tutor.id, tutor]));
            const grid = document.createElement("div");
            grid.className = "tutor-grid";
            proposals.forEach(proposal => {
                const tutor = tutors.get(proposal.tutorId);
                let card;
                const actionStatus = document.createElement("p");
                actionStatus.setAttribute("role", "status");
                if (tutor) {
                    card = globalThis.createDashboardTutorCard(tutor, {
                        id: button.dataset.moduleId,
                        name: button.dataset.moduleName,
                    }, event => {
                        if (!panel.dataset.sessionUrl || !button.dataset.requestId || !proposal.id) {
                            actionStatus.textContent = "Cannot request this session: request details are missing.";
                            return;
                        }
                        const form = document.createElement("form");
                        form.method = "POST";
                        form.action = panel.dataset.sessionUrl;
                        form.hidden = true;
                        Object.entries({
                            csrf_token: panel.dataset.csrf,
                            type: "proposal",
                            request_id: button.dataset.requestId,
                            proposal_id: proposal.id,
                            tutorId: proposal.tutorId,
                        }).forEach(([name, value]) => {
                            const input = document.createElement("input");
                            input.type = "hidden";
                            input.name = name;
                            input.value = value;
                            form.append(input);
                        });
                        document.body.append(form);
                        event.currentTarget.disabled = true;
                        form.submit();
                    });
                } else {
                    card = document.createElement("article");
                    card.className = "tutor-card";
                    const message = document.createElement("p");
                    message.textContent = "Tutor details are unavailable.";
                    card.append(message);
                }
                const status = document.createElement("p");
                status.textContent = `Proposal status: ${proposal.status || "Unavailable"}`;
                card.append(status, actionStatus);
                grid.append(card);
            });
            results.replaceChildren(grid);
        } catch (error) {
            if (current !== activeRequest) return;
            console.error("Could not load request proposals:", error);
            results.textContent = "Could not load proposals. Select this request again to retry.";
        } finally {
            if (current === activeRequest) results.setAttribute("aria-busy", "false");
        }
    }));
});
