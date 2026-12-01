/**
 * CampusCare V1 — Maintenance Personnel Dashboard Controller (Phase 4)
 */

import {
    broadcastPortalLogout,
    clearPortalSession,
    expirePortalSession,
    requirePortalSession,
    updatePortalProfile,
} from "../core/session.js";
import {
    compressImageFile,
    emitLiveSync,
    formatDisplayName,
    getInitials,
    hideFeedback,
    onLiveSync,
    safeMediaUrl,
    setButtonLoading,
    showFeedback,
    showToast,
} from "../core/ui.js?v=20261125a";
import { authService } from "../services/auth.service.js";
import { maintenanceService } from "../services/maintenance.service.js?v=20261130b";

const STATUS_LABELS = {
    pending: "Pending",
    in_progress: "In Progress",
    on_hold: "On Hold",
    resolved: "Resolved",
    closed: "Closed",
    rejected: "Rejected",
};

const MAX_IMAGE_BYTES = 5 * 1024 * 1024;
const ALLOWED_MIME = new Set(["image/jpeg", "image/png", "image/webp"]);

const state = {
    session: null,
    activeView: "viewQueue",
    scope: "all",
    statusFilter: "all",
    searchQuery: "",
    myWorkStatusFilter: "all",
    myWorkSearch: "",
    reopenedFilter: "active",
    reopenedSearch: "",
    queueTickets: [],
    myWorkTickets: [],
    reopenedTickets: [],
    lastStats: {
        available_queue: 0,
        my_in_progress: 0,
        my_on_hold: 0,
        my_resolved: 0,
        reopened_count: 0,
    },
    queueInFlight: false,
    myWorkInFlight: false,
    reopenedInFlight: false,
    activeTicket: null,
    selectedProofFile: null,
    proofPreviewUrl: null,
    supplyCatalog: null,
    readyToClaim: [],
    notifiedClaimIds: new Set(),
    notifiedDeclinedIds: new Set(),
};

function formatDateTime(iso) {
    if (!iso) return "—";
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return "—";
    return dt.toLocaleDateString("en-PH", {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
    });
}

function makeStatusBadge(status, isReopened = false) {
    const safeStatus = Object.prototype.hasOwnProperty.call(STATUS_LABELS, status) ? status : "pending";
    const span = document.createElement("span");
    const showReopenedStatus = Boolean(isReopened) && safeStatus === "pending";
    span.className = `status-pill status-${showReopenedStatus ? "reopened" : safeStatus}`;
    span.textContent = showReopenedStatus ? "Reopened" : (STATUS_LABELS[status] || String(status || "Pending"));
    return span;
}

function renderSpecialtiesBar(specialties) {
    const bar = document.getElementById("specialtyBadgesBar");
    if (!bar) return;
    bar.innerHTML = `<span class="specialty-bar-label">Assigned Specialties (Admin-Managed):</span>`;

    if (!specialties || specialties.length === 0) {
        const empty = document.createElement("span");
        empty.className = "text-muted small";
        empty.textContent = "None assigned — contact Administrator";
        bar.appendChild(empty);
        return;
    }

    specialties.forEach((spec) => {
        const badge = document.createElement("span");
        badge.className = "specialty-badge";
        badge.innerHTML = `<i class="bi bi-wrench"></i>`;
        badge.appendChild(document.createTextNode(` ${spec.name}`));
        bar.appendChild(badge);
    });
}

function renderProfileUi(profile) {
    const displayName = formatDisplayName(profile, "Technician");
    const initials = getInitials(profile, "M");

    document.querySelectorAll(".user-display-name").forEach((el) => {
        el.textContent = displayName;
    });
    document.querySelectorAll(".user-greeting-name").forEach((el) => {
        el.textContent = profile.first_name || displayName;
    });
    document.querySelectorAll(".user-initials").forEach((el) => {
        el.textContent = initials;
    });

    document.getElementById("profileFirstName").textContent = profile.first_name || "—";
    document.getElementById("profileMiddleName").textContent = profile.middle_name || "—";
    document.getElementById("profileLastName").textContent = profile.last_name || "—";
    document.getElementById("profileEmail").textContent = profile.email || "—";
    document.getElementById("profilePhone").textContent = profile.phone_number
        ? `${profile.phone_number} (SMS Primary + Gmail Failover)`
        : "Not set (Gmail SMTP Fallback Active)";

    const specs = profile.specialties || [];
    document.getElementById("profileSpecialties").textContent = specs.length
        ? specs.map((s) => s.name).join(", ")
        : "None assigned";

    const phoneInput = document.getElementById("maintPhoneInput");
    const deptInput = document.getElementById("maintDepartmentInput");
    if (phoneInput) phoneInput.value = profile.phone_number || "";
    if (deptInput) deptInput.value = profile.department || "";

    renderSpecialtiesBar(specs);
}

function syncNavAndHeader() {
    const viewId = state.activeView;

    // Highlight desktop sidebar nav
    document.querySelectorAll(".sidebar-nav-link[data-view-target]").forEach((link) => {
        link.classList.toggle("active", link.getAttribute("data-view-target") === viewId);
    });

    // Highlight mobile bottom nav
    document.querySelectorAll(".mobile-tab-item[data-mobile-view]").forEach((tab) => {
        tab.classList.toggle("active", tab.getAttribute("data-mobile-view") === viewId);
    });
}

function switchView(viewId) {
    state.activeView = viewId;
    document.querySelectorAll(".dash-view").forEach((v) => {
        v.hidden = v.id !== viewId;
    });

    syncNavAndHeader();

    if (viewId === "viewQueue") {
        loadQueue();
    } else if (viewId === "viewMyWork") {
        loadMyWork();
    } else if (viewId === "viewReopened") {
        loadReopenedWork();
    }
}

function syncScopePills() {
    document.querySelectorAll(".scope-pill").forEach((pill) => {
        pill.classList.toggle("active", pill.getAttribute("data-scope") === state.scope);
    });
}

