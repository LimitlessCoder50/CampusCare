/**
 * CampusCare V1 — Maintenance Personnel Dashboard Controller (Phase 4)
 */

import {
    broadcastPortalLogout,
    clearPortalSession,
    expirePortalSession,
    requirePortalSession,
    updatePortalProfile,
} from "../core/session.js?v=20261202c";
import {
    compressImageFile,
    emitLiveSync,
    formatDisplayName,
    getInitials,
    hideFeedback,
    onLiveSync,
    renderListSkeleton,
    renderStatSkeletons,
    safeMediaUrl,
    setButtonLoading,
    showFeedback,
    showToast,
} from "../core/ui.js?v=20261202n";
import { authService } from "../services/auth.service.js?v=20261202c";
import { maintenanceService } from "../services/maintenance.service.js?v=20261202k";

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
    searchQuery: "",
    myWorkStatusFilter: "all",
    myWorkSearch: "",
    alertFilter: "all",
    queueTickets: [],
    myWorkTickets: [],
    alerts: [],
    readAlertIds: new Set(),
    lastStats: {
        available_queue: 0,
        my_in_progress: 0,
        my_on_hold: 0,
        my_resolved: 0,
        reopened_count: 0,
    },
    queueInFlight: false,
    myWorkInFlight: false,
    alertsInFlight: false,
    activeTicket: null,
    selectedProofFile: null,
    proofPreviewUrl: null,
    supplyCatalog: null,
    readyToClaim: [],
    notifiedClaimIds: new Set(),
    notifiedDeclinedIds: new Set(),
    knownQueueTicketIds: new Set(),
    queueBaselineReady: false,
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
    const profileSpecsEl = document.getElementById("profileSpecialties");
    if (profileSpecsEl) {
        profileSpecsEl.innerHTML = "";
        if (specs.length) {
            specs.forEach((s) => {
                const badge = document.createElement("span");
                badge.className = "specialty-badge";
                badge.innerHTML = `<i class="bi bi-wrench"></i>`;
                badge.appendChild(document.createTextNode(` ${s.name}`));
                profileSpecsEl.appendChild(badge);
            });
        } else {
            const empty = document.createElement("span");
            empty.className = "text-muted small";
            empty.textContent = "None assigned";
            profileSpecsEl.appendChild(empty);
        }
    }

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
    } else if (viewId === "viewAlerts") {
        loadAlerts();
    }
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

    const queueCount = state.lastStats.available_queue;
    const queueBadgeText = queueCount > 99 ? "99+" : String(queueCount);
    ["sidebarQueueBadge", "mobileQueueBadge"].forEach((id) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.textContent = queueBadgeText;
        el.hidden = queueCount <= 0;
    });

    const myActiveTotal = state.lastStats.my_in_progress + state.lastStats.my_on_hold;
    const myHeaderChip = document.getElementById("myWorkHeaderCount");
    if (myHeaderChip) {
        myHeaderChip.textContent = `${myActiveTotal} active`;
        myHeaderChip.classList.toggle("has-active", myActiveTotal > 0);
    }
    const myWorkBadgeText = myActiveTotal > 99 ? "99+" : String(myActiveTotal);
    ["sidebarMyWorkBadge", "mobileMyWorkBadge"].forEach((id) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.textContent = myWorkBadgeText;
        el.hidden = myActiveTotal <= 0;
    });
}

