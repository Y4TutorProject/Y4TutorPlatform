// Dashboard script for handling module selection and displaying tutors for the selected module
document.addEventListener("DOMContentLoaded", function () {
    const moduleButtons = document.querySelectorAll(".module-btn");
    const results = document.getElementById("tutor-results");
    const selectedModule = document.getElementById("selected-module");
    let activeRequest = 0;
    // Utility function to create an element with optional class and text content
    function element(tag, className, text) {
        const node = document.createElement(tag);
        node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    // Display a state message (loading, error, etc.) in the results container
    function showState(title, message, isError = false) {
        const state = element("div", `tutor-state${isError ? " tutor-state-error" : ""}`);
        state.append(
            element("h3", "", title),
            element("p", "", message)
        );
        results.replaceChildren(state);
    }

    // Badge showing the match percentage, coloured green (high), yellow (medium) or red (low)
    function matchBadge(similarity) {
        const tier = similarity >= 70 ? "high" : similarity >= 30 ? "medium" : "low";
        return element("span", `match-badge match-${tier}`, `${similarity}% match`);
    }

    const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

    // Students' average rating of a tutor (YGPT-128). Left out if reviews couldn't be loaded.
    function ratingLine(rating) {
        if (!rating) return null;
        if (!rating.count) return element("p", "tutor-rating tutor-rating-none", "No reviews yet");
        return element("p", "tutor-rating", `\u2605 ${rating.average.toFixed(1)} out of 5 \u00b7 ${plural(rating.count, "review")}`);
    }

    const REPORT_REASONS = [["harassment", "Harassment"], ["spam", "Spam"], ["inappropriate", "Inappropriate"], ["other", "Something else"]];
    // The page's CSRF token, from the sessions list or the request form.
    function csrfToken() {
        const holder = document.querySelector && document.querySelector("[data-csrf]");
        return holder ? holder.dataset.csrf : "";
    }

    // A form under the review to report it to admins (YGPT-89). Opened by its Report button.
    function reportForm(review, close) {
        const form = element("div", "tutor-review-report");
        const reasonLabel = element("label", "form-label", "Why are you reporting this review?");
        const reason = element("select", "form-select form-select-sm");
        reason.id = `report-reason-${review.id}`;
        reasonLabel.htmlFor = reason.id;
        REPORT_REASONS.forEach(([value, text]) => {
            const option = element("option", "", text);
            option.value = value;
            reason.append(option);
        });
        const detailsLabel = element("label", "form-label", "What's wrong with it? (optional, only admins see this)");
        const details = element("textarea", "form-control form-control-sm");
        details.id = `report-details-${review.id}`;
        detailsLabel.htmlFor = details.id;
        details.rows = 2;
        details.maxLength = 1000;
        const status = element("p", "tutor-reviews-state");
        status.setAttribute("role", "status");
        const send = element("button", "btn btn-dark btn-sm", "Send report");
        send.type = "button";
        const cancel = element("button", "btn btn-outline-secondary btn-sm", "Cancel");
        cancel.type = "button";
        cancel.addEventListener("click", close);
        send.addEventListener("click", async () => {
            send.disabled = cancel.disabled = true;
            status.textContent = "Sending\u2026";
            try {
                const response = await fetch(`/api/dashboard/reviews/${encodeURIComponent(review.id)}/report`, {
                    method: "POST", credentials: "same-origin",
                    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
                    body: JSON.stringify({ reason: reason.value, details: details.value.trim() }),
                });
                const data = await response.json().catch(() => ({}));
                if (!response.ok) throw new Error(data.error || "The report wasn't sent. Try again.");
                form.replaceChildren(element("p", "tutor-reviews-state", "Thanks. Your report was sent to the admins."));
            } catch (error) {
                status.textContent = error instanceof TypeError ? "Unable to connect. Check your connection and try again." : error.message;
                send.disabled = cancel.disabled = false;
            }
        });
        const buttons = element("div", "tutor-review-report-actions");
        buttons.append(send, cancel);
        form.append(reasonLabel, reason, detailsLabel, details, buttons, status);
        return form;
    }

    function reviewItem(review, reviewer = "A student") {
        const item = element("li", "tutor-review");
        const top = element("p", "tutor-review-top");
        const stars = element("span", "tutor-review-stars", "\u2605".repeat(review.rating) + "\u2606".repeat(5 - review.rating));
        stars.setAttribute("aria-hidden", "true");
        const date = new Date(review.createdAt).toLocaleDateString([], { dateStyle: "medium" });
        top.append(stars, element("span", "", `${review.rating} out of 5 \u00b7 ${review.reviewerName || reviewer} \u00b7 ${date}`));
        item.append(top);
        if (review.comment) item.append(element("p", "tutor-review-comment", review.comment));
        if (review.canReport) {
            const open = element("button", "tutor-review-report-link", "Report");
            open.type = "button";
            open.setAttribute("aria-expanded", "false");
            let form = null;
            const close = () => {
                form.remove();
                form = null;
                open.hidden = false;
                open.setAttribute("aria-expanded", "false");
                if (open.focus) open.focus();
            };
            open.addEventListener("click", () => {
                form = reportForm(review, close);
                open.hidden = true;
                open.setAttribute("aria-expanded", "true");
                item.append(form);
            });
            top.append(open);
        }
        return item;
    }

    // "Read reviews" opens the tutor's reviews on their card, loading them the first time.
    function reviewsToggle(tutor) {
        const button = element("button", "message-link", "Read reviews");
        button.type = "button";
        button.setAttribute("aria-expanded", "false");
        const panel = element("div", "tutor-reviews");
        panel.hidden = true;
        let loaded = false;
        button.addEventListener("click", async () => {
            const opening = panel.hidden;
            panel.hidden = !opening;
            button.setAttribute("aria-expanded", String(opening));
            button.textContent = opening ? "Hide reviews" : "Read reviews";
            if (!opening || loaded) return;
            panel.setAttribute("aria-busy", "true");
            panel.replaceChildren(element("p", "tutor-reviews-state", "Loading reviews\u2026"));
            try {
                const response = await fetch(`/api/dashboard/users/${encodeURIComponent(tutor.id)}/reviews?as=tutor`);
                if (!response.ok || response.redirected) throw new Error(`Request failed with status ${response.status}`);
                const { reviews } = await response.json();
                if (!Array.isArray(reviews)) throw new Error("Invalid reviews response");
                const list = element("ul", "tutor-review-list");
                reviews.forEach(review => list.append(reviewItem(review)));
                panel.replaceChildren(reviews.length ? list : element("p", "tutor-reviews-state", "No reviews yet."));
                loaded = true;
            } catch (error) {
                // Not marked as loaded, so hiding and opening them again tries again.
                panel.replaceChildren(element("p", "tutor-reviews-state tutor-state-error",
                    "Couldn't load the reviews. Hide them and select Read reviews to try again."));
            } finally {
                panel.setAttribute("aria-busy", "false");
            }
        });
        return { button, panel };
    }

    // Create a card element for a tutor with their details and messaging option
    function tutorCard(tutor, module, onRequestSession) {
        const card = element("article", "tutor-card");
        const header = element("div", "tutor-card-header");
        const name = tutor.username || "Tutor";
        const avatar = element("div", "tutor-avatar", name.trim().charAt(0).toUpperCase() || "T");
        avatar.setAttribute("aria-hidden", "true");
        const identity = element("div", "tutor-identity");
        identity.append(element("h3", "tutor-name", name));
        const rating = ratingLine(tutor.rating);
        if (rating) identity.append(rating);
        header.append(avatar, identity);
        if (typeof tutor.similarity === "number") header.append(matchBadge(tutor.similarity));

        const preferences = element("div", "tutor-preferences");
        preferences.append(element("p", "preferences-label", "TEACHING PREFERENCES"));
        const chips = element("ul", "preference-list");
        const labels = {
            auditory: "Auditory",
            visual: "Visual",
            reading_writing: "Reading & writing",
            kinesthetic: "Kinesthetic"
        };
        Object.entries(tutor.teaching_preferences_completed === false ? {} : tutor.preferences?.teaching?.styles || {}).forEach(([key, score]) => {
            const label = labels[key] || key.replace(/_/g, " ");
            chips.append(element("li", "preference-chip", `${label} \u00b7 ${score}/10`));
        });
        if (chips.childElementCount) {
            preferences.append(chips);
        } else {
            preferences.append(element("p", "preferences-empty", "Teaching preferences not set yet. Match unavailable."));
        }

        
        // trigger messaging (ppasses the userid and username)
        const message = element("button", "message-link", "Message tutor");
        message.type = "button";
        message.disabled = true;
        message.title = "Messaging is not available here yet";
        message.addEventListener("click", () => {
            window.location.href = `/api/dashboard/getmessages?user_id=${encodeURIComponent(tutor.id)}&username=${encodeURIComponent(tutor.username)}`;
        });
        message.disabled = false;
        message.title = "";

        const actions = element("div", "tutor-card-actions");
        const request = element("button", "message-link", "Request session");
        request.type = "button";
        request.addEventListener("click", onRequestSession || (() => openSessionRequest(
            { id: tutor.id, name }, [{ id: module.id, name: module.name }])));
        actions.append(message, request);
        card.append(header, preferences, actions);
        if (tutor.rating && tutor.rating.count) {
            const reviews = reviewsToggle(tutor);
            actions.append(reviews.button);
            card.append(reviews.panel);
        }
        return card;
    }
    globalThis.createDashboardTutorCard = tutorCard;

    // Add event listeners to module buttons to fetch and display tutors for the selected module
    moduleButtons.forEach(button => {
        button.addEventListener("click", async function () {
            const requestId = ++activeRequest;
            moduleButtons.forEach(item => item.setAttribute("aria-pressed", String(item === button)));
            selectedModule.textContent = button.querySelector(".module-name").textContent.trim();
            results.setAttribute("aria-busy", "true");
            showState("Finding tutors", "Loading available tutors for this module.");

            try {
                const response = await fetch(`/api/dashboard/get_tutors?module_id=${encodeURIComponent(button.dataset.module)}`);
                if (!response.ok || response.redirected) {
                    throw new Error(`Request failed with status ${response.status}`);
                }
                const { tutors } = await response.json();
                if (!Array.isArray(tutors)) throw new Error("Invalid tutor response");
                if (requestId !== activeRequest) return;
                if (tutors.length === 0) {
                    showState("No tutors found", "There are no tutors available for this module yet.");
                } else {
                    const grid = element("div", "tutor-grid");
                    tutors.forEach(tutor => grid.append(tutorCard(tutor, {
                        id: button.dataset.module,
                        name: button.querySelector(".module-name").textContent.trim()
                    })));
                    results.replaceChildren(grid);
                }
            } catch (error) {
                if (requestId !== activeRequest) return;
                showState("Couldn't load tutors", "Please try selecting this module again.", true);
                console.error("Error fetching tutors:", error);
            } finally {
                if (requestId === activeRequest) results.setAttribute("aria-busy", "false");
            }
        });
    });

    // Reviews about the signed-in person, on their profile, for the role they're using.
    const profileReviews = document.getElementById("profile-reviews");
    if (profileReviews) loadProfileReviews(profileReviews);

    async function loadProfileReviews(section) {
        const role = section.dataset.role === "tutor" ? "tutor" : "student";
        const reviewers = role === "tutor" ? "students" : "tutors";
        const summary = document.getElementById("profile-reviews-summary");
        const body = document.getElementById("profile-reviews-body");
        section.setAttribute("aria-busy", "true");
        try {
            const response = await fetch(`/api/dashboard/users/${encodeURIComponent(section.dataset.userId)}/reviews?as=${role}`);
            if (!response.ok || response.redirected) throw new Error(`Request failed with status ${response.status}`);
            const data = await response.json();
            if (!Array.isArray(data.reviews)) throw new Error("Invalid reviews response");
            const count = data.summary && data.summary.count;
            if (!count) {
                summary.textContent = "";
                body.replaceChildren(element("p", "tutor-reviews-state",
                    `No reviews yet. Your ${reviewers} can review you for 14 days after each completed session.`));
                return;
            }
            summary.textContent = `\u2605 ${data.summary.average.toFixed(1)} out of 5 from ${plural(count, reviewers.slice(0, -1))}`;
            const list = element("ul", "tutor-review-list");
            data.reviews.forEach(review => list.append(reviewItem(review, role === "tutor" ? "A student" : "A tutor")));
            body.replaceChildren(list);
        } catch (error) {
            summary.textContent = "";
            body.replaceChildren(element("p", "tutor-reviews-state tutor-state-error",
                "Couldn't load your reviews. Refresh the page to try again."));
            console.error("Error fetching profile reviews:", error);
        } finally {
            section.setAttribute("aria-busy", "false");
        }
    }
});