function createQueueRow(ticket) {
    const row = document.createElement("div");
    row.className = "queue-ticket-row";
    row.setAttribute("role", "listitem");

    const colCode = document.createElement("div");
    colCode.className = "ticket-id queue-col-code";
    colCode.textContent = ticket.ticket_code;

    const colAsset = document.createElement("div");
    colAsset.className = "queue-col-asset";
    const title = document.createElement("span");
    title.className = "ticket-asset-title";
    title.textContent = ticket.asset;
    const sub = document.createElement("span");
    sub.className = "ticket-location-sub";
    sub.textContent = `${ticket.building} · ${ticket.room}`;
    colAsset.append(title, sub);

    const colCat = document.createElement("div");
    colCat.className = "queue-col-cat small fw-semibold text-dark";
    colCat.textContent = ticket.category_name;

    const colStatus = document.createElement("div");
    colStatus.className = "queue-col-status";
    colStatus.appendChild(makeStatusBadge(ticket.status, ticket.is_reopened));
    if (ticket.procurement_label) {
        const procBadge = document.createElement("span");
        const isReadyClaim = ticket.procurement_status === "issued";
        const isDeclined = ticket.procurement_status === "supply_rejected" || ticket.procurement_status === "budget_rejected";
        procBadge.className = isReadyClaim
            ? "badge rounded-pill text-bg-success mt-1 d-inline-block"
            : isDeclined
                ? "badge rounded-pill text-bg-danger mt-1 d-inline-block"
                : "badge rounded-pill text-bg-light border text-secondary mt-1 d-inline-block";
        procBadge.textContent = ticket.procurement_label;
        colStatus.appendChild(procBadge);
    }

    const colUpdated = document.createElement("div");
    colUpdated.className = "ticket-updated-time queue-col-updated";
    colUpdated.textContent = formatDateTime(ticket.updated_at);

    const colAction = document.createElement("div");
    colAction.className = "queue-col-action text-end";

    const readyClaim = !ticket.can_claim
        ? state.readyToClaim.find((item) => item.ticket_id === ticket.id)
        : null;

    if (ticket.can_claim) {
        const claimBtn = document.createElement("button");
        claimBtn.type = "button";
        claimBtn.className = "btn-queue-claim";
        const isPreAssigned = Boolean(ticket.assigned_to && ticket.is_claimed_by_me);
        const icon = document.createElement("i");
        icon.className = "bi bi-check2-circle";
        const label = document.createElement("span");
        label.textContent = isPreAssigned ? "Acknowledge" : "Claim";
        claimBtn.append(icon, document.createTextNode(" "), label);
        claimBtn.addEventListener("click", async (e) => {
            e.stopPropagation();
            await handleClaim(ticket.id, claimBtn);
        });
        colAction.appendChild(claimBtn);
    } else if (readyClaim) {
        const claimedBtn = document.createElement("button");
        claimedBtn.type = "button";
        claimedBtn.className = "btn-queue-claim";
        const icon = document.createElement("i");
        icon.className = "bi bi-check2-circle";
        const label = document.createElement("span");
        label.textContent = "Claimed";
        claimedBtn.append(icon, document.createTextNode(" "), label);
        claimedBtn.addEventListener("click", async (e) => {
            e.stopPropagation();
            await handleConfirmPartsClaim(readyClaim.id, claimedBtn, { buttonLabel: "Claimed" });
        });
        colAction.appendChild(claimedBtn);
    } else {
        const viewBtn = document.createElement("button");
        viewBtn.type = "button";
        viewBtn.className = "btn-queue-view";
        viewBtn.textContent = ticket.is_claimed_by_me && ["in_progress", "on_hold"].includes(ticket.status)
            ? "Update"
            : "Details";
        viewBtn.addEventListener("click", (e) => {
            e.stopPropagation();
            openTicketModal(ticket.id);
        });
        colAction.appendChild(viewBtn);
    }

    row.append(colCode, colAsset, colCat, colStatus, colUpdated, colAction);
    row.addEventListener("click", () => openTicketModal(ticket.id));
    return row;
}

function renderEmptyQueue(container, message) {
    container.innerHTML = "";
    const wrap = document.createElement("div");
    wrap.className = "tickets-empty";

    const icon = document.createElement("div");
    icon.className = "tickets-empty-icon";
    icon.innerHTML = `<i class="bi bi-clipboard2-check"></i>`;

    const p = document.createElement("p");
    p.className = "text-muted small mb-0";
    p.textContent = message;

    wrap.append(icon, p);
    container.appendChild(wrap);
}

function renderQueueStats(s) {
    state.lastStats = {
        available_queue: Number(s?.available_queue || 0),
        my_in_progress: Number(s?.my_in_progress || 0),
        my_on_hold: Number(s?.my_on_hold || 0),
        my_resolved: Number(s?.my_resolved || 0),
        reopened_count: Number(s?.reopened_count || 0),
    };
    document.getElementById("statAvailable").textContent = String(state.lastStats.available_queue);
    document.getElementById("statInProgress").textContent = String(state.lastStats.my_in_progress);
    document.getElementById("statOnHold").textContent = String(state.lastStats.my_on_hold);
    document.getElementById("statResolved").textContent = String(state.lastStats.my_resolved);

    const myInProg = document.getElementById("myWorkInProgress");
    const myOnHold = document.getElementById("myWorkOnHold");
    const myResolved = document.getElementById("myWorkResolved");
    if (myInProg) myInProg.textContent = String(state.lastStats.my_in_progress);
    if (myOnHold) myOnHold.textContent = String(state.lastStats.my_on_hold);
    if (myResolved) myResolved.textContent = String(state.lastStats.my_resolved);

    const myActiveTotal = state.lastStats.my_in_progress + state.lastStats.my_on_hold;
    const myHeaderChip = document.getElementById("myWorkHeaderCount");
    if (myHeaderChip) {
        myHeaderChip.textContent = `${myActiveTotal} active`;
        myHeaderChip.classList.toggle("has-active", myActiveTotal > 0);
    }

    const reopenedTotal = state.lastStats.reopened_count;
    ["sidebarReopenedBadge", "mobileReopenedBadge"].forEach((id) => {
        const badgeEl = document.getElementById(id);
        if (!badgeEl) return;
        badgeEl.textContent = String(reopenedTotal);
        badgeEl.hidden = reopenedTotal <= 0;
    });
    const headerChip = document.getElementById("reopenedHeaderCount");
    if (headerChip) {
        headerChip.textContent = `${reopenedTotal} active`;
        headerChip.classList.toggle("has-active", reopenedTotal > 0);
    }
}

function renderQueueRows(tickets) {
    const listEl = document.getElementById("queueTicketsList");
    const countEl = document.getElementById("queueShowingCount");
    if (!listEl || !countEl) return;

    listEl.innerHTML = "";
    if (!tickets.length) {
        const msg = state.isAvailable === false
            ? "You are currently Off Duty. New queued tickets will appear here once you are back On Duty."
            : state.scope === "available"
                ? "No unclaimed tickets in your assigned specialties right now."
                : "No matching tickets found for this filter.";
        renderEmptyQueue(listEl, msg);
        countEl.textContent = "Showing 0 tickets";
        return;
    }

    tickets.forEach((t) => listEl.appendChild(createQueueRow(t)));
    countEl.textContent = `Showing ${tickets.length} ticket${tickets.length === 1 ? "" : "s"}`;
}

function renderMyWorkRows(tickets) {
    const listEl = document.getElementById("myWorkList");
    const countEl = document.getElementById("myWorkShowingCount");
    if (!listEl || !countEl) return;

    listEl.innerHTML = "";
    if (!tickets.length) {
        renderEmptyQueue(listEl, "You have no claimed tickets matching this filter.");
        countEl.textContent = "Showing 0 claimed tickets";
        return;
    }

    tickets.forEach((t) => listEl.appendChild(createQueueRow(t)));
    countEl.textContent = `Showing ${tickets.length} claimed ticket${tickets.length === 1 ? "" : "s"}`;
}

async function loadMyWork({ silent = false } = {}) {
    if (state.myWorkInFlight) return;
    state.myWorkInFlight = true;
    const listEl = document.getElementById("myWorkList");
    try {
        const res = await maintenanceService.getQueue(state.session.accessToken, {
            scope: "mine",
            status: state.myWorkStatusFilter,
            search: state.myWorkSearch,
        });
        renderQueueStats(res.stats || {});
        syncReadyToClaim(res.ready_to_claim || []);
        syncDeclinedRequests(res.declined_requests || []);
        state.myWorkTickets = res.tickets || [];
        renderMyWorkRows(state.myWorkTickets);
    } catch (err) {
        if (!silent && listEl) {
            renderEmptyQueue(listEl, err.message || "Unable to load your claimed work.");
        }
    } finally {
        state.myWorkInFlight = false;
    }
}