function renderQueueRows(tickets) {
    const listEl = document.getElementById("queueTicketsList");
    const countEl = document.getElementById("queueShowingCount");
    if (!listEl || !countEl) return;

    listEl.innerHTML = "";
    if (!tickets.length) {
        const msg = state.isAvailable === false
            ? "You are currently Off Duty. New queued tickets will appear here once you are back On Duty."
            : state.searchQuery.trim()
                ? "No unclaimed or unacknowledged tickets match your search."
                : "No unclaimed or unacknowledged tickets in your assigned specialties right now.";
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
    if (!silent) {
        renderListSkeleton(listEl, { rows: 4, variant: "row" });
    }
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

function readAlertsStorageKey() {
    const uid = state.session?.profile?.id || "anon";
    return `cc_maint_read_alerts_${uid}`;
}

function loadReadAlertIds() {
    try {
        const raw = localStorage.getItem(readAlertsStorageKey());
        const arr = raw ? JSON.parse(raw) : [];
        state.readAlertIds = new Set(Array.isArray(arr) ? arr.map(String) : []);
    } catch (_) {
        state.readAlertIds = new Set();
    }
}

function saveReadAlertIds() {
    try {
        const latest = Array.from(state.readAlertIds).slice(-300);
        localStorage.setItem(readAlertsStorageKey(), JSON.stringify(latest));
    } catch (_) {
        // Ignore storage quota issues cleanly
    }
}

function updateAlertBadges() {
    const unreadCount = state.alerts.filter((a) => !state.readAlertIds.has(String(a.id))).length;
    const text = unreadCount > 99 ? "99+" : String(unreadCount);
    ["sidebarAlertsBadge", "mobileAlertsBadge"].forEach((id) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.hidden = unreadCount === 0;
        el.textContent = text;
    });
}

function markAlertRead(alertId) {
    const key = String(alertId);
    if (!state.readAlertIds.has(key)) {
        state.readAlertIds.add(key);
        saveReadAlertIds();
    }
    updateAlertBadges();
    renderAlerts();
}

function markAllAlertsRead() {
    state.alerts.forEach((a) => state.readAlertIds.add(String(a.id)));
    saveReadAlertIds();
    updateAlertBadges();
    renderAlerts();
    showToast("All alerts marked as read.", "success");
}

function alertVisualMeta(item) {
    if (item.category === "reopened") return { cls: "reopened", icon: "bi-arrow-counterclockwise" };
    if (item.category === "supply") return { cls: "supply", icon: "bi-box-seam" };
    if (item.category === "admin") return { cls: "admin", icon: "bi-shield-check" };
    return { cls: "ticket", icon: "bi-wrench-adjustable" };
}

function renderAlerts() {
    const listEl = document.getElementById("alertsList");
    const countEl = document.getElementById("alertsShowingCount");
    if (!listEl) return;

    let filtered = state.alerts;
    if (state.alertFilter === "unread") {
        filtered = state.alerts.filter((a) => !state.readAlertIds.has(String(a.id)));
    } else if (state.alertFilter === "action") {
        filtered = state.alerts.filter((a) => Boolean(a.action_required));
    }

    listEl.innerHTML = "";
    if (!filtered.length) {
        const empty = document.createElement("div");
        empty.className = "tickets-empty";
        empty.innerHTML = `<div class="tickets-empty-icon"><i class="bi bi-bell-slash"></i></div>`;
        const p = document.createElement("p");
        p.className = "text-muted small mb-0";
        p.textContent = state.alerts.length === 0
            ? "No notifications or alerts yet."
            : "No alerts match this filter.";
        empty.appendChild(p);
        listEl.appendChild(empty);
        if (countEl) countEl.textContent = "Showing 0 alerts";
        return;
    }

    filtered.forEach((item) => {
        const isUnread = !state.readAlertIds.has(String(item.id));
        const card = document.createElement("div");
        card.className = isUnread ? "alert-card unread" : "alert-card";
        card.setAttribute("role", "listitem");

        const meta = alertVisualMeta(item);
        const iconWrap = document.createElement("div");
        iconWrap.className = `alert-icon-circle ${meta.cls}`;
        iconWrap.innerHTML = `<i class="bi ${meta.icon}"></i>`;

        const body = document.createElement("div");
        body.className = "alert-card-body";

        const top = document.createElement("div");
        top.className = "alert-card-top";

        const titleWrap = document.createElement("div");
        titleWrap.className = "d-flex align-items-center gap-2 flex-wrap";
        const titleEl = document.createElement("span");
        titleEl.className = "alert-card-title";
        titleEl.textContent = item.title;
        titleWrap.appendChild(titleEl);

        if (item.action_required) {
            const pill = document.createElement("span");
            pill.className = "alert-action-pill";
            pill.textContent = item.action_label || "Action Needed";
            titleWrap.appendChild(pill);
        }

        const timeEl = document.createElement("span");
        timeEl.className = "alert-card-time";
        timeEl.textContent = formatDateTime(item.created_at);
        top.append(titleWrap, timeEl);

        const sub = document.createElement("div");
        sub.className = "small fw-semibold mb-1";
        sub.style.color = "var(--dash-maroon)";
        sub.textContent = `${item.ticket_code} — ${item.asset} (${item.building} · ${item.room})`;

        const msg = document.createElement("div");
        msg.className = "small text-muted";
        msg.textContent = item.message;

        body.append(top, sub, msg);
        card.append(iconWrap, body);

        if (isUnread) {
            const dot = document.createElement("span");
            dot.className = "alert-unread-dot";
            dot.setAttribute("title", "Unread");
            card.appendChild(dot);
        }

        card.addEventListener("click", () => {
            markAlertRead(item.id);
            openTicketModal(item.ticket_id);
        });

        listEl.appendChild(card);
    });

    if (countEl) {
        countEl.textContent = `Showing ${filtered.length} alert${filtered.length === 1 ? "" : "s"}`;
    }
}

async function loadAlerts({ silent = false } = {}) {
    if (state.alertsInFlight) return;
    state.alertsInFlight = true;
    if (!silent) {
        renderListSkeleton(document.getElementById("alertsList"), { rows: 4, variant: "alert" });
    }
    try {
        const items = await maintenanceService.listAlerts(state.session.accessToken, 50);
        state.alerts = Array.isArray(items) ? items : [];
        updateAlertBadges();
        renderAlerts();
    } catch (err) {
        if (!silent) {
            const listEl = document.getElementById("alertsList");
            if (listEl) renderEmptyQueue(listEl, err.message || "Unable to load alerts.");
        }
    } finally {
        state.alertsInFlight = false;
    }
}

function applyTicketToQueue(updated, { oldStatus = null, wasClaimable = false } = {}) {
    if (!updated?.id) return;
    const stats = { ...state.lastStats };
    if (oldStatus) {
        const wasMyReopened = Boolean(updated.is_reopened && updated.is_claimed_by_me && oldStatus === "pending");
        if (oldStatus === "pending" && wasClaimable && !wasMyReopened && stats.available_queue > 0) stats.available_queue -= 1;
        else if (oldStatus === "in_progress" && stats.my_in_progress > 0) stats.my_in_progress -= 1;
        else if (oldStatus === "on_hold" && stats.my_on_hold > 0) stats.my_on_hold -= 1;
        else if ((oldStatus === "resolved" || oldStatus === "closed") && stats.my_resolved > 0) stats.my_resolved -= 1;
    }
    const isMyReopenedPending = Boolean(updated.is_reopened && updated.is_claimed_by_me && updated.status === "pending");
    if (updated.status === "pending" && updated.can_claim && !isMyReopenedPending) stats.available_queue += 1;
    else if (updated.status === "in_progress") stats.my_in_progress += 1;
    else if (updated.status === "on_hold") stats.my_on_hold += 1;
    else if (updated.status === "resolved" || updated.status === "closed") stats.my_resolved += 1;
    renderQueueStats(stats);

    // Ticket Queue only displays unacknowledged/unclaimed tickets (excluding reopened tickets already in My Claimed Work)
    const staysInQueue = updated.status === "pending" && updated.can_claim && !isMyReopenedPending;
    if (staysInQueue) {
        const idx = state.queueTickets.findIndex((t) => t.id === updated.id);
        if (idx >= 0) {
            state.queueTickets[idx] = { ...state.queueTickets[idx], ...updated };
        } else {
            state.queueTickets.unshift(updated);
        }
    } else {
        state.queueTickets = state.queueTickets.filter((t) => t.id !== updated.id);
    }
    renderQueueRows(state.queueTickets);

    // My Claimed Work displays all claimed/acknowledged tickets plus reopened tickets assigned to me
    if (updated.is_claimed_by_me && (updated.status !== "pending" || updated.is_reopened)) {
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
}

function notifyNewPendingTickets(tickets) {
    const pendingItems = (tickets || []).filter((t) => t && t.status === "pending");
    if (!state.queueBaselineReady) {
        pendingItems.forEach((t) => state.knownQueueTicketIds.add(String(t.id)));
        state.queueBaselineReady = true;
        return;
    }
    pendingItems.forEach((t) => {
        const tid = String(t.id);
        if (state.knownQueueTicketIds.has(tid)) return;
        state.knownQueueTicketIds.add(tid);
        const location = [t.building, t.room].filter(Boolean).join(" · ");
        showToast(
            `${t.ticket_code}: ${t.asset}${location ? ` (${location})` : ""}`,
            "info",
            7000,
            t.is_reopened ? "Ticket Reopened" : "New Ticket Reported"
        );
    });
}

async function loadQueue({ silent = false } = {}) {
    if (state.queueInFlight) return;
    state.queueInFlight = true;
    const listEl = document.getElementById("queueTicketsList");
    if (!silent) {
        if (!state.queueTickets.length) {
            renderStatSkeletons(["statAvailable", "statInProgress", "statOnHold", "statResolved"]);
        }
        renderListSkeleton(listEl, { rows: 4, variant: "row" });
    }
    try {
        const res = await maintenanceService.getQueue(state.session.accessToken, {
            scope: "available",
            search: state.searchQuery,
        });

        state.isAvailable = res.is_available !== false;
        renderQueueStats(res.stats || {});
        renderSpecialtiesBar(res.specialties || []);
        syncReadyToClaim(res.ready_to_claim || []);
        syncDeclinedRequests(res.declined_requests || []);

        state.queueTickets = res.tickets || [];
        notifyNewPendingTickets(state.queueTickets);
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
        await Promise.all([loadMyWork({ silent: true }), loadAlerts({ silent: true })]);
    } else if (state.activeView === "viewAlerts") {
        await loadAlerts({ silent: true });
    } else {
        await Promise.all([loadQueue({ silent: true }), loadAlerts({ silent: true })]);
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
        emitLiveSync("tickets");
        await refreshActiveTicketViews();

        const modalEl = document.getElementById("maintTicketModal");
        const targetTicketId = reopenTicketId || (state.activeTicket?.id === updated.ticket_id && modalEl?.classList.contains("show") ? updated.ticket_id : null);
        let resumed = true;
        if (targetTicketId) {
            const fresh = await maintenanceService.getTicketDetail(state.session.accessToken, targetTicketId);
            populateTicketModal(fresh);
            resumed = fresh.status === "in_progress";
        }
        showToast(
            resumed
                ? "Claim confirmed! Work has automatically resumed."
                : "Claim confirmed! Waiting on remaining requested item(s) before resuming.",
            "success"
        );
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
    const existing =
        state.queueTickets.find((t) => t.id === ticketId)
        || state.myWorkTickets.find((t) => t.id === ticketId)
        || state.activeTicket;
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
        refreshActiveTicketViews();
    } catch (err) {
        if (err.status === 409) {
            showToast(err.message || "Ticket was already claimed by another technician.", "error");
            emitLiveSync("tickets");
            await refreshActiveTicketViews();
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
        resetPartRows();
        document.getElementById("mtPartJustification").value = "";
        clearProofFile();
        showActionTab("resolve");
    }
}

const MAX_BATCH_PART_ITEMS = 10;

function syncSubmitPartsBtnLabel() {
    const btn = document.getElementById("btnSubmitPartsRequest");
    const addBtn = document.getElementById("btnAddPartRow");
    const list = document.getElementById("mtPartItemsList");
    if (!list) return;
    const rows = list.querySelectorAll(".mt-part-row");
    rows.forEach((row) => {
        const rmBtn = row.querySelector(".btn-remove-part-row");
        if (rmBtn) rmBtn.hidden = rows.length <= 1;
    });
    if (addBtn) addBtn.disabled = rows.length >= MAX_BATCH_PART_ITEMS;
    if (btn) {
        const count = rows.length;
        btn.innerHTML = count > 1
            ? `<i class="bi bi-box-seam"></i> Submit ${count} Items`
            : `<i class="bi bi-box-seam"></i> Submit Supply Request`;
    }
}

function appendPartRow({ requestType = "spare_part", itemName = "", quantity = 1 } = {}) {
    const list = document.getElementById("mtPartItemsList");
    if (!list || list.querySelectorAll(".mt-part-row").length >= MAX_BATCH_PART_ITEMS) return null;

    const row = document.createElement("div");
    row.className = "mt-part-row p-2 bg-light border rounded-3";
    row.innerHTML = `
        <div class="row g-2 align-items-center">
            <div class="col-md-4 col-12">
                <select class="form-select form-select-sm mt-part-type" aria-label="Request Type">
                    <option value="spare_part">Spare Part</option>
                    <option value="asset_replacement">Full Replacement</option>
                </select>
            </div>
            <div class="col-md-5 col-8">
                <input type="text" class="form-control form-control-sm mt-part-name" maxlength="160"
                    placeholder="e.g., RJ45 Connector, UTP Cable">
            </div>
            <div class="col-md-2 col-3">
                <input type="number" class="form-control form-control-sm mt-part-qty" min="1" max="500" value="1"
                    aria-label="Quantity">
            </div>
            <div class="col-md-1 col-1 text-end">
                <button type="button" class="btn btn-sm btn-link text-danger p-0 btn-remove-part-row"
                    title="Remove item" aria-label="Remove item" hidden>
                    <i class="bi bi-x-lg"></i>
                </button>
            </div>
        </div>
    `;
    row.querySelector(".mt-part-type").value = requestType;
    row.querySelector(".mt-part-name").value = itemName;
    row.querySelector(".mt-part-qty").value = String(quantity || 1);
    row.querySelector(".btn-remove-part-row").addEventListener("click", () => {
        row.remove();
        syncSubmitPartsBtnLabel();
    });
    list.appendChild(row);
    syncSubmitPartsBtnLabel();
    return row;
}

function resetPartRows() {
    const list = document.getElementById("mtPartItemsList");
    if (!list) return;
    list.innerHTML = "";
    appendPartRow();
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

    const activeStatuses = new Set(["pending_supply", "awaiting_budget", "budget_approved", "ordered", "arrived", "issued"]);
    const openCount = requests.filter((r) => activeStatuses.has(r.status)).length;
    const readyToClaimReqs = requests.filter((r) => r.status === "issued");

    if (readyToClaimReqs.length > 1 && state.activeTicket?.is_claimed_by_me) {
        const bulkBar = document.createElement("div");
        bulkBar.className = "p-2 bg-success-subtle border border-success-subtle rounded d-flex flex-wrap justify-content-between align-items-center gap-2 small";
        const info = document.createElement("span");
        info.className = "fw-semibold text-success-emphasis";
        info.textContent = `${readyToClaimReqs.length} items are ready for pickup at Supply Office.`;
        const claimAllBtn = document.createElement("button");
        claimAllBtn.type = "button";
        claimAllBtn.className = "btn btn-success btn-sm fw-semibold";
        claimAllBtn.innerHTML = `<i class="bi bi-check2-all me-1"></i> Claim All Ready (${readyToClaimReqs.length})`;
        claimAllBtn.addEventListener("click", async () => {
            setButtonLoading(claimAllBtn, true, `Claim All Ready (${readyToClaimReqs.length})`);
            try {
                for (const r of readyToClaimReqs) {
                    await maintenanceService.confirmPartsClaim(state.session.accessToken, r.id);
                }
                emitLiveSync("tickets");
                await refreshActiveTicketViews();
                const fresh = await maintenanceService.getTicketDetail(state.session.accessToken, state.activeTicket.id);
                populateTicketModal(fresh);
                showToast(
                    fresh.status === "in_progress"
                        ? `Claimed ${readyToClaimReqs.length} items! Work has automatically resumed.`
                        : `Claimed ${readyToClaimReqs.length} items! Waiting on remaining item(s).`,
                    "success"
                );
            } catch (err) {
                showFeedback("mtActionFeedback", err.message || "Unable to claim all items.", "error");
            } finally {
                setButtonLoading(claimAllBtn, false, `Claim All Ready (${readyToClaimReqs.length})`);
            }
        });
        bulkBar.append(info, claimAllBtn);
        list.appendChild(bulkBar);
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
                const nameEl = document.querySelector("#mtPartItemsList .mt-part-name");
                nameEl?.scrollIntoView({ behavior: "smooth", block: "center" });
                nameEl?.focus();
            });

            actionRow.append(hint, retryBtn);
            item.appendChild(actionRow);
        }
        if (req.status === "issued" && state.activeTicket?.is_claimed_by_me) {
            const actionRow = document.createElement("div");
            actionRow.className = "mt-2 pt-2 border-top d-flex flex-wrap align-items-center justify-content-between gap-2";

            const isLastOpen = openCount <= 1;
            const hint = document.createElement("span");
            hint.className = "text-success-emphasis fw-semibold";
            hint.textContent = isLastOpen
                ? "Ready at Supply Office — confirm after pickup to resume work:"
                : "Ready at Supply Office — confirm pickup (other item(s) still pending):";

            const confirmBtn = document.createElement("button");
            confirmBtn.type = "button";
            confirmBtn.className = "btn btn-success btn-sm fw-semibold";
            const btnLabel = isLastOpen ? "Confirm Claim & Resume Work" : "Confirm Claim";
            confirmBtn.innerHTML = `<i class="bi bi-check2-circle me-1"></i> ${btnLabel}`;
            confirmBtn.addEventListener("click", () =>
                handleConfirmPartsClaim(req.id, confirmBtn, {
                    reopenTicketId: state.activeTicket.id,
                    buttonLabel: btnLabel,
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
        || state.myWorkTickets.find((t) => t.id === ticketId);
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

    document.getElementById("btnAddPartRow")?.addEventListener("click", () => {
        const added = appendPartRow();
        added?.querySelector(".mt-part-name")?.focus();
    });

    document.getElementById("btnSubmitPartsRequest")?.addEventListener("click", async function () {
        if (!state.activeTicket) return;
        hideFeedback("mtActionFeedback");
        const prevStatus = state.activeTicket.status;
        const departmentVal = document.getElementById("mtPartDepartment").value;
        const justification = document.getElementById("mtPartJustification").value.trim();

        const rowEls = Array.from(document.querySelectorAll("#mtPartItemsList .mt-part-row"));
        const items = [];
        for (let i = 0; i < rowEls.length; i += 1) {
            const row = rowEls[i];
            const requestType = row.querySelector(".mt-part-type").value;
            const itemName = row.querySelector(".mt-part-name").value.trim();
            const quantity = Number.parseInt(row.querySelector(".mt-part-qty").value, 10);
            if (itemName.length < 2) {
                showFeedback("mtActionFeedback", `Item #${i + 1}: please enter a part or asset name (min 2 chars).`, "error");
                row.querySelector(".mt-part-name").focus();
                return;
            }
            if (!Number.isInteger(quantity) || quantity < 1) {
                showFeedback("mtActionFeedback", `Item #${i + 1}: quantity must be at least 1.`, "error");
                row.querySelector(".mt-part-qty").focus();
                return;
            }
            items.push({
                request_type: requestType,
                item_name: itemName,
                quantity,
                spare_part_id: null,
                asset_id: null,
            });
        }
        if (!items.length) {
            showFeedback("mtActionFeedback", "Please add at least one requested item.", "error");
            return;
        }
        if (justification.length < 5) {
            showFeedback("mtActionFeedback", "Please explain why these items are needed (min 5 characters).", "error");
            return;
        }

        const payload = {
            items,
            justification,
            department_id: departmentVal ? Number.parseInt(departmentVal, 10) : null,
        };
        const btnLabel = items.length > 1 ? `Submit ${items.length} Items` : "Submit Supply Request";

        setButtonLoading(this, true, btnLabel);
        try {
            await maintenanceService.createPartsRequestsBatch(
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
            showToast(
                items.length > 1
                    ? `${detail.ticket_code}: ${items.length} supply items requested — ticket placed On Hold.`
                    : `${detail.ticket_code} supply request sent — ticket placed On Hold.`,
                "success"
            );
            emitLiveSync("tickets");
            loadQueue({ silent: true });
        } catch (err) {
            showFeedback("mtActionFeedback", err.message || "Unable to submit supply request.", "error");
        } finally {
            setButtonLoading(this, false, btnLabel);
            syncSubmitPartsBtnLabel();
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

    // Dedicated Alerts view filters & mark all read
    document.querySelectorAll(".alert-filter-pill").forEach((pill) => {
        pill.addEventListener("click", () => {
            document.querySelectorAll(".alert-filter-pill").forEach((p) => p.classList.remove("active"));
            pill.classList.add("active");
            state.alertFilter = pill.getAttribute("data-alert-filter") || "all";
            renderAlerts();
        });
    });

    document.getElementById("btnMarkAllAlertsRead")?.addEventListener("click", markAllAlertsRead);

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
        window.location.href = "../users/login.html";
    };
    document.getElementById("navLogout")?.addEventListener("click", handleLogout);
    document.getElementById("mobileLogoutBtn")?.addEventListener("click", handleLogout);
}

document.addEventListener("DOMContentLoaded", async () => {
    const session = requirePortalSession("maintenance", "../users/login.html");
    if (!session) return;
    state.session = session;

    loadReadAlertIds();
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
            expirePortalSession("maintenance", { broadcast: true, loginPath: "../users/login.html" });
            return false;
        });

    await Promise.all([verifyProfilePromise, loadQueue(), loadAlerts({ silent: true })]);

    const syncLive = () => {
        if (document.visibilityState !== "visible") return;
        loadAlerts({ silent: true });
        loadQueue({ silent: true });
        if (state.activeView === "viewMyWork") {
            loadMyWork({ silent: true });
        }
    };
    document.addEventListener("visibilitychange", syncLive);
    window.addEventListener("focus", syncLive);
    onLiveSync(() => {
        loadAlerts({ silent: true });
        loadQueue({ silent: true });
        if (state.activeView === "viewMyWork") loadMyWork({ silent: true });
    });
    setInterval(syncLive, 6000);
});
