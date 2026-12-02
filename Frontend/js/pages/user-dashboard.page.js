/**
 * CampusCare V1 — Student / Faculty Reporting & Ticketing Dashboard Controller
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
    escapeHtml,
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
import { ticketService } from "../services/ticket.service.js?v=20261202e";

const ALLOWED_IMAGE_TYPES = new Set(["image/jpeg", "image/png", "image/webp"]);
const MAX_PHOTO_BYTES = 5 * 1024 * 1024;

const STATUS_LABELS = {
    pending: "Pending",
    in_progress: "In Progress",
    on_hold: "On Hold",
    resolved: "Resolved",
    closed: "Closed",
    rejected: "Rejected",
};

const state = {
    session: null,
    categories: [],
    locations: { buildings: [], assets: [] },
    myTickets: [],
    recentTickets: [],
    dashboardStats: { total: 0, pending: 0, on_hold: 0, in_progress: 0, resolved: 0, closed: 0, rejected: 0 },
    alerts: [],
    alertFilter: "all",
    readAlertIds: new Set(),
    statusFilter: "all",
    searchQuery: "",
    selectedFile: null,
    activeDetailTicket: null,
    selectedRating: 5,
    dupTimerId: null,
    activeView: "viewDashboard",
};

function formatRelativeDate(isoStr) {
    if (!isoStr) return "—";
    const dt = new Date(isoStr);
    if (Number.isNaN(dt.getTime())) return isoStr;

    const diffMs = Date.now() - dt.getTime();
    if (diffMs < 60_000) return "Just now";
    const mins = Math.floor(diffMs / 60_000);
    if (mins < 60) return `${mins} min${mins === 1 ? "" : "s"} ago`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 24) return `${hrs} hour${hrs === 1 ? "" : "s"} ago`;
    const days = Math.floor(hrs / 24);
    if (days === 1) return "Yesterday";
    if (days < 7) return `${days} days ago`;

    return dt.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function makeStatusBadge(status) {
    const safeStatus = Object.prototype.hasOwnProperty.call(STATUS_LABELS, status) ? status : "pending";
    const span = document.createElement("span");
    span.className = `status-pill status-${safeStatus}`;
    span.textContent = STATUS_LABELS[status] || String(status || "Pending");
    return span;
}

function renderProfileUi(profile) {
    const displayName = formatDisplayName(profile);
    const initials = getInitials(profile);

    document.querySelectorAll(".user-display-name").forEach((el) => {
        el.textContent = displayName;
    });
    document.querySelectorAll(".user-greeting-name").forEach((el) => {
        el.textContent = profile.first_name || displayName;
    });
    document.querySelectorAll(".user-initials").forEach((el) => {
        el.textContent = initials;
    });

    const map = {
        profileSchoolId: profile.school_id || "—",
        profileEmail: profile.email || "—",
    };
    Object.entries(map).forEach(([id, value]) => {
        const el = document.getElementById(id);
        if (el) el.textContent = value;
    });

    const firstInput = document.getElementById("userFirstNameInput");
    const middleInput = document.getElementById("userMiddleNameInput");
    const lastInput = document.getElementById("userLastNameInput");
    if (firstInput) firstInput.value = profile.first_name || "";
    if (middleInput) middleInput.value = profile.middle_name || "";
    if (lastInput) lastInput.value = profile.last_name || "";
}

function switchView(viewId) {
    state.activeView = viewId;
    document.querySelectorAll(".dash-view").forEach((view) => {
        view.hidden = view.id !== viewId;
    });
    document.querySelectorAll("[data-view-target]").forEach((el) => {
        el.classList.toggle("active", el.getAttribute("data-view-target") === viewId);
    });
    document.querySelectorAll("[data-mobile-view]").forEach((el) => {
        el.classList.toggle("active", el.getAttribute("data-mobile-view") === viewId);
    });
    if (viewId === "viewDashboard") {
        loadDashboardFeed();
    } else if (viewId === "viewAlerts") {
        loadAlerts();
    } else if (viewId === "viewTickets") {
        loadMyTickets();
    } else if (viewId === "viewReport") {
        if (!state.categories.length) loadCategories();
        if (!state.locations.buildings.length) loadLocations();
    }
}

function createTicketRowElement(ticket, { includeActions = false } = {}) {
    const row = document.createElement("div");
    row.className = includeActions ? "ticket-row my-tickets-row" : "ticket-row";
    row.setAttribute("role", "listitem");

    const colId = document.createElement("div");
    colId.className = "ticket-col-id";
    const idSpan = document.createElement("span");
    idSpan.className = "ticket-id";
    idSpan.textContent = ticket.ticket_code;
    colId.appendChild(idSpan);

    const colMain = document.createElement("div");
    colMain.className = "ticket-col-main";
    const assetEl = document.createElement("span");
    assetEl.className = "ticket-asset-title";
    assetEl.textContent = ticket.asset;
    const locEl = document.createElement("span");
    locEl.className = "ticket-location-sub";
    locEl.textContent = `${ticket.building} — ${ticket.room} · ${ticket.category_name}`;
    const mobileMetaEl = document.createElement("span");
    mobileMetaEl.className = "ticket-mobile-meta";
    mobileMetaEl.textContent = `${ticket.ticket_code} · ${ticket.room}, ${ticket.building}`;
    colMain.append(assetEl, locEl, mobileMetaEl);

    const colStatus = document.createElement("div");
    colStatus.className = "ticket-col-status";
    colStatus.appendChild(makeStatusBadge(ticket.status));

    const colUpdated = document.createElement("div");
    colUpdated.className = "ticket-col-updated ticket-updated-time";
    colUpdated.textContent = formatRelativeDate(ticket.updated_at);

    row.append(colId, colMain, colStatus, colUpdated);

    if (includeActions) {
        const colAct = document.createElement("div");
        colAct.className = "ticket-col-actions d-flex gap-2 justify-content-md-end";

        const viewBtn = document.createElement("button");
        viewBtn.type = "button";
        viewBtn.className = "btn-ticket-act btn-act-view";
        viewBtn.textContent = "Details";
        viewBtn.addEventListener("click", (e) => {
            e.stopPropagation();
            openTicketDetailModal(ticket.id);
        });
        colAct.appendChild(viewBtn);

        if (ticket.status === "resolved") {
            const rateBtn = document.createElement("button");
            rateBtn.type = "button";
            rateBtn.className = "btn-ticket-act btn-act-rate";
            rateBtn.textContent = "Confirm / Rate";
            rateBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                openTicketDetailModal(ticket.id);
            });
            colAct.appendChild(rateBtn);
        } else if (ticket.status === "pending" && !ticket.assigned_to) {
            const cancelBtn = document.createElement("button");
            cancelBtn.type = "button";
            cancelBtn.className = "btn-ticket-act btn-act-cancel";
            cancelBtn.textContent = "Cancel";
            cancelBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                openTicketDetailModal(ticket.id);
            });
            colAct.appendChild(cancelBtn);
        }

        row.appendChild(colAct);
    }

    row.addEventListener("click", () => openTicketDetailModal(ticket.id));
    return row;
}

function renderEmptyList(container, message, showReportBtn = false) {
    container.innerHTML = "";
    const wrap = document.createElement("div");
    wrap.className = "tickets-empty";

    const iconWrap = document.createElement("div");
    iconWrap.className = "tickets-empty-icon";
    iconWrap.innerHTML = `<i class="bi bi-ticket-perforated"></i>`;

    const desc = document.createElement("p");
    desc.className = showReportBtn ? "text-muted small mb-3" : "text-muted small mb-0";
    desc.textContent = message;

    wrap.append(iconWrap, desc);

    if (showReportBtn) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn-dash-primary";
        btn.innerHTML = `<i class="bi bi-plus-lg"></i> <span>Report a problem</span>`;
        btn.addEventListener("click", () => switchView("viewReport"));
        wrap.appendChild(btn);
    }

    container.appendChild(wrap);
}

function renderDashboardFeed() {
    const s = state.dashboardStats || {};
    document.getElementById("statPending").textContent = String((s.pending || 0) + (s.on_hold || 0));
    document.getElementById("statProgress").textContent = String(s.in_progress || 0);
    document.getElementById("statResolved").textContent = String(s.resolved || 0);

    const listEl = document.getElementById("recentTicketsList");
    const countEl = document.getElementById("showingCount");
    if (!listEl || !countEl) return;
    listEl.innerHTML = "";

    if (!state.recentTickets || state.recentTickets.length === 0) {
        renderEmptyList(listEl, "You haven't filed any reports yet.", false);
        countEl.textContent = "Showing 0 of 0";
        return;
    }

    state.recentTickets.forEach((ticket) => {
        listEl.appendChild(createTicketRowElement(ticket, { includeActions: false }));
    });
    countEl.textContent = `Showing ${state.recentTickets.length} of ${s.total || state.recentTickets.length}`;
}

function renderMyTickets() {
    const listEl = document.getElementById("myTicketsList");
    const countEl = document.getElementById("myTicketsShowingCount");
    if (!listEl || !countEl) return;

    const term = (state.searchQuery || "").trim().toLowerCase();
    const visible = state.myTickets.filter((t) => {
        if (state.statusFilter !== "all" && t.status !== state.statusFilter) return false;
        if (!term) return true;
        return (
            t.ticket_code.toLowerCase().includes(term) ||
            t.asset.toLowerCase().includes(term) ||
            t.building.toLowerCase().includes(term) ||
            t.room.toLowerCase().includes(term) ||
            t.category_name.toLowerCase().includes(term)
        );
    });

    listEl.innerHTML = "";
    if (!visible.length) {
        renderEmptyList(listEl, "No tickets match the current filter.", false);
        countEl.textContent = "Showing 0 tickets";
        return;
    }

    visible.forEach((ticket) => {
        listEl.appendChild(createTicketRowElement(ticket, { includeActions: true }));
    });
    countEl.textContent = `Showing ${visible.length} ticket${visible.length === 1 ? "" : "s"}`;
}

function applyTicketMutationToUi(updatedTicket, { oldStatus = null, isNew = false } = {}) {
    if (!updatedTicket) return;

    // Update KPI counters optimistically
    const stats = { ...state.dashboardStats };
    if (isNew) {
        stats.total = (stats.total || 0) + 1;
        stats[updatedTicket.status] = (stats[updatedTicket.status] || 0) + 1;
    } else if (oldStatus && oldStatus !== updatedTicket.status) {
        stats[oldStatus] = Math.max(0, (stats[oldStatus] || 0) - 1);
        stats[updatedTicket.status] = (stats[updatedTicket.status] || 0) + 1;
    }
    state.dashboardStats = stats;

    // Update Recent Tickets list
    const recentIdx = state.recentTickets.findIndex((t) => t.id === updatedTicket.id);
    if (recentIdx >= 0) {
        state.recentTickets[recentIdx] = updatedTicket;
    } else if (isNew) {
        state.recentTickets = [updatedTicket, ...state.recentTickets].slice(0, 5);
    }

    // Update My Tickets list
    const myIdx = state.myTickets.findIndex((t) => t.id === updatedTicket.id);
    if (myIdx >= 0) {
        state.myTickets[myIdx] = updatedTicket;
    } else if (isNew) {
        state.myTickets = [updatedTicket, ...state.myTickets];
    }

    renderDashboardFeed();
    renderMyTickets();
}

async function loadDashboardFeed({ silent = false } = {}) {
    if (!silent) {
        if (!state.recentTickets.length) {
            renderStatSkeletons(["statPending", "statProgress", "statResolved"]);
        }
        renderListSkeleton(document.getElementById("recentTicketsList"), { rows: 4, variant: "row" });
    }
    try {
        const feed = await ticketService.getDashboardFeed(state.session.accessToken, 5);
        state.dashboardStats = feed.stats || {};
        state.recentTickets = Array.isArray(feed.recent_tickets) ? feed.recent_tickets : [];
        renderDashboardFeed();
    } catch (err) {
        if (!silent) showToast(err.message || "Failed to load dashboard.", "error");
    }
}

function readAlertsStorageKey() {
    const uid = state.session?.profile?.id || "anon";
    return `cc_user_read_alerts_${uid}`;
}

function loadReadAlertIds() {
    try {
        const raw = localStorage.getItem(readAlertsStorageKey());
        const arr = raw ? JSON.parse(raw) : [];
        state.readAlertIds = new Set(Array.isArray(arr) ? arr.map(Number) : []);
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
    const unreadCount = state.alerts.filter((a) => !state.readAlertIds.has(Number(a.id))).length;
    const text = unreadCount > 99 ? "99+" : String(unreadCount);
    ["navAlertsBadge", "mobileAlertsBadge", "mobileTopAlertsBadge"].forEach((id) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.hidden = unreadCount === 0;
        el.textContent = text;
    });
}

function markAlertRead(alertId) {
    const numId = Number(alertId);
    if (!state.readAlertIds.has(numId)) {
        state.readAlertIds.add(numId);
        saveReadAlertIds();
    }
    updateAlertBadges();
    renderAlerts();
}

function markAllAlertsRead() {
    state.alerts.forEach((a) => state.readAlertIds.add(Number(a.id)));
    saveReadAlertIds();
    updateAlertBadges();
    renderAlerts();
    showToast("All alerts marked as read.", "success");
}

function alertVisualMeta(item) {
    if (item.new_status === "resolved") return { cls: "resolved", icon: "bi-check-circle-fill" };
    if (item.new_status === "on_hold") return { cls: "hold", icon: "bi-pause-circle-fill" };
    if (item.new_status === "rejected") return { cls: "rejected", icon: "bi-x-octagon-fill" };
    if (item.actor_role === "admin") return { cls: "admin", icon: "bi-shield-check" };
    return { cls: "claimed", icon: "bi-tools" };
}

function renderAlerts() {
    const listEl = document.getElementById("alertsList");
    const countEl = document.getElementById("alertsShowingCount");
    if (!listEl) return;

    let filtered = state.alerts;
    if (state.alertFilter === "unread") {
        filtered = state.alerts.filter((a) => !state.readAlertIds.has(Number(a.id)));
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
            ? "No maintenance or administrator alerts yet."
            : "No alerts match this filter.";
        empty.appendChild(p);
        listEl.appendChild(empty);
        if (countEl) countEl.textContent = "Showing 0 alerts";
        return;
    }

    filtered.forEach((item) => {
        const isUnread = !state.readAlertIds.has(Number(item.id));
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
            pill.textContent = "Confirm / Rate";
            titleWrap.appendChild(pill);
        }

        const timeEl = document.createElement("span");
        timeEl.className = "alert-card-time";
        timeEl.textContent = formatRelativeDate(item.created_at);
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
            openTicketDetailModal(item.ticket_id);
        });

        listEl.appendChild(card);
    });

    if (countEl) {
        countEl.textContent = `Showing ${filtered.length} alert${filtered.length === 1 ? "" : "s"}`;
    }
}

async function loadAlerts({ silent = false } = {}) {
    if (!silent) {
        renderListSkeleton(document.getElementById("alertsList"), { rows: 4, variant: "alert" });
    }
    try {
        const items = await ticketService.listAlerts(state.session.accessToken, 50);
        state.alerts = Array.isArray(items) ? items : [];
        updateAlertBadges();
        renderAlerts();
    } catch (err) {
        if (!silent) {
            const listEl = document.getElementById("alertsList");
            if (listEl) renderEmptyList(listEl, err.message || "Unable to load alerts.", false);
        }
    }
}

async function loadMyTickets({ silent = false } = {}) {
    const listEl = document.getElementById("myTicketsList");
    if (!silent) {
        renderListSkeleton(listEl, { rows: 5, variant: "row" });
    }
    try {
        const tickets = await ticketService.listMyTickets(state.session.accessToken, {
            status: state.statusFilter,
            search: state.searchQuery,
        });
        state.myTickets = tickets;
        renderMyTickets();
    } catch (err) {
        if (!silent && listEl) renderEmptyList(listEl, err.message || "Unable to load tickets.", false);
    }
}

function setCategoryMenuOpen(isOpen) {
    const btn = document.getElementById("rpCategoryBtn");
    const menu = document.getElementById("rpCategoryMenu");
    if (!btn || !menu) return;
    menu.hidden = !isOpen;
    btn.setAttribute("aria-expanded", isOpen ? "true" : "false");
    if (isOpen) {
        const opts = Array.from(menu.querySelectorAll(".rp-select-option"));
        const selIdx = opts.findIndex((o) => o.classList.contains("selected"));
        setMenuActiveIndex(menu, selIdx >= 0 ? selIdx : 0);
    }
}

function selectCategoryOption(cat) {
    const input = document.getElementById("rpCategory");
    const btnText = document.getElementById("rpCategoryBtnText");
    const menu = document.getElementById("rpCategoryMenu");
    if (!input || !btnText) return;

    if (!cat) {
        input.value = "";
        btnText.textContent = "Select a problem category...";
        btnText.classList.add("is-placeholder");
        menu?.querySelectorAll(".rp-select-option").forEach((el) => el.classList.remove("selected"));
    } else {
        input.value = String(cat.id);
        btnText.textContent = cat.name;
        btnText.classList.remove("is-placeholder");
        menu?.querySelectorAll(".rp-select-option").forEach((el) => {
            const isSel = el.dataset.value === String(cat.id);
            el.classList.toggle("selected", isSel);
            const icon = el.querySelector("i");
            if (icon) icon.hidden = !isSel;
        });
        setFieldErr("rpCategory", "rpCategoryErr", "");
    }
    setCategoryMenuOpen(false);
}

async function loadCategories() {
    const menuEl = document.getElementById("rpCategoryMenu");
    if (!menuEl) return;
    try {
        const categories = await ticketService.listCategories(state.session.accessToken);
        state.categories = categories;
        menuEl.innerHTML = "";

        categories.forEach((cat, idx) => {
            const opt = document.createElement("button");
            opt.type = "button";
            opt.className = "rp-select-option";
            opt.setAttribute("role", "option");
            opt.dataset.value = String(cat.id);

            const label = document.createElement("span");
            label.textContent = cat.name;
            const check = document.createElement("i");
            check.className = "bi bi-check2";
            check.hidden = true;

            opt.append(label, check);
            opt.addEventListener("mouseenter", () => setMenuActiveIndex(menuEl, idx));
            opt.addEventListener("click", () => selectCategoryOption(cat));
            menuEl.appendChild(opt);
        });
    } catch (err) {
        showToast(err.message || "Unable to load problem categories.", "error");
    }
}

const MAX_LOCATION_SUGGESTIONS = 3;

function compactLocationKey(str) {
    return String(str || "")
        .toLowerCase()
        .replace(/^rm\.?(?=\s*\d)/, "room")
        .replace(/[^a-z0-9]/g, "");
}

function findMatchingBuilding(rawInput) {
    const raw = String(rawInput || "").trim().toLowerCase();
    if (!raw) return null;
    const compact = compactLocationKey(raw);
    return (state.locations.buildings || []).find((b) => {
        const bName = String(b.name || "").trim().toLowerCase();
        const bCode = String(b.code || "").trim().toLowerCase();
        return bName === raw || (bCode && bCode === raw) || compactLocationKey(bName) === compact;
    }) || null;
}

function filterTopSuggestions(items, query, getLabel, getExtra = () => "") {
    const qRaw = String(query || "").trim().toLowerCase();
    const qCompact = compactLocationKey(qRaw);
    if (!qRaw) return items.slice(0, MAX_LOCATION_SUGGESTIONS);

    const scored = [];
    items.forEach((item) => {
        const label = String(getLabel(item) || "");
        const extra = String(getExtra(item) || "");
        const lRaw = label.toLowerCase();
        const eRaw = extra.toLowerCase();
        const lCompact = compactLocationKey(label);
        const eCompact = compactLocationKey(extra);

        let rank = 99;
        if (lRaw.startsWith(qRaw) || lCompact.startsWith(qCompact)) rank = 0;
        else if (eRaw && (eRaw.startsWith(qRaw) || eCompact.startsWith(qCompact))) rank = 1;
        else if (lRaw.includes(qRaw) || (qCompact && lCompact.includes(qCompact))) rank = 2;
        else if (eRaw && (eRaw.includes(qRaw) || (qCompact && eCompact.includes(qCompact)))) rank = 3;

        if (rank < 99) scored.push({ item, rank });
    });

    scored.sort((a, b) => a.rank - b.rank);
    return scored.slice(0, MAX_LOCATION_SUGGESTIONS).map((s) => s.item);
}

function setMenuActiveIndex(menuEl, index) {
    if (!menuEl) return;
    const opts = Array.from(menuEl.querySelectorAll(".rp-select-option"));
    opts.forEach((opt, i) => {
        const isActive = i === index;
        opt.classList.toggle("is-active", isActive);
        opt.setAttribute("aria-selected", isActive ? "true" : "false");
        if (isActive) opt.scrollIntoView({ block: "nearest" });
    });
}

function handleDropdownKeydown(e, menuEl, { openMenu } = {}) {
    if (!menuEl) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const wasHidden = menuEl.hidden;
        if (wasHidden && typeof openMenu === "function") {
            openMenu();
            if (e.key === "ArrowDown") return;
        }
        const opts = Array.from(menuEl.querySelectorAll(".rp-select-option"));
        if (!opts.length) return;
        const curIdx = opts.findIndex((o) => o.classList.contains("is-active"));
        const nextIdx =
            e.key === "ArrowDown"
                ? curIdx < 0
                    ? 0
                    : (curIdx + 1) % opts.length
                : wasHidden || curIdx <= 0
                ? opts.length - 1
                : curIdx - 1;
        setMenuActiveIndex(menuEl, nextIdx);
    } else if (e.key === "Enter" && !menuEl.hidden) {
        const opts = Array.from(menuEl.querySelectorAll(".rp-select-option"));
        const activeOpt = opts.find((o) => o.classList.contains("is-active"));
        if (activeOpt) {
            e.preventDefault();
            activeOpt.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
            activeOpt.click();
        }
    }
}

function closeLocationMenus() {
    const bMenu = document.getElementById("rpBuildingMenu");
    const rMenu = document.getElementById("rpRoomMenu");
    if (bMenu) bMenu.hidden = true;
    if (rMenu) rMenu.hidden = true;
}

function renderBuildingSuggestions({ open = false } = {}) {
    const input = document.getElementById("rpBuilding");
    const menu = document.getElementById("rpBuildingMenu");
    if (!input || !menu) return;

    const matches = filterTopSuggestions(
        state.locations.buildings || [],
        input.value,
        (b) => b.name,
        (b) => b.code || ""
    );

    menu.innerHTML = "";
    if (!open || !matches.length) {
        menu.hidden = true;
        return;
    }

    const currentLower = input.value.trim().toLowerCase();
    matches.forEach((b, idx) => {
        const opt = document.createElement("button");
        opt.type = "button";
        opt.className = "rp-select-option";
        opt.setAttribute("role", "option");
        const isSel = String(b.name || "").trim().toLowerCase() === currentLower;
        opt.classList.toggle("selected", isSel);

        const label = document.createElement("span");
        label.textContent = b.code ? `${b.name} (${b.code})` : b.name;
        const check = document.createElement("i");
        check.className = "bi bi-check2";
        check.hidden = !isSel;

        opt.append(label, check);
        opt.addEventListener("mouseenter", () => setMenuActiveIndex(menu, idx));
        opt.addEventListener("mousedown", (e) => {
            e.preventDefault();
            input.value = b.name;
            menu.hidden = true;
            setFieldErr("rpBuilding", "rpBuildingErr", "");
            renderRoomSuggestions({ open: false });
            syncReportRegisteredAssets();
            scheduleDuplicateCheck();
        });
        menu.appendChild(opt);
    });
    menu.hidden = false;
    setMenuActiveIndex(menu, 0);
}

function renderRoomSuggestions({ open = false } = {}) {
    const buildingInput = document.getElementById("rpBuilding");
    const roomInput = document.getElementById("rpRoom");
    const menu = document.getElementById("rpRoomMenu");
    if (!buildingInput || !roomInput || !menu) return;

    const bldg = findMatchingBuilding(buildingInput.value);
    const rooms = bldg?.rooms || [];
    const matches = filterTopSuggestions(rooms, roomInput.value, (r) => r.name);

    menu.innerHTML = "";
    if (!open || !matches.length) {
        menu.hidden = true;
        return;
    }

    const currentLower = roomInput.value.trim().toLowerCase();
    matches.forEach((room, idx) => {
        const opt = document.createElement("button");
        opt.type = "button";
        opt.className = "rp-select-option";
        opt.setAttribute("role", "option");
        const isSel = String(room.name || "").trim().toLowerCase() === currentLower;
        opt.classList.toggle("selected", isSel);

        const label = document.createElement("span");
        label.textContent = room.name;
        const check = document.createElement("i");
        check.className = "bi bi-check2";
        check.hidden = !isSel;

        opt.append(label, check);
        opt.addEventListener("mouseenter", () => setMenuActiveIndex(menu, idx));
        opt.addEventListener("mousedown", (e) => {
            e.preventDefault();
            roomInput.value = room.name;
            menu.hidden = true;
            setFieldErr("rpRoom", "rpRoomErr", "");
            syncReportRegisteredAssets();
            scheduleDuplicateCheck();
        });
        menu.appendChild(opt);
    });
    menu.hidden = false;
    setMenuActiveIndex(menu, 0);
}

function syncReportRegisteredAssets() {
    const wrap = document.getElementById("rpRegisteredAssetWrap");
    const selectEl = document.getElementById("rpRegisteredAsset");
    if (!wrap || !selectEl) return;

    const matchedBldg = findMatchingBuilding(document.getElementById("rpBuilding")?.value || "");
    const building = (matchedBldg?.name || document.getElementById("rpBuilding")?.value || "").trim().toLowerCase();
    const room = (document.getElementById("rpRoom")?.value || "").trim().toLowerCase();

    if (!building) {
        wrap.hidden = true;
        selectEl.innerHTML = '<option value="">— Select a registered asset in this location (optional) —</option>';
        return;
    }

    const matches = (state.locations.assets || []).filter((a) => {
        const aBldg = String(a.building || "").trim().toLowerCase();
        if (!aBldg || aBldg !== building) return false;
        if (!room) return true;
        const aRoom = String(a.room || "").trim().toLowerCase();
        return aRoom === room || compactLocationKey(aRoom) === compactLocationKey(room);
    });

    if (!matches.length) {
        wrap.hidden = true;
        selectEl.innerHTML = '<option value="">— Select a registered asset in this location (optional) —</option>';
        return;
    }

    const prevVal = selectEl.value;
    selectEl.innerHTML = '<option value="">— Select a registered asset in this location (optional) —</option>';
    matches.forEach((a) => {
        const opt = document.createElement("option");
        const label = a.room ? `${a.name} (${a.asset_tag}) · ${a.room}` : `${a.name} (${a.asset_tag})`;
        opt.value = `${a.name} (${a.asset_tag})`;
        opt.textContent = label;
        selectEl.appendChild(opt);
    });
    if (prevVal && matches.some((a) => `${a.name} (${a.asset_tag})` === prevVal)) {
        selectEl.value = prevVal;
    }
    wrap.hidden = false;
}

async function loadLocations() {
    if (!document.getElementById("rpBuilding")) return;
    try {
        const data = await ticketService.listLocations(state.session.accessToken);
        state.locations = {
            buildings: Array.isArray(data?.buildings) ? data.buildings : [],
            assets: Array.isArray(data?.assets) ? data.assets : [],
        };
        syncReportRegisteredAssets();
    } catch (err) {
        showToast(err.message || "Unable to load campus buildings.", "error");
    }
}

function renderDuplicateBanner(matches) {
    const box = document.getElementById("duplicateAlertBox");
    const list = document.getElementById("duplicateAlertList");
    if (!box || !list) return;

    if (!matches || matches.length === 0) {
        box.hidden = true;
        list.innerHTML = "";
        return;
    }

    list.innerHTML = "";
    matches.forEach((item) => {
        const li = document.createElement("li");
        const strong = document.createElement("strong");
        strong.textContent = item.ticket_code;
        const text = document.createTextNode(
            ` — ${item.asset} (${item.category_name}, ${STATUS_LABELS[item.status] || item.status})`
        );
        li.append(strong, text);
        list.appendChild(li);
    });
    box.hidden = false;
}

function scheduleDuplicateCheck() {
    clearTimeout(state.dupTimerId);
    const building = document.getElementById("rpBuilding")?.value.trim() || "";
    const room = document.getElementById("rpRoom")?.value.trim() || "";

    if (building.length < 2 || room.length < 2) {
        renderDuplicateBanner([]);
        return;
    }

    state.dupTimerId = setTimeout(async () => {
        try {
            const res = await ticketService.checkOpenDuplicates(state.session.accessToken, {
                building,
                room,
            });
            renderDuplicateBanner(res.matches || []);
        } catch (_) {
            renderDuplicateBanner([]);
        }
    }, 450);
}

function clearPhotoSelection() {
    state.selectedFile = null;
    const input = document.getElementById("rpImage");
    const preview = document.getElementById("rpPreview");
    const wrap = document.getElementById("rpPreviewWrap");
    if (input) input.value = "";
    if (preview) {
        if (preview.dataset.objectUrl) {
            URL.revokeObjectURL(preview.dataset.objectUrl);
            delete preview.dataset.objectUrl;
        }
        preview.removeAttribute("src");
    }
    if (wrap) wrap.hidden = true;
}

function setFieldErr(inputId, errId, message) {
    const target = inputId === "rpCategory"
        ? document.getElementById("rpCategoryBtn")
        : document.getElementById(inputId);
    const err = document.getElementById(errId);
    if (target) target.classList.toggle("rp-invalid", Boolean(message));
    if (err) err.textContent = message || "";
}

function initReportForm() {
    const form = document.getElementById("reportForm");
    const fileInput = document.getElementById("rpImage");
    const removeBtn = document.getElementById("btnRemovePhoto");
    const buildingInput = document.getElementById("rpBuilding");
    const roomInput = document.getElementById("rpRoom");
    const submitBtn = document.getElementById("rpSubmit");
    const categoryDropdown = document.getElementById("rpCategoryDropdown");
    const categoryBtn = document.getElementById("rpCategoryBtn");
    const categoryMenu = document.getElementById("rpCategoryMenu");

    categoryBtn?.addEventListener("click", (e) => {
        e.stopPropagation();
        setCategoryMenuOpen(Boolean(categoryMenu?.hidden));
    });
    categoryBtn?.addEventListener("keydown", (e) => {
        handleDropdownKeydown(e, categoryMenu, {
            openMenu: () => setCategoryMenuOpen(true),
        });
    });

    const buildingDropdown = document.getElementById("rpBuildingDropdown");
    const roomDropdown = document.getElementById("rpRoomDropdown");

    document.addEventListener("click", (e) => {
        if (categoryDropdown && !categoryDropdown.contains(e.target)) {
            setCategoryMenuOpen(false);
        }
        if (buildingDropdown && !buildingDropdown.contains(e.target)) {
            const bMenu = document.getElementById("rpBuildingMenu");
            if (bMenu) bMenu.hidden = true;
        }
        if (roomDropdown && !roomDropdown.contains(e.target)) {
            const rMenu = document.getElementById("rpRoomMenu");
            if (rMenu) rMenu.hidden = true;
        }
    });

    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
            setCategoryMenuOpen(false);
            closeLocationMenus();
        }
    });

    const registeredAssetSelect = document.getElementById("rpRegisteredAsset");

    buildingInput?.addEventListener("focus", () => {
        renderBuildingSuggestions({ open: true });
    });
    buildingInput?.addEventListener("keydown", (e) => {
        handleDropdownKeydown(e, document.getElementById("rpBuildingMenu"), {
            openMenu: () => renderBuildingSuggestions({ open: true }),
        });
    });
    buildingInput?.addEventListener("input", () => {
        setFieldErr("rpBuilding", "rpBuildingErr", "");
        renderBuildingSuggestions({ open: true });
        renderRoomSuggestions({ open: false });
        syncReportRegisteredAssets();
        scheduleDuplicateCheck();
    });
    buildingInput?.addEventListener("blur", () => {
        const bMenu = document.getElementById("rpBuildingMenu");
        if (bMenu) bMenu.hidden = true;
    });

    roomInput?.addEventListener("focus", () => {
        renderRoomSuggestions({ open: true });
    });
    roomInput?.addEventListener("keydown", (e) => {
        handleDropdownKeydown(e, document.getElementById("rpRoomMenu"), {
            openMenu: () => renderRoomSuggestions({ open: true }),
        });
    });
    roomInput?.addEventListener("input", () => {
        renderRoomSuggestions({ open: true });
        syncReportRegisteredAssets();
        scheduleDuplicateCheck();
    });
    roomInput?.addEventListener("blur", () => {
        const rMenu = document.getElementById("rpRoomMenu");
        if (rMenu) rMenu.hidden = true;
    });
    registeredAssetSelect?.addEventListener("change", () => {
        const chosen = registeredAssetSelect.value.trim();
        if (chosen) {
            const assetInput = document.getElementById("rpAsset");
            if (assetInput) assetInput.value = chosen;
            setFieldErr("rpAsset", "rpAssetErr", "");
        }
    });

    [
        ["rpRoom", "rpRoomErr"],
        ["rpAsset", "rpAssetErr"],
        ["rpDescription", "rpDescriptionErr"],
    ].forEach(([fieldId, errId]) => {
        document.getElementById(fieldId)?.addEventListener("input", () => setFieldErr(fieldId, errId, ""));
    });

    fileInput?.addEventListener("change", () => {
        setFieldErr("rpImage", "rpImageErr", "");
        const file = fileInput.files?.[0];
        if (!file) {
            clearPhotoSelection();
            return;
        }
        if (!ALLOWED_IMAGE_TYPES.has(file.type)) {
            clearPhotoSelection();
            setFieldErr("rpImage", "rpImageErr", "Only JPEG, PNG, or WebP images are allowed.");
            return;
        }
        if (file.size > MAX_PHOTO_BYTES) {
            clearPhotoSelection();
            setFieldErr("rpImage", "rpImageErr", "Image must be 5 MB or smaller.");
            return;
        }

        state.selectedFile = file;
        const preview = document.getElementById("rpPreview");
        const wrap = document.getElementById("rpPreviewWrap");
        if (preview.dataset.objectUrl) {
            URL.revokeObjectURL(preview.dataset.objectUrl);
        }
        const objUrl = URL.createObjectURL(file);
        preview.dataset.objectUrl = objUrl;
        preview.src = objUrl;
        wrap.hidden = false;
    });

    removeBtn?.addEventListener("click", clearPhotoSelection);

    document.getElementById("rpCancel")?.addEventListener("click", () => {
        form?.reset();
        selectCategoryOption(null);
        closeLocationMenus();
        syncReportRegisteredAssets();
        clearPhotoSelection();
        renderDuplicateBanner([]);
        switchView("viewDashboard");
    });

    form?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("rpBanner");
        closeLocationMenus();

        const categoryVal = document.getElementById("rpCategory").value;
        const rawBuilding = document.getElementById("rpBuilding").value.trim();
        const matchedBuilding = findMatchingBuilding(rawBuilding);
        const building = matchedBuilding ? matchedBuilding.name : rawBuilding;
        const room = document.getElementById("rpRoom").value.trim();
        const asset = document.getElementById("rpAsset").value.trim();
        const description = document.getElementById("rpDescription").value.trim();

        let valid = true;
        if (!categoryVal) {
            setFieldErr("rpCategory", "rpCategoryErr", "Please select a category.");
            valid = false;
        }
        if (!building) {
            setFieldErr("rpBuilding", "rpBuildingErr", "Please select a campus building.");
            valid = false;
        } else if ((state.locations.buildings || []).length > 0 && !matchedBuilding) {
            setFieldErr("rpBuilding", "rpBuildingErr", "Please choose a valid campus building from the suggestions.");
            valid = false;
        } else if (matchedBuilding) {
            document.getElementById("rpBuilding").value = matchedBuilding.name;
        }
        if (!room || room.length < 3 || room.length > 150) {
            setFieldErr("rpRoom", "rpRoomErr", "Room / location must be between 3 and 150 characters.");
            valid = false;
        }
        if (!asset || asset.length < 3 || asset.length > 150) {
            setFieldErr("rpAsset", "rpAssetErr", "Asset name must be between 3 and 150 characters.");
            valid = false;
        }
        if (!description || description.length < 3 || description.length > 1000) {
            setFieldErr("rpDescription", "rpDescriptionErr", "Problem description must be between 3 and 1000 characters.");
            valid = false;
        }
        if (!state.selectedFile) {
            setFieldErr("rpImage", "rpImageErr", "Supporting photo evidence is required.");
            valid = false;
        }
        if (!valid) return;

        const formData = new FormData();
        formData.append("category_id", categoryVal);
        formData.append("building", building);
        formData.append("room", room);
        formData.append("asset", asset);
        formData.append("description", description);
        formData.append("photo", state.selectedFile);

        setButtonLoading(submitBtn, true, "Submit report");
        try {
            const uploadPhoto = await compressImageFile(state.selectedFile);
            formData.set("photo", uploadPhoto);
            const created = await ticketService.createTicket(state.session.accessToken, formData);
            form.reset();
            selectCategoryOption(null);
            closeLocationMenus();
            syncReportRegisteredAssets();
            clearPhotoSelection();
            renderDuplicateBanner([]);
            applyTicketMutationToUi(created, { isNew: true });
            showToast(`Ticket ${created.ticket_code} submitted successfully!`, "success");
            emitLiveSync("tickets");
            switchView("viewTickets");
            Promise.all([loadDashboardFeed(), loadMyTickets()]);
        } catch (err) {
            showFeedback("rpBanner", err.message || "Failed to submit ticket.", "error");
        } finally {
            setButtonLoading(submitBtn, false, "Submit report");
        }
    });
}

function updateStarButtons(rating) {
    state.selectedRating = rating;
    document.querySelectorAll(".star-rating-btn").forEach((btn) => {
        const val = Number(btn.getAttribute("data-star"));
        btn.classList.toggle("selected", val <= rating);
    });
}

async function openTicketDetailModal(ticketId) {
    const modalEl = document.getElementById("ticketDetailModal");
    if (!modalEl) return;

    document.getElementById("tdLoading").hidden = false;
    document.getElementById("tdBody").hidden = true;
    hideFeedback("tdActionFeedback");
    bootstrap.Modal.getOrCreateInstance(modalEl).show();

    try {
        const detail = await ticketService.getTicketDetail(state.session.accessToken, ticketId);
        state.activeDetailTicket = detail;

        document.getElementById("tdCode").textContent = detail.ticket_code;
        const statusWrap = document.getElementById("tdStatusWrap");
        statusWrap.innerHTML = "";
        statusWrap.appendChild(makeStatusBadge(detail.status));

        document.getElementById("tdAsset").textContent = detail.asset;
        document.getElementById("tdCategory").textContent = detail.category_name;
        document.getElementById("tdBuilding").textContent = detail.building;
        document.getElementById("tdRoom").textContent = detail.room;
        document.getElementById("tdTechnician").textContent = detail.assigned_to_name || "Awaiting technician";
        document.getElementById("tdDescription").textContent = detail.description;

        const photoWrap = document.getElementById("tdPhotoWrap");
        const photoImg = document.getElementById("tdPhotoImg");
        const safePhotoUrl = safeMediaUrl(detail.photo_url);
        if (safePhotoUrl) {
            photoImg.src = safePhotoUrl;
            photoWrap.hidden = false;
        } else {
            photoImg.removeAttribute("src");
            photoWrap.hidden = true;
        }

        const resWrap = document.getElementById("tdResolutionWrap");
        const safeResPhotoUrl = safeMediaUrl(detail.resolution_photo_url);
        if (detail.resolution_notes || safeResPhotoUrl) {
            document.getElementById("tdResolutionNotes").textContent =
                detail.resolution_notes || "Resolved by maintenance personnel.";
            const resImg = document.getElementById("tdResPhotoImg");
            if (safeResPhotoUrl) {
                resImg.src = safeResPhotoUrl;
                resImg.hidden = false;
            } else {
                resImg.removeAttribute("src");
                resImg.hidden = true;
            }
            resWrap.hidden = false;
        } else {
            resWrap.hidden = true;
        }

        // Chronological status timeline
        const timelineEl = document.getElementById("tdTimeline");
        timelineEl.innerHTML = "";
        (detail.updates || []).forEach((u) => {
            const li = document.createElement("li");
            li.className = "timeline-item";
            const dot = document.createElement("span");
            dot.className = "timeline-dot";

            const heading = document.createElement("div");
            heading.className = "fw-semibold small";
            heading.textContent = `${STATUS_LABELS[u.new_status] || u.new_status} · ${formatRelativeDate(u.created_at)}`;

            const remark = document.createElement("div");
            remark.className = "text-muted small";
            remark.textContent = u.remarks || "";

            li.append(dot, heading, remark);
            timelineEl.appendChild(li);
        });

        // Contextual actions
        const canCancel = detail.status === "pending";
        document.getElementById("tdCancelSection").hidden = !canCancel;
        document.getElementById("btnCancelTicket").hidden = !canCancel;
        document.getElementById("tdCancelReason").value = "";
        hideFeedback("cancelModalFeedback");
        document.getElementById("tdResolvedActions").hidden = detail.status !== "resolved";
        const autoConfirmEl = document.getElementById("tdAutoConfirmNotice");
        if (autoConfirmEl && detail.status === "resolved") {
            let formatted = null;
            if (detail.resolved_at) {
                const deadline = new Date(new Date(detail.resolved_at).getTime() + 3 * 24 * 60 * 60 * 1000);
                formatted = Number.isNaN(deadline.getTime())
                    ? null
                    : deadline.toLocaleString(undefined, {
                          month: "short",
                          day: "numeric",
                          hour: "2-digit",
                          minute: "2-digit",
                      });
            }
            autoConfirmEl.textContent = "";
            const icon = document.createElement("i");
            icon.className = "bi bi-clock-history me-1";
            autoConfirmEl.appendChild(icon);
            if (formatted) {
                autoConfirmEl.appendChild(document.createTextNode(" Auto-confirms and closes automatically on "));
                const strong = document.createElement("strong");
                strong.textContent = escapeHtml(formatted) === formatted ? formatted : formatted;
                autoConfirmEl.appendChild(strong);
                autoConfirmEl.appendChild(document.createTextNode(" if no action is taken (3 days after resolution)."));
            } else {
                autoConfirmEl.appendChild(
                    document.createTextNode(" Auto-confirms and closes automatically 3 days after resolution if no action is taken.")
                );
            }
        }
        document.getElementById("tdReopenForm").hidden = true;
        document.getElementById("tdFeedbackRemarks").value = "";
        document.getElementById("tdReopenReason").value = "";
        updateStarButtons(detail.reporter_rating || 5);

        document.getElementById("tdLoading").hidden = true;
        document.getElementById("tdBody").hidden = false;
    } catch (err) {
        document.getElementById("tdLoading").hidden = true;
        showFeedback("tdActionFeedback", err.message || "Unable to load ticket details.", "error");
    }
}

function initDetailModalActions() {
    document.querySelectorAll(".star-rating-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
            updateStarButtons(Number(btn.getAttribute("data-star")));
        });
    });

    document.getElementById("btnShowReopen")?.addEventListener("click", () => {
        document.getElementById("tdReopenForm").hidden = false;
    });

    let restoreDetailAfterCancelDismiss = false;
    const detailModalEl = document.getElementById("ticketDetailModal");
    const cancelModalEl = document.getElementById("cancelTicketConfirmModal");

    cancelModalEl?.addEventListener("shown.bs.modal", () => {
        document.getElementById("tdCancelReason")?.focus();
    });

    cancelModalEl?.addEventListener("hidden.bs.modal", () => {
        if (restoreDetailAfterCancelDismiss && state.activeDetailTicket) {
            restoreDetailAfterCancelDismiss = false;
            bootstrap.Modal.getOrCreateInstance(detailModalEl).show();
        }
    });

    document.getElementById("btnCancelTicket")?.addEventListener("click", () => {
        const ticket = state.activeDetailTicket;
        if (!ticket) return;

        document.getElementById("cancelConfirmCode").textContent = ticket.ticket_code || "";
        document.getElementById("cancelConfirmAsset").textContent = ticket.asset
            ? `${ticket.ticket_code} (${ticket.asset})`
            : (ticket.ticket_code || "this ticket");
        document.getElementById("tdCancelReason").value = "";
        hideFeedback("cancelModalFeedback");

        restoreDetailAfterCancelDismiss = true;
        const cancelModal = bootstrap.Modal.getOrCreateInstance(cancelModalEl);
        if (detailModalEl?.classList.contains("show")) {
            detailModalEl.addEventListener("hidden.bs.modal", () => {
                cancelModal.show();
            }, { once: true });
            bootstrap.Modal.getOrCreateInstance(detailModalEl).hide();
        } else {
            cancelModal.show();
        }
    });

    document.getElementById("btnConfirmCancelTicket")?.addEventListener("click", async function () {
        if (!state.activeDetailTicket) return;
        const oldStatus = state.activeDetailTicket.status;
        const reason = document.getElementById("tdCancelReason").value.trim() || "Cancelled by reporter.";
        hideFeedback("cancelModalFeedback");
        setButtonLoading(this, true, "Yes, Cancel Ticket");
        try {
            const updated = await ticketService.cancelTicket(
                state.session.accessToken,
                state.activeDetailTicket.id,
                reason
            );
            restoreDetailAfterCancelDismiss = false;
            applyTicketMutationToUi(updated, { oldStatus });
            bootstrap.Modal.getOrCreateInstance(cancelModalEl).hide();
            showToast(`Ticket ${updated.ticket_code} cancelled.`, "info");
            emitLiveSync("tickets");
            Promise.all([loadDashboardFeed(), loadMyTickets(), loadAlerts()]);
        } catch (err) {
            showFeedback("cancelModalFeedback", err.message || "Unable to cancel ticket.", "error");
        } finally {
            setButtonLoading(this, false, "Yes, Cancel Ticket");
        }
    });

    document.getElementById("btnSubmitFeedback")?.addEventListener("click", async function () {
        if (!state.activeDetailTicket) return;
        const oldStatus = state.activeDetailTicket.status;
        const remarks = document.getElementById("tdFeedbackRemarks").value.trim() || null;
        setButtonLoading(this, true, "Confirm Fixed & Close");
        try {
            const updated = await ticketService.submitFeedback(
                state.session.accessToken,
                state.activeDetailTicket.id,
                {
                    rating: state.selectedRating,
                    confirmClose: true,
                    remarks,
                }
            );
            applyTicketMutationToUi(updated, { oldStatus });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("ticketDetailModal")).hide();
            showToast("Thank you for confirming the repair!", "success");
            emitLiveSync("tickets");
            Promise.all([loadDashboardFeed(), loadMyTickets(), loadAlerts()]);
        } catch (err) {
            showFeedback("tdActionFeedback", err.message || "Unable to submit feedback.", "error");
        } finally {
            setButtonLoading(this, false, "Confirm Fixed & Close");
        }
    });

    document.getElementById("btnConfirmReopen")?.addEventListener("click", async function () {
        if (!state.activeDetailTicket) return;
        const oldStatus = state.activeDetailTicket.status;
        const reason = document.getElementById("tdReopenReason").value.trim();
        if (reason.length < 5) {
            showFeedback("tdActionFeedback", "Please explain why the issue still persists (at least 5 characters).", "error");
            return;
        }
        setButtonLoading(this, true, "Submit Reopen");
        try {
            const updated = await ticketService.reopenTicket(
                state.session.accessToken,
                state.activeDetailTicket.id,
                reason
            );
            applyTicketMutationToUi(updated, { oldStatus });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("ticketDetailModal")).hide();
            showToast("Ticket reopened for maintenance attention.", "info");
            emitLiveSync("tickets");
            Promise.all([loadDashboardFeed(), loadMyTickets(), loadAlerts()]);
        } catch (err) {
            showFeedback("tdActionFeedback", err.message || "Unable to reopen ticket.", "error");
        } finally {
            setButtonLoading(this, false, "Submit Reopen");
        }
    });
}

function initFiltersAndNavigation() {
    const appEl = document.querySelector(".dashboard-app");
    document.getElementById("sidebarBrandToggle")?.addEventListener("click", () => {
        appEl?.classList.toggle("sidebar-expanded");
    });

    document.querySelectorAll("[data-view-target]").forEach((link) => {
        link.addEventListener("click", (e) => {
            e.preventDefault();
            switchView(link.getAttribute("data-view-target"));
        });
    });

    document.querySelectorAll("[data-mobile-view]").forEach((link) => {
        link.addEventListener("click", (e) => {
            e.preventDefault();
            switchView(link.getAttribute("data-mobile-view"));
        });
    });

    document.getElementById("btnReportProblem")?.addEventListener("click", () => switchView("viewReport"));

    document.getElementById("btnBackToDash")?.addEventListener("click", () => switchView("viewDashboard"));
    document.getElementById("viewAllLink")?.addEventListener("click", (e) => {
        e.preventDefault();
        switchView("viewTickets");
    });

    document.querySelectorAll("#viewTickets .filter-pill").forEach((pill) => {
        pill.addEventListener("click", () => {
            document.querySelectorAll("#viewTickets .filter-pill").forEach((p) => p.classList.remove("active"));
            pill.classList.add("active");
            state.statusFilter = pill.getAttribute("data-filter") || "all";
            loadMyTickets();
        });
    });

    document.querySelectorAll(".alert-filter-pill").forEach((pill) => {
        pill.addEventListener("click", () => {
            document.querySelectorAll(".alert-filter-pill").forEach((p) => p.classList.remove("active"));
            pill.classList.add("active");
            state.alertFilter = pill.getAttribute("data-alert-filter") || "all";
            renderAlerts();
        });
    });

    document.getElementById("btnMarkAllAlertsRead")?.addEventListener("click", markAllAlertsRead);

    let searchTimer = null;
    document.getElementById("myTicketsSearch")?.addEventListener("input", (e) => {
        clearTimeout(searchTimer);
        state.searchQuery = e.target.value;
        searchTimer = setTimeout(() => loadMyTickets(), 300);
    });

    // Profile -> Edit Display Name
    document.getElementById("profileNameForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("profileNameFeedback");

        const firstName = document.getElementById("userFirstNameInput")?.value.trim() || "";
        const middleName = document.getElementById("userMiddleNameInput")?.value.trim() || null;
        const lastName = document.getElementById("userLastNameInput")?.value.trim() || "";
        if (!firstName || !lastName) {
            showFeedback("profileNameFeedback", "First name and last name are required.", "error");
            return;
        }

        const btn = document.getElementById("btnSaveUserName");
        setButtonLoading(btn, true, "Save Name");
        try {
            const updatedProfile = await authService.updateUserName(state.session.accessToken, {
                firstName,
                middleName,
                lastName,
            });
            state.session.profile = updatedProfile;
            updatePortalProfile("user", updatedProfile);
            renderProfileUi(updatedProfile);
            emitLiveSync("profile");
            showFeedback("profileNameFeedback", "Display name updated.", "success");
            showToast("Name updated successfully.", "success");
        } catch (err) {
            showFeedback("profileNameFeedback", err.message || "Failed to update name.", "error");
        } finally {
            setButtonLoading(btn, false, "Save Name");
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

    const handleLogout = async (e) => {
        e.preventDefault();
        await authService.logout(state.session.accessToken, "user");
        clearPortalSession("user");
        broadcastPortalLogout("user", "logout");
        window.location.href = "login.html";
    };
    document.getElementById("navLogout")?.addEventListener("click", handleLogout);
    document.getElementById("mobileLogoutBtn")?.addEventListener("click", handleLogout);
    document.getElementById("profileMobileLogoutBtn")?.addEventListener("click", handleLogout);
}

document.addEventListener("DOMContentLoaded", async () => {
    const session = requirePortalSession("user", "login.html");
    if (!session) return;
    state.session = session;

    renderProfileUi(session.profile);
    loadReadAlertIds();
    initFiltersAndNavigation();
    initReportForm();
    initDetailModalActions();

    const verifyProfilePromise = authService
        .getMe(session.accessToken)
        .then((fresh) => {
            if (!fresh.profile_completed || !fresh.school_id) {
                window.location.replace("login.html?needs_school_id=1");
                return false;
            }
            updatePortalProfile("user", fresh);
            state.session.profile = fresh;
            renderProfileUi(fresh);
            return true;
        })
        .catch((err) => {
            if (err?.code === "SESSION_EXPIRED") return false;
            expirePortalSession("user", { broadcast: true, loginPath: "login.html" });
            return false;
        });

    await Promise.all([verifyProfilePromise, loadDashboardFeed(), loadAlerts(), loadCategories(), loadLocations()]);

    // Auto-sync across views on tab focus, cross-tab updates & gentle 6s polling
    const syncLive = () => {
        if (document.visibilityState !== "visible") return;
        loadAlerts({ silent: true });
        if (state.activeView === "viewDashboard") loadDashboardFeed({ silent: true });
        else if (state.activeView === "viewTickets") loadMyTickets({ silent: true });
    };
    document.addEventListener("visibilitychange", syncLive);
    window.addEventListener("focus", syncLive);
    onLiveSync(() => {
        loadAlerts({ silent: true });
        if (state.activeView === "viewDashboard") loadDashboardFeed({ silent: true });
        else if (state.activeView === "viewTickets") loadMyTickets({ silent: true });
    });
    setInterval(syncLive, 6000);
});