function createReopenedCard(ticket) {
    const card = document.createElement("article");
    card.className = "reopened-card";
    card.setAttribute("role", "listitem");

    const top = document.createElement("div");
    top.className = "reopened-card-top";

    const codeGroup = document.createElement("div");
    codeGroup.className = "reopened-code-group";

    const code = document.createElement("span");
    code.className = "ticket-id";
    code.textContent = ticket.ticket_code;

    const cat = document.createElement("span");
    cat.className = "reopened-cat-chip";
    cat.textContent = ticket.category_name;

    codeGroup.append(code, cat);
    if (ticket.reopened_at) {
        const ts = document.createElement("span");
        ts.className = "reopened-time-meta";
        ts.textContent = `Reopened ${formatDateTime(ticket.reopened_at)}`;
        codeGroup.appendChild(ts);
    }

    top.append(codeGroup, makeStatusBadge(ticket.status, ticket.is_reopened));

    const title = document.createElement("div");
    title.className = "reopened-card-title";
    title.textContent = ticket.asset;

    const meta = document.createElement("div");
    meta.className = "reopened-card-meta";
    const assigneeNote = ticket.assigned_to_name ? ` · Assigned: ${ticket.assigned_to_name}` : " · Unclaimed";
    meta.textContent = `${ticket.building} · ${ticket.room}${assigneeNote}`;

    const quote = document.createElement("div");
    quote.className = "reopened-reason-quote";
    const quoteLabel = document.createElement("div");
    quoteLabel.className = "reopened-reason-label";
    quoteLabel.textContent = "Reporter's Reason for Reopening";
    const quoteText = document.createElement("div");
    quoteText.className = "reopened-reason-text";
    quoteText.textContent = ticket.reopen_reason || "Reopened by reporter.";
    quote.append(quoteLabel, quoteText);

    const footer = document.createElement("div");
    footer.className = "reopened-card-footer";

    const updated = document.createElement("span");
    updated.className = "reopened-time-meta";
    updated.textContent = `Last updated ${formatDateTime(ticket.updated_at)}`;

    const actionWrap = document.createElement("div");
    const readyClaim = !ticket.can_claim
        ? state.readyToClaim.find((item) => item.ticket_id === ticket.id)
        : null;
    if (ticket.can_claim) {
        const claimBtn = document.createElement("button");
        claimBtn.type = "button";
        claimBtn.className = "btn-queue-claim";
        const isPreAssigned = Boolean(ticket.assigned_to && ticket.is_claimed_by_me);
        const icon = document.createElement("i");
        icon.className = "bi bi-check2-circle";
        const label = document.createElement("span");
        label.textContent = isPreAssigned ? "Acknowledge & Rework" : "Claim & Rework";
        claimBtn.append(icon, document.createTextNode(" "), label);
        claimBtn.addEventListener("click", async (e) => {
            e.stopPropagation();
            await handleClaim(ticket.id, claimBtn);
        });
        actionWrap.appendChild(claimBtn);
    } else if (readyClaim) {
        const claimedBtn = document.createElement("button");
        claimedBtn.type = "button";
        claimedBtn.className = "btn-queue-claim";
        const icon = document.createElement("i");
        icon.className = "bi bi-check2-circle";
        const label = document.createElement("span");
        label.textContent = "Claimed";
        claimedBtn.append(icon, document.createTextNode(" "), label);
        claimedBtn.addEventListener("click", async (e) => {
            e.stopPropagation();
            await handleConfirmPartsClaim(readyClaim.id, claimedBtn, { buttonLabel: "Claimed" });
        });
        actionWrap.appendChild(claimedBtn);
    } else {
        const viewBtn = document.createElement("button");
        viewBtn.type = "button";
        viewBtn.className = "btn-queue-view";
        viewBtn.textContent = ticket.is_claimed_by_me && ["in_progress", "on_hold"].includes(ticket.status)
            ? "Update Repair"
            : "View Details";
        viewBtn.addEventListener("click", (e) => {
            e.stopPropagation();
            openTicketModal(ticket.id);
        });
        actionWrap.appendChild(viewBtn);
    }

    footer.append(updated, actionWrap);
    card.append(top, title, meta, quote, footer);
    card.addEventListener("click", () => openTicketModal(ticket.id));
    return card;
}

function renderReopenedCards(tickets) {
    const listEl = document.getElementById("reopenedCardsList");
    const countEl = document.getElementById("reopenedShowingCount");
    if (!listEl || !countEl) return;

    listEl.innerHTML = "";
    if (!tickets.length) {
        const wrap = document.createElement("div");
        wrap.className = "dash-card";
        renderEmptyQueue(
            wrap,
            state.reopenedFilter === "active"
                ? "No reopened tickets requiring attention right now."
                : "No reopened tickets match this filter."
        );
        listEl.appendChild(wrap);
        countEl.textContent = "Showing 0 reopened tickets";
        return;
    }

    tickets.forEach((t) => listEl.appendChild(createReopenedCard(t)));
    countEl.textContent = `Showing ${tickets.length} reopened ticket${tickets.length === 1 ? "" : "s"}`;
}

async function loadReopenedWork({ silent = false } = {}) {
    if (state.reopenedInFlight) return;
    state.reopenedInFlight = true;
    const listEl = document.getElementById("reopenedCardsList");
    try {
        const statusParam = state.reopenedFilter === "active" ? null : state.reopenedFilter;
        const res = await maintenanceService.getQueue(state.session.accessToken, {
            scope: "reopened",
            status: statusParam,
            search: state.reopenedSearch,
        });
        renderQueueStats(res.stats || {});
        syncReadyToClaim(res.ready_to_claim || []);
        syncDeclinedRequests(res.declined_requests || []);
        state.reopenedTickets = res.tickets || [];
        renderReopenedCards(state.reopenedTickets);
    } catch (err) {
        if (!silent && listEl) {
            listEl.innerHTML = "";
            const wrap = document.createElement("div");
            wrap.className = "dash-card";
            renderEmptyQueue(wrap, err.message || "Unable to load reopened tickets.");
            listEl.appendChild(wrap);
        }
    } finally {
        state.reopenedInFlight = false;
    }
}

function applyTicketToQueue(updated, { oldStatus = null, wasClaimable = false } = {}) {
    if (!updated?.id) return;
    const stats = { ...state.lastStats };
    if (oldStatus) {
        if (oldStatus === "pending" && wasClaimable && stats.available_queue > 0) stats.available_queue -= 1;
        else if (oldStatus === "in_progress" && stats.my_in_progress > 0) stats.my_in_progress -= 1;
        else if (oldStatus === "on_hold" && stats.my_on_hold > 0) stats.my_on_hold -= 1;
        else if ((oldStatus === "resolved" || oldStatus === "closed") && stats.my_resolved > 0) stats.my_resolved -= 1;
        if (updated.is_reopened && ["pending", "in_progress", "on_hold"].includes(oldStatus) && stats.reopened_count > 0) {
            stats.reopened_count -= 1;
        }
    }
    if (updated.status === "pending" && updated.can_claim) stats.available_queue += 1;
    else if (updated.status === "in_progress") stats.my_in_progress += 1;
    else if (updated.status === "on_hold") stats.my_on_hold += 1;
    else if (updated.status === "resolved" || updated.status === "closed") stats.my_resolved += 1;
    if (updated.is_reopened && ["pending", "in_progress", "on_hold"].includes(updated.status)) {
        stats.reopened_count += 1;
    }
    renderQueueStats(stats);

    const idx = state.queueTickets.findIndex((t) => t.id === updated.id);
    if (idx >= 0) {
        state.queueTickets[idx] = { ...state.queueTickets[idx], ...updated };
    } else {
        state.queueTickets.unshift(updated);
    }

    const filtered = state.queueTickets.filter((t) => {
        if (state.scope === "available" && !t.can_claim) return false;
        if (state.statusFilter !== "all" && t.status !== state.statusFilter) return false;
        return true;
    });
    renderQueueRows(filtered);

    if (updated.is_claimed_by_me && updated.status !== "pending") {
        const mIdx = state.myWorkTickets.findIndex((t) => t.id === updated.id);
        if (mIdx >= 0) {
            state.myWorkTickets[mIdx] = { ...state.myWorkTickets[mIdx], ...updated };
        } else {
            state.myWorkTickets.unshift(updated);
        }
        const filteredMine = state.myWorkTickets.filter(
            (t) => state.myWorkStatusFilter === "all" || t.status === state.myWorkStatusFilter
        );
        renderMyWorkRows(filteredMine);
    }

    if (updated.is_reopened) {
        const rIdx = state.reopenedTickets.findIndex((t) => t.id === updated.id);
        if (rIdx >= 0) {
            state.reopenedTickets[rIdx] = { ...state.reopenedTickets[rIdx], ...updated };
        }
        const filteredReopened = state.reopenedTickets.filter((t) => {
            if (state.reopenedFilter === "active") {
                return ["pending", "in_progress", "on_hold"].includes(t.status);
            }
            return t.status === state.reopenedFilter;
        });
        renderReopenedCards(filteredReopened);
    }
}

async function loadQueue({ silent = false } = {}) {
    if (state.queueInFlight) return;
    state.queueInFlight = true;
    const listEl = document.getElementById("queueTicketsList");
    try {
        const res = await maintenanceService.getQueue(state.session.accessToken, {
            scope: state.scope,
            status: state.statusFilter,
            search: state.searchQuery,
        });

        state.isAvailable = res.is_available !== false;
        renderQueueStats(res.stats || {});
        renderSpecialtiesBar(res.specialties || []);
        syncReadyToClaim(res.ready_to_claim || []);
        syncDeclinedRequests(res.declined_requests || []);

        state.queueTickets = res.tickets || [];
        renderQueueRows(state.queueTickets);
    } catch (err) {
        if (!silent) {
            renderEmptyQueue(listEl, err.message || "Unable to load maintenance queue.");
        }
    } finally {
        state.queueInFlight = false;
    }
}

async function refreshActiveTicketViews() {
    if (state.activeView === "viewMyWork") {
        await loadMyWork({ silent: true });
    } else if (state.activeView === "viewReopened") {
        await loadReopenedWork({ silent: true });
    } else {
        await loadQueue({ silent: true });
    }
}

function syncReadyToClaim(items) {
    state.readyToClaim = items || [];
    state.readyToClaim.forEach((item) => {
        if (!state.notifiedClaimIds.has(item.id)) {
            state.notifiedClaimIds.add(item.id);
            showToast(`${item.request_code} (${item.item_name}) is ready to be claimed from Supply Office.`, "success");
        }
    });
}

function syncDeclinedRequests(items) {
    (items || []).forEach((item) => {
        if (!state.notifiedDeclinedIds.has(item.id)) {
            state.notifiedDeclinedIds.add(item.id);
            const noteText = item.supply_remarks ? ` Note: ${item.supply_remarks}` : "";
            showToast(
                `${item.request_code} (${item.item_name}) was declined by Supply Office.${noteText} You can submit a new request.`,
                "error"
            );
        }
    });
}

async function handleConfirmPartsClaim(requestId, btnEl, { reopenTicketId = null, buttonLabel = "Claimed" } = {}) {
    setButtonLoading(btnEl, true, buttonLabel);
    try {
        const updated = await maintenanceService.confirmPartsClaim(state.session.accessToken, requestId);
        showToast("Claim confirmed! Work has automatically resumed.", "success");
        emitLiveSync("tickets");
        await refreshActiveTicketViews();

        const modalEl = document.getElementById("maintTicketModal");
        const targetTicketId = reopenTicketId || (state.activeTicket?.id === updated.ticket_id && modalEl?.classList.contains("show") ? updated.ticket_id : null);
        if (targetTicketId) {
            const fresh = await maintenanceService.getTicketDetail(state.session.accessToken, targetTicketId);
            populateTicketModal(fresh);
        }
    } catch (err) {
        if (reopenTicketId) {
            showFeedback("mtActionFeedback", err.message || "Unable to confirm claim.", "error");
        } else {
            showToast(err.message || "Unable to confirm claim.", "error");
        }
    } finally {
        setButtonLoading(btnEl, false, buttonLabel);
    }
}

async function handleClaim(ticketId, btnEl, { keepModalOpen = false } = {}) {
    const existing = state.queueTickets.find((t) => t.id === ticketId) || state.activeTicket;
    setButtonLoading(btnEl, true, "Claim");
    try {
        const updated = await maintenanceService.claimTicket(state.session.accessToken, ticketId);
        applyTicketToQueue(updated, {
            oldStatus: existing?.status || "pending",
            wasClaimable: Boolean(existing?.can_claim ?? true),
        });
        if (keepModalOpen) {
            populateTicketModal(updated);
        }
        showToast(`Claimed ${updated.ticket_code} — now In Progress.`, "success");
        emitLiveSync("tickets");
        loadQueue({ silent: true });
    } catch (err) {
        if (err.status === 409) {
            showToast(err.message || "Ticket was already claimed by another technician.", "error");
            emitLiveSync("tickets");
            await loadQueue({ silent: true });
            if (keepModalOpen) {
                bootstrap.Modal.getOrCreateInstance(document.getElementById("maintTicketModal")).hide();
            }
        } else if (keepModalOpen) {
            showFeedback("mtActionFeedback", err.message || "Unable to claim ticket.", "error");
        } else {
            showToast(err.message || "Unable to claim ticket.", "error");
        }
    } finally {
        setButtonLoading(btnEl, false, "Claim");
    }
}

function clearProofFile() {
    state.selectedProofFile = null;
    if (state.proofPreviewUrl) {
        URL.revokeObjectURL(state.proofPreviewUrl);
        state.proofPreviewUrl = null;
    }
    const input = document.getElementById("mtProofPhoto");
    const img = document.getElementById("mtProofPreviewImg");
    const wrap = document.getElementById("mtProofPreviewWrap");
    if (input) input.value = "";
    if (img) img.removeAttribute("src");
    if (wrap) wrap.hidden = true;
}

function openPhotoLightbox(url, caption) {
    const safeUrl = safeMediaUrl(url);
    if (!safeUrl) return;
    document.getElementById("lightboxTitle").textContent = caption || "Photo Evidence";
    document.getElementById("lightboxImg").src = safeUrl;
    bootstrap.Modal.getOrCreateInstance(document.getElementById("photoLightboxModal")).show();
}

function populateTicketModal(detail) {
    state.activeTicket = detail;
    hideFeedback("mtActionFeedback");

    document.getElementById("mtCode").textContent = detail.ticket_code;
    const statusWrap = document.getElementById("mtStatusWrap");
    statusWrap.innerHTML = "";
    statusWrap.appendChild(makeStatusBadge(detail.status, detail.is_reopened));
    if (detail.procurement_label) {
        const procPill = document.createElement("span");
        const isDeclined = detail.procurement_status === "supply_rejected" || detail.procurement_status === "budget_rejected";
        procPill.className = isDeclined
            ? "badge rounded-pill text-bg-danger ms-1"
            : "badge rounded-pill text-bg-light border text-secondary ms-1";
        procPill.textContent = detail.procurement_label;
        statusWrap.appendChild(procPill);
    }

    document.getElementById("mtAsset").textContent = detail.asset;
    document.getElementById("mtCategory").textContent = detail.category_name;
    document.getElementById("mtReporter").textContent = detail.reporter_school_id
        ? `${detail.reporter_name} (${detail.reporter_school_id})`
        : detail.reporter_name;
    document.getElementById("mtBuilding").textContent = detail.building;
    document.getElementById("mtRoom").textContent = detail.room;
    document.getElementById("mtAssignee").textContent = detail.assigned_to_name || "Unclaimed";
    document.getElementById("mtCreatedAt").textContent = formatDateTime(detail.created_at);

    const reopenBox = document.getElementById("mtReopenBox");
    if (reopenBox) {
        if (detail.is_reopened && detail.reopen_reason) {
            document.getElementById("mtReopenReason").textContent = detail.reopen_reason;
            document.getElementById("mtReopenedAt").textContent = detail.reopened_at
                ? formatDateTime(detail.reopened_at)
                : "";
            reopenBox.hidden = false;
        } else {
            reopenBox.hidden = true;
        }
    }

    document.getElementById("mtDescription").textContent = detail.description;

    const photoWrap = document.getElementById("mtPhotoWrap");
    const photoImg = document.getElementById("mtPhotoImg");
    const safePhotoUrl = safeMediaUrl(detail.photo_url);
    if (safePhotoUrl) {
        photoImg.src = safePhotoUrl;
        photoImg.onclick = () => openPhotoLightbox(safePhotoUrl, `${detail.ticket_code} — Damage Photo`);
        photoWrap.hidden = false;
    } else {
        photoImg.removeAttribute("src");
        photoWrap.hidden = true;
    }

    const resWrap = document.getElementById("mtResolutionWrap");
    const safeResPhotoUrl = safeMediaUrl(detail.resolution_photo_url);
    if (detail.resolution_notes || safeResPhotoUrl) {
        document.getElementById("mtResolutionNotes").textContent =
            detail.resolution_notes || "Resolved by maintenance personnel.";
        const resImg = document.getElementById("mtResPhotoImg");
        if (safeResPhotoUrl) {
            resImg.src = safeResPhotoUrl;
            resImg.onclick = () => openPhotoLightbox(safeResPhotoUrl, `${detail.ticket_code} — After-Repair Proof`);
            resImg.hidden = false;
        } else {
            resImg.removeAttribute("src");
            resImg.hidden = true;
        }
        resWrap.hidden = false;
    } else {
        resWrap.hidden = true;
    }

    renderProcurementRequests(detail.parts_requests || []);

    // Timeline
    const timelineEl = document.getElementById("mtTimeline");
    timelineEl.innerHTML = "";
    (detail.updates || []).forEach((u) => {
        const li = document.createElement("li");
        li.className = "timeline-item";
        const dot = document.createElement("span");
        dot.className = "timeline-dot";
        const head = document.createElement("div");
        head.className = "fw-semibold small";
        head.textContent = `${STATUS_LABELS[u.new_status] || u.new_status} · ${formatDateTime(u.created_at)}`;
        const remark = document.createElement("div");
        remark.className = "text-muted small";
        remark.textContent = u.remarks || "";
        li.append(dot, head, remark);
        timelineEl.appendChild(li);
    });

    // Context-aware technician action panels
    const claimBox = document.getElementById("mtClaimBox");
    const workBox = document.getElementById("mtWorkBox");
    claimBox.hidden = !detail.can_claim;
    if (detail.can_claim) {
        const isPreAssigned = Boolean(detail.assigned_to && detail.is_claimed_by_me);
        const headingEl = document.getElementById("mtClaimHeading");
        const descEl = document.getElementById("mtClaimDesc");
        const btnEl = document.getElementById("btnModalClaimTicket");
        if (headingEl) {
            headingEl.innerHTML = isPreAssigned
                ? `<i class="bi bi-person-check-fill me-1"></i> Assigned to You — Acknowledge Ticket`
                : `<i class="bi bi-hand-index-thumb me-1"></i> Available to Claim`;
        }
        if (descEl) {
            descEl.innerHTML = isPreAssigned
                ? `This report was automatically assigned to you. Acknowledge it to move the status to <strong>In Progress</strong>.`
                : `First technician to claim this ticket becomes the assignee and updates the status to <strong>In Progress</strong>.`;
        }
        if (btnEl) {
            btnEl.innerHTML = isPreAssigned
                ? `<i class="bi bi-check2-circle"></i> Acknowledge &amp; Start Work`
                : `<i class="bi bi-check2-circle"></i> Claim Ticket &amp; Start Work`;
        }
    }

    const canUpdateWork = detail.is_claimed_by_me && ["in_progress", "on_hold"].includes(detail.status);
    workBox.hidden = !canUpdateWork;

    if (canUpdateWork) {
        const isOnHold = detail.status === "on_hold";
        document.getElementById("mtOnHoldResumeWrap").hidden = !isOnHold;
        const holdReasonEl = document.getElementById("mtHoldReasonText");
        if (holdReasonEl) {
            if (isOnHold) {
                const latestHold = [...(detail.updates || [])]
                    .reverse()
                    .find((u) => u.new_status === "on_hold" && (u.remarks || "").trim());
                const rawHold = (latestHold?.remarks || "").trim();
                holdReasonEl.textContent = rawHold.replace(/^Put On Hold:\s*/i, "") || "No hold reason recorded.";
            } else {
                holdReasonEl.textContent = "—";
            }
        }
        document.getElementById("tabItemResolve").hidden = isOnHold;
        document.getElementById("tabItemHold").hidden = isOnHold;
        document.getElementById("tabItemParts").hidden = false;
        const submitResolveBtn = document.getElementById("btnSubmitResolve");
        if (submitResolveBtn) {
            submitResolveBtn.innerHTML = isOnHold
                ? `<i class="bi bi-check2-all"></i> Resume &amp; Mark Resolved`
                : `<i class="bi bi-check2-all"></i> Submit Repair &amp; Mark Resolved`;
        }
        document.getElementById("mtResolutionInput").value = "";
        document.getElementById("mtHoldRemarks").value = "";
        document.getElementById("mtPartItemName").value = "";
        document.getElementById("mtPartQuantity").value = "1";
        document.getElementById("mtPartJustification").value = "";
        clearProofFile();
        showActionTab("resolve");
    }
}

const PROCUREMENT_LABELS = {
    pending_supply: "Pending Supply Review",
    issued: "Ready to Claim",
    claimed: "Claimed by Maintenance",
    awaiting_budget: "Awaiting Budget Approval",
    budget_approved: "Budget Approved (Awaiting Order)",
    ordered: "Ordered (Awaiting Delivery)",
    arrived: "Arrived at Supply Office",
    supply_rejected: "Declined by Supply",
    budget_rejected: "Budget Declined",
    cancelled: "Cancelled",
};

function renderProcurementRequests(requests) {
    const wrap = document.getElementById("mtProcurementWrap");
    const list = document.getElementById("mtProcurementList");
    if (!wrap || !list) return;
    list.innerHTML = "";

    if (!requests.length) {
        wrap.hidden = true;
        return;
    }

    requests.forEach((req) => {
        const item = document.createElement("div");
        item.className = "p-2 bg-white rounded border small";

        const top = document.createElement("div");
        top.className = "d-flex flex-wrap justify-content-between align-items-center gap-1 mb-1";

        const title = document.createElement("span");
        title.className = "fw-semibold text-dark";
        const typeLabel = req.request_type === "asset_replacement" ? "Replacement" : "Part";
        title.textContent = `${req.request_code} · ${req.item_name} (×${req.quantity}) · ${typeLabel}`;

        const badge = document.createElement("span");
        const isDeclined = req.status === "budget_rejected" || req.status === "supply_rejected";
        const isReady = req.status === "issued" || req.status === "claimed" || req.status === "arrived";
        badge.className = `badge rounded-pill ${
            isDeclined ? "text-bg-danger" : isReady ? "text-bg-success" : "text-bg-warning"
        }`;
        badge.textContent = PROCUREMENT_LABELS[req.status] || req.status;

        top.append(title, badge);
        item.appendChild(top);

        const notes = [];
        if (req.po_reference) notes.push(`PO: ${req.po_reference}`);
        if (req.supply_remarks) notes.push(`Supply: ${req.supply_remarks}`);
        if (req.budget_remarks) notes.push(`Budget: ${req.budget_remarks}`);
        if (req.status === "claimed" && req.claimed_at) {
            notes.push(`Claimed ${formatDateTime(req.claimed_at)}`);
        }
        if (notes.length) {
            const sub = document.createElement("div");
            sub.className = req.status === "supply_rejected" ? "text-danger-emphasis" : "text-muted";
            sub.textContent = notes.join(" · ");
            item.appendChild(sub);
        }
        if (
            req.status === "supply_rejected" &&
            state.activeTicket?.is_claimed_by_me &&
            ["in_progress", "on_hold"].includes(state.activeTicket?.status)
        ) {
            const actionRow = document.createElement("div");
            actionRow.className = "mt-2 pt-2 border-top d-flex flex-wrap align-items-center justify-content-between gap-2";

            const hint = document.createElement("span");
            hint.className = "text-danger-emphasis fw-semibold";
            hint.textContent = "Declined by Supply Office — you can submit a revised request:";

            const retryBtn = document.createElement("button");
            retryBtn.type = "button";
            retryBtn.className = "btn btn-outline-primary btn-sm fw-semibold";
            retryBtn.innerHTML = `<i class="bi bi-arrow-repeat me-1"></i> Request Again`;
            retryBtn.addEventListener("click", () => {
                showActionTab("parts");
                const nameEl = document.getElementById("mtPartItemName");
                nameEl?.scrollIntoView({ behavior: "smooth", block: "center" });
                nameEl?.focus();
            });

            actionRow.append(hint, retryBtn);
            item.appendChild(actionRow);
        }
        if (req.status === "issued" && state.activeTicket?.is_claimed_by_me) {
            const actionRow = document.createElement("div");
            actionRow.className = "mt-2 pt-2 border-top d-flex flex-wrap align-items-center justify-content-between gap-2";

            const hint = document.createElement("span");
            hint.className = "text-success-emphasis fw-semibold";
            hint.textContent = "Ready at Supply Office — confirm after pickup to resume work:";

            const confirmBtn = document.createElement("button");
            confirmBtn.type = "button";
            confirmBtn.className = "btn btn-success btn-sm fw-semibold";
            confirmBtn.innerHTML = `<i class="bi bi-check2-circle me-1"></i> Confirm Claim &amp; Resume Work`;
            confirmBtn.addEventListener("click", () =>
                handleConfirmPartsClaim(req.id, confirmBtn, {
                    reopenTicketId: state.activeTicket.id,
                    buttonLabel: "Confirm Claim & Resume Work",
                })
            );

            actionRow.append(hint, confirmBtn);
            item.appendChild(actionRow);
        }
        list.appendChild(item);
    });
    wrap.hidden = false;
}

async function ensureSupplyCatalogLoaded() {
    if (state.supplyCatalog) {
        populatePartsSelectors();
        return;
    }
    try {
        state.supplyCatalog = await maintenanceService.getSupplyCatalog(state.session.accessToken);
        populatePartsSelectors();
    } catch (err) {
        showFeedback("mtActionFeedback", err.message || "Unable to load supply catalog.", "error");
    }
}

function populatePartsSelectors() {
    const catalog = state.supplyCatalog;
    if (!catalog) return;

    const deptSelect = document.getElementById("mtPartDepartment");
    if (deptSelect && deptSelect.options.length <= 1) {
        (catalog.departments || []).forEach((dept) => {
            const opt = document.createElement("option");
            opt.value = String(dept.id);
            opt.textContent = `${dept.code} — ${dept.name}`;
            deptSelect.appendChild(opt);
        });
    }
}

function showActionTab(mode) {
    const resolveBtn = document.getElementById("tabBtnResolve");
    const holdBtn = document.getElementById("tabBtnHold");
    const partsBtn = document.getElementById("tabBtnParts");
    const panelResolve = document.getElementById("panelResolve");
    const panelHold = document.getElementById("panelHold");
    const panelParts = document.getElementById("panelParts");

    const isResolve = mode === "resolve";
    const isHold = mode === "hold";
    const isParts = mode === "parts";
    resolveBtn?.classList.toggle("active", isResolve);
    holdBtn?.classList.toggle("active", isHold);
    partsBtn?.classList.toggle("active", isParts);
    if (panelResolve) panelResolve.hidden = !isResolve;
    if (panelHold) panelHold.hidden = !isHold;
    if (panelParts) panelParts.hidden = !isParts;
    if (isParts) {
        ensureSupplyCatalogLoaded();
    }
}

async function openTicketModal(ticketId) {
    const modalEl = document.getElementById("maintTicketModal");
    if (!modalEl) return;

    const cached =
        state.queueTickets.find((t) => t.id === ticketId)
        || state.myWorkTickets.find((t) => t.id === ticketId)
        || state.reopenedTickets.find((t) => t.id === ticketId);
    document.getElementById("mtCode").textContent = cached?.ticket_code || "Ticket";
    document.getElementById("mtStatusWrap").innerHTML = "";
    if (cached?.status) {
        document.getElementById("mtStatusWrap").appendChild(makeStatusBadge(cached.status, cached.is_reopened));
    }

    document.getElementById("mtLoading").hidden = false;
    document.getElementById("mtBody").hidden = true;
    hideFeedback("mtActionFeedback");
    bootstrap.Modal.getOrCreateInstance(modalEl).show();

    try {
        const detail = await maintenanceService.getTicketDetail(state.session.accessToken, ticketId);
        populateTicketModal(detail);
        document.getElementById("mtLoading").hidden = true;
        document.getElementById("mtBody").hidden = false;
    } catch (err) {
        document.getElementById("mtLoading").hidden = true;
        showFeedback("mtActionFeedback", err.message || "Unable to load ticket details.", "error");
    }
}

function initModalHandlers() {
    document.getElementById("tabBtnResolve")?.addEventListener("click", () => showActionTab("resolve"));
    document.getElementById("tabBtnHold")?.addEventListener("click", () => showActionTab("hold"));
    document.getElementById("tabBtnParts")?.addEventListener("click", () => showActionTab("parts"));
    document.getElementById("btnCancelPartsTab")?.addEventListener("click", () => showActionTab("resolve"));

    document.getElementById("btnSubmitPartsRequest")?.addEventListener("click", async function () {
        if (!state.activeTicket) return;
        hideFeedback("mtActionFeedback");
        const prevStatus = state.activeTicket.status;
        const requestType = document.getElementById("mtPartType").value;
        const itemName = document.getElementById("mtPartItemName").value.trim();
        const quantity = Number.parseInt(document.getElementById("mtPartQuantity").value, 10);
        const departmentVal = document.getElementById("mtPartDepartment").value;
        const justification = document.getElementById("mtPartJustification").value.trim();

        if (itemName.length < 2) {
            showFeedback("mtActionFeedback", "Please enter the part or replacement item name.", "error");
            return;
        }
        if (!Number.isInteger(quantity) || quantity < 1) {
            showFeedback("mtActionFeedback", "Quantity must be at least 1.", "error");
            return;
        }
        if (justification.length < 5) {
            showFeedback("mtActionFeedback", "Please explain why this item is needed (min 5 characters).", "error");
            return;
        }

        const payload = {
            request_type: requestType,
            item_name: itemName,
            quantity,
            justification,
            spare_part_id: null,
            asset_id: null,
            department_id: departmentVal ? Number.parseInt(departmentVal, 10) : null,
        };

        setButtonLoading(this, true, "Submit Supply Request");
        try {
            await maintenanceService.createPartsRequest(
                state.session.accessToken,
                state.activeTicket.id,
                payload
            );
            const detail = await maintenanceService.getTicketDetail(
                state.session.accessToken,
                state.activeTicket.id
            );
            populateTicketModal(detail);
            applyTicketToQueue(detail, { oldStatus: prevStatus });
            showToast(`${detail.ticket_code} supply request sent — ticket placed On Hold.`, "success");
            emitLiveSync("tickets");
            loadQueue({ silent: true });
        } catch (err) {
            showFeedback("mtActionFeedback", err.message || "Unable to submit supply request.", "error");
        } finally {
            setButtonLoading(this, false, "Submit Supply Request");
        }
    });

    const proofInput = document.getElementById("mtProofPhoto");
    proofInput?.addEventListener("change", () => {
        const file = proofInput.files?.[0];
        if (!file) return;
        if (!ALLOWED_MIME.has(file.type)) {
            clearProofFile();
            showFeedback("mtActionFeedback", "After-repair photo must be JPEG, PNG, or WebP.", "error");
            return;
        }
        if (file.size > MAX_IMAGE_BYTES) {
            clearProofFile();
            showFeedback("mtActionFeedback", "Photo size must not exceed 5 MB.", "error");
            return;
        }
        hideFeedback("mtActionFeedback");
        state.selectedProofFile = file;
        if (state.proofPreviewUrl) {
            URL.revokeObjectURL(state.proofPreviewUrl);
        }
        state.proofPreviewUrl = URL.createObjectURL(file);
        document.getElementById("mtProofPreviewImg").src = state.proofPreviewUrl;
        document.getElementById("mtProofPreviewWrap").hidden = false;
    });

    document.getElementById("btnRemoveProofPhoto")?.addEventListener("click", clearProofFile);

    document.getElementById("btnModalClaimTicket")?.addEventListener("click", async function () {
        if (!state.activeTicket) return;
        await handleClaim(state.activeTicket.id, this, { keepModalOpen: true });
    });

    document.getElementById("btnResumeWork")?.addEventListener("click", async function () {
        if (!state.activeTicket) return;
        const prevStatus = state.activeTicket.status;
        const fd = new FormData();
        fd.append("status", "in_progress");

        setButtonLoading(this, true, "Resume In Progress");
        try {
            const updated = await maintenanceService.updateTicketStatus(
                state.session.accessToken,
                state.activeTicket.id,
                fd
            );
            populateTicketModal(updated);
            applyTicketToQueue(updated, { oldStatus: prevStatus });
            showToast(`${updated.ticket_code} resumed as In Progress.`, "success");
            emitLiveSync("tickets");
            loadQueue({ silent: true });
        } catch (err) {
            showFeedback("mtActionFeedback", err.message || "Unable to resume work.", "error");
        } finally {
            setButtonLoading(this, false, "Resume In Progress");
        }
    });

    document.getElementById("btnSubmitHold")?.addEventListener("click", async function () {
        if (!state.activeTicket) return;
        const prevStatus = state.activeTicket.status;
        const remarks = document.getElementById("mtHoldRemarks").value.trim();
        if (remarks.length < 5) {
            showFeedback("mtActionFeedback", "Please provide a brief hold reason (at least 5 characters).", "error");
            return;
        }

        const fd = new FormData();
        fd.append("status", "on_hold");
        fd.append("remarks", remarks);

        setButtonLoading(this, true, "Confirm On Hold");
        try {
            const updated = await maintenanceService.updateTicketStatus(
                state.session.accessToken,
                state.activeTicket.id,
                fd
            );
            populateTicketModal(updated);
            applyTicketToQueue(updated, { oldStatus: prevStatus });
            showToast(`${updated.ticket_code} placed On Hold.`, "info");
            emitLiveSync("tickets");
            loadQueue({ silent: true });
        } catch (err) {
            showFeedback("mtActionFeedback", err.message || "Unable to place ticket on hold.", "error");
        } finally {
            setButtonLoading(this, false, "Confirm On Hold");
        }
    });

    document.getElementById("btnSubmitResolve")?.addEventListener("click", async function () {
        if (!state.activeTicket) return;
        const prevStatus = state.activeTicket.status;
        const notes = document.getElementById("mtResolutionInput").value.trim();
        if (notes.length < 5 || notes.length > 1000) {
            showFeedback("mtActionFeedback", "Please enter resolution notes (5 to 1000 characters).", "error");
            return;
        }
        if (!state.selectedProofFile) {
            showFeedback("mtActionFeedback", "Please attach an after-repair proof photo before resolving this ticket.", "error");
            return;
        }

        const isOnHold = state.activeTicket.status === "on_hold";
        const resolveLabel = isOnHold ? "Resume & Mark Resolved" : "Submit Repair & Mark Resolved";

        setButtonLoading(this, true, resolveLabel);
        try {
            const fd = new FormData();
            fd.append("status", "resolved");
            fd.append("resolution_notes", notes);
            if (state.selectedProofFile) {
                const compressed = await compressImageFile(state.selectedProofFile);
                fd.append("resolution_photo", compressed);
            }
            const updated = await maintenanceService.updateTicketStatus(
                state.session.accessToken,
                state.activeTicket.id,
                fd
            );
            applyTicketToQueue(updated, { oldStatus: prevStatus });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("maintTicketModal")).hide();
            showToast(
                isOnHold
                    ? `${updated.ticket_code} resumed & marked Resolved!`
                    : `${updated.ticket_code} marked Resolved!`,
                "success"
            );
            emitLiveSync("tickets");
            loadQueue({ silent: true });
        } catch (err) {
            showFeedback("mtActionFeedback", err.message || "Unable to mark ticket resolved.", "error");
        } finally {
            setButtonLoading(this, false, resolveLabel);
        }
    });
}

function initControls() {
    const appEl = document.querySelector(".dashboard-app");
    document.getElementById("sidebarBrandToggle")?.addEventListener("click", () => {
        appEl?.classList.toggle("sidebar-expanded");
    });

    // Desktop sidebar view switches
    document.querySelectorAll("[data-view-target]").forEach((link) => {
        link.addEventListener("click", (e) => {
            e.preventDefault();
            switchView(link.getAttribute("data-view-target"));
        });
    });

    // Mobile bottom bar switches
    document.querySelectorAll("[data-mobile-view]").forEach((tab) => {
        tab.addEventListener("click", (e) => {
            e.preventDefault();
            switchView(tab.getAttribute("data-mobile-view"));
        });
    });

    // Scope pills
    document.querySelectorAll(".scope-pill").forEach((pill) => {
        pill.addEventListener("click", () => {
            state.scope = pill.getAttribute("data-scope") || "all";
            syncScopePills();
            loadQueue();
        });
    });

    // Status filter
    document.getElementById("statusFilterSelect")?.addEventListener("change", (e) => {
        state.statusFilter = e.target.value || "all";
        loadQueue();
    });

    // Debounced search
    let searchTimer = null;
    document.getElementById("queueSearchInput")?.addEventListener("input", (e) => {
        clearTimeout(searchTimer);
        state.searchQuery = e.target.value;
        searchTimer = setTimeout(() => loadQueue(), 300);
    });

    // Dedicated My Claimed Work view filters & search
    document.querySelectorAll(".mywork-filter-pill").forEach((pill) => {
        pill.addEventListener("click", () => {
            document.querySelectorAll(".mywork-filter-pill").forEach((p) => p.classList.remove("active"));
            pill.classList.add("active");
            state.myWorkStatusFilter = pill.getAttribute("data-mywork-status") || "all";
            loadMyWork();
        });
    });

    let myWorkSearchTimer = null;
    document.getElementById("myWorkSearchInput")?.addEventListener("input", (e) => {
        clearTimeout(myWorkSearchTimer);
        state.myWorkSearch = e.target.value;
        myWorkSearchTimer = setTimeout(() => loadMyWork(), 300);
    });

    // Dedicated Reopened Work view filters & search
    document.querySelectorAll(".reopened-filter-pill").forEach((pill) => {
        pill.addEventListener("click", () => {
            document.querySelectorAll(".reopened-filter-pill").forEach((p) => p.classList.remove("active"));
            pill.classList.add("active");
            state.reopenedFilter = pill.getAttribute("data-reopen-status") || "active";
            loadReopenedWork();
        });
    });

    let reopenedSearchTimer = null;
    document.getElementById("reopenedSearchInput")?.addEventListener("input", (e) => {
        clearTimeout(reopenedSearchTimer);
        state.reopenedSearch = e.target.value;
        reopenedSearchTimer = setTimeout(() => loadReopenedWork(), 300);
    });

    // Contact & Alert Channel Profile Update
    document.getElementById("profileContactForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("profileContactFeedback");
        const phone = document.getElementById("maintPhoneInput").value.trim() || null;
        const department = document.getElementById("maintDepartmentInput").value.trim() || null;
        const btn = document.getElementById("btnSaveProfileContact");

        setButtonLoading(btn, true, "Save Contact Details");
        try {
            const updatedProfile = await maintenanceService.updateProfile(state.session.accessToken, {
                phoneNumber: phone,
                department,
            });
            state.session.profile = updatedProfile;
            updatePortalProfile("maintenance", updatedProfile);
            renderProfileUi(updatedProfile);
            showFeedback("profileContactFeedback", "Contact & alert settings updated.", "success");
            showToast("Profile updated.", "success");
        } catch (err) {
            showFeedback("profileContactFeedback", err.message || "Failed to update contact details.", "error");
        } finally {
            setButtonLoading(btn, false, "Save Contact Details");
        }
    });

    // Profile -> Change Password via expiring Gmail reset link
    document.getElementById("btnRequestPasswordReset")?.addEventListener("click", async function () {
        hideFeedback("profilePasswordFeedback");
        setButtonLoading(this, true, "Send Reset Link to Gmail");
        try {
            const res = await authService.requestProfilePasswordReset(state.session.accessToken);
            showFeedback("profilePasswordFeedback", res.message, "success");
            showToast(res.message, "success");
        } catch (err) {
            showFeedback("profilePasswordFeedback", err.message || "Failed to send reset link.", "error");
        } finally {
            setButtonLoading(this, false, "Send Reset Link to Gmail");
        }
    });

    // Sign out
    const handleLogout = async (e) => {
        e.preventDefault();
        await authService.logout(state.session.accessToken, "maintenance");
        clearPortalSession("maintenance");
        broadcastPortalLogout("maintenance", "logout");
        window.location.href = "login.html";
    };
    document.getElementById("navLogout")?.addEventListener("click", handleLogout);
    document.getElementById("mobileLogoutBtn")?.addEventListener("click", handleLogout);
}

document.addEventListener("DOMContentLoaded", async () => {
    const session = requirePortalSession("maintenance", "login.html");
    if (!session) return;
    state.session = session;

    renderProfileUi(session.profile);
    initControls();
    initModalHandlers();

    const verifyProfilePromise = authService
        .getMe(session.accessToken)
        .then((fresh) => {
            updatePortalProfile("maintenance", fresh);
            state.session.profile = fresh;
            renderProfileUi(fresh);
            return true;
        })
        .catch((err) => {
            if (err?.code === "SESSION_EXPIRED") return false;
            expirePortalSession("maintenance", { broadcast: true, loginPath: "login.html" });
            return false;
        });

    await Promise.all([verifyProfilePromise, loadQueue()]);

    const syncLive = () => {
        if (document.visibilityState !== "visible") return;
        if (state.activeView === "viewQueue") {
            loadQueue({ silent: true });
        } else if (state.activeView === "viewMyWork") {
            loadMyWork({ silent: true });
        } else if (state.activeView === "viewReopened") {
            loadReopenedWork({ silent: true });
        }
    };
    document.addEventListener("visibilitychange", syncLive);
    window.addEventListener("focus", syncLive);
    onLiveSync(() => {
        if (state.activeView === "viewQueue") loadQueue({ silent: true });
        else if (state.activeView === "viewMyWork") loadMyWork({ silent: true });
        else if (state.activeView === "viewReopened") loadReopenedWork({ silent: true });
    });
    setInterval(syncLive, 6000);
});
