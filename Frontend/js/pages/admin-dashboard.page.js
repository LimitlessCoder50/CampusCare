/**
 * CampusCare V1 — Administrator Control Center Page Controller (Phase 5)
 */

import {
    broadcastPortalLogout,
    clearPortalSession,
    expirePortalSession,
    requirePortalSession,
    updatePortalProfile,
} from "../core/session.js?v=20261202c";
import {
    emitLiveSync,
    formatDisplayName,
    getInitials,
    hideFeedback,
    onLiveSync,
    renderStatSkeletons,
    renderTableSkeleton,
    safeMediaUrl,
    setButtonLoading,
    showFeedback,
    showToast,
} from "../core/ui.js?v=20261202n";
import { adminService } from "../services/admin.service.js?v=20261202p";
import { authService } from "../services/auth.service.js?v=20261202c";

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
    activeView: "viewOverview",
    categories: [],
    maintenanceList: [],
    ticketStatus: "all",
    ticketCategoryId: "",
    ticketSearch: "",
    userRoleFilter: "all",
    unifiedUserSearch: "",
    activeTicket: null,
    editingMaintId: null,
    editingOffice: null,
    editingCatId: null,
    editingDeptId: null,
    editingBuildingId: null,
    editingRoomId: null,
    roomParentBuildingId: null,
    roomParentBuildingName: "",
    pendingRooms: [],
    roomExistingKeys: new Set(),
    logTab: "notifications",
    charts: {
        status: null,
        category: null,
        building: null,
        monthly: null,
    },
};

function fmtDate(iso) {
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

function fmtStatus(st) {
    if (!st) return "—";
    return STATUS_LABELS[st] || String(st).replace(/_/g, " ");
}

function truncateText(text, max = 65) {
    const clean = String(text || "").trim();
    if (!clean) return "";
    return clean.length > max ? `${clean.slice(0, max - 1)}…` : clean;
}

function formatAuditDetails(action, metadata) {
    const m = metadata && typeof metadata === "object" ? metadata : {};
    switch (action) {
        case "ADMIN_SMS_TEST":
            return `Test SMS ${m.status || "dispatched"} to ${m.recipient_masked || "recipient"}`;
        case "EMAIL_DISPATCHED":
            return `Email ${m.status || "sent"} to ${m.recipient_address || "recipient"}${m.subject ? ` — ${truncateText(m.subject, 55)}` : ""}`;
        case "MAINTENANCE_INVITED":
            return `Invited ${m.email || "technician"}`;
        case "MAINTENANCE_INVITE_RESENT":
            return `Resent invite to ${m.email || "technician"}`;
        case "MAINTENANCE_INVITE_REVOKED":
            return `Revoked invite for ${m.email || "technician"}`;
        case "PERSONNEL_ACTIVATED":
            return `Activated technician account${m.email ? ` (${m.email})` : ""}`;
        case "MAINTENANCE_UPDATED": {
            const parts = [];
            if (typeof m.is_active === "boolean") parts.push(m.is_active ? "Activated" : "Deactivated");
            if (typeof m.is_available === "boolean") parts.push(m.is_available ? "On Duty" : "Off Duty");
            if (Array.isArray(m.category_ids)) parts.push(`${m.category_ids.length} specialties`);
            return parts.length ? `Updated technician: ${parts.join(", ")}` : "Updated technician profile";
        }
        case "USER_STATUS_UPDATED":
            return `Account ${m.is_active ? "activated" : "suspended"}${m.email ? ` (${m.email})` : ""}`;
        case "USER_PROFILE_UPDATED": {
            const fullName = [m.first_name, m.middle_name, m.last_name].filter(Boolean).join(" ");
            return fullName ? `Updated display name to ${fullName}` : "Updated display name";
        }
        case "CATEGORY_CREATED":
            return `Added category "${m.name || "New category"}"`;
        case "CATEGORY_UPDATED": {
            const stateLabel = m.is_active === false ? " (inactive)" : m.is_active === true ? " (active)" : "";
            return `Updated category${m.name ? ` "${m.name}"` : ""}${stateLabel}`;
        }
        case "TICKET_CREATED": {
            const place = [m.building, m.room].filter(Boolean).join(" ");
            const item = m.asset || m.category || "issue";
            return `${m.ticket_code || "Ticket"} created — ${item}${place ? ` at ${place}` : ""}`;
        }
        case "TICKET_CLAIMED":
            return `${m.ticket_code || "Ticket"} acknowledged / claimed`;
        case "TICKET_AUTO_ROUTED_ON_DUTY":
            return `${m.ticket_code || "Ticket"} auto-routed to ${m.assigned_to_name || "technician"} (on duty)`;
        case "TICKET_STATUS_UPDATED":
        case "TICKET_RESOLVED":
            return `${m.ticket_code || "Ticket"}: ${fmtStatus(m.old_status)} → ${fmtStatus(m.new_status)}${m.has_resolution_photo ? " (with proof photo)" : ""}`;
        case "TICKET_FEEDBACK_SUBMITTED":
            return `Rated ${m.rating || "—"}/5${m.new_status === "closed" ? " and closed ticket" : ""}`;
        case "TICKET_AUTO_CONFIRMED":
            return `${m.ticket_code || "Ticket"} auto-confirmed & closed after ${m.auto_confirm_days || 3} days`;
        case "TICKET_REOPENED":
            return m.reason ? `Reopened: "${truncateText(m.reason)}"` : "Ticket reopened by reporter";
        case "TICKET_CANCELLED_BY_USER":
            return m.reason ? `Cancelled: "${truncateText(m.reason)}"` : "Cancelled by reporter";
        case "ADMIN_TICKET_OVERRIDE":
            return `${m.ticket_code || "Ticket"}: ${m.override_action || "updated"} (${fmtStatus(m.old_status)} → ${fmtStatus(m.new_status)})`;
        case "TICKET_ROUTING_DISPATCHED":
        case "TICKET_REOPEN_DISPATCHED":
            return `${m.ticket_code || "Ticket"} alert sent (SMS: ${m.sms_sent || 0}, Email: ${m.email_fallback || 0})`;
        case "ROUTING_NO_AVAILABLE_PERSONNEL":
            return `${m.ticket_code || "Ticket"} (${m.category_name || "category"}): no active technician available`;
        case "NOTIFICATION_FAILOVER_EMAIL":
        case "NOTIFICATION_RESENT":
            return `Sent via ${m.channel || "email"}${m.recipient_address ? ` to ${m.recipient_address}` : ""}`;
        case "USER_REGISTRATION_OTP_SENT":
            return `Verification code sent to ${m.email || "user"}`;
        case "USER_REGISTERED_OTP":
            return `Registered with email OTP (${m.email || "user"})`;
        case "USER_REGISTERED_GOOGLE":
        case "USER_LOGIN_GOOGLE":
            return `Google sign-in (${m.email || "user"})`;
        case "USER_SCHOOL_ID_COMPLETED":
            return `Saved School ID ${m.school_id || ""}`.trim();
        case "PASSWORD_RESET_COMPLETED":
            return `Password changed${m.email ? ` (${m.email})` : ""}`;
        case "MAINTENANCE_AVAILABILITY_UPDATED":
            return `Set status to ${m.is_available ? "On Duty" : "Off Duty"}`;
        case "MAINTENANCE_PROFILE_UPDATED":
            return `Updated contact details${m.department ? ` (${m.department})` : ""}`;
        case "OFFICE_STAFF_INVITED":
            return `Invited ${m.email || "staff"} (${m.role || "office"})`;
        case "OFFICE_INVITE_RESENT":
            return `Resent invite to ${m.email || "staff"}`;
        case "OFFICE_INVITE_REVOKED":
            return `Revoked invite for ${m.email || "staff"}`;
        case "OFFICE_STAFF_ACTIVATED":
            return `Activated ${m.role || "office"} account${m.email ? ` (${m.email})` : ""}`;
        case "OFFICE_STAFF_UPDATED":
            return `Updated ${m.role || "office"} account${typeof m.is_active === "boolean" ? (m.is_active ? " (active)" : " (inactive)") : ""}`;
        case "DEPARTMENT_CREATED":
            return `Added department ${m.code || ""} — ${m.name || ""}`.trim();
        case "DEPARTMENT_UPDATED":
            return `Updated department ${m.code || m.name || ""}`.trim();
        case "SPARE_PART_CREATED":
        case "SPARE_PART_UPDATED":
            return `Spare part ${m.sku || m.name || ""} (qty: ${m.quantity_on_hand ?? "—"})`;
        case "ASSET_CREATED":
        case "ASSET_UPDATED":
            return `Asset ${m.asset_tag || m.name || ""}`.trim();
        case "PARTS_REQUEST_CREATED":
            return `${m.request_code || "Parts req"} for ${m.ticket_code || "ticket"}: ${m.item_name || ""}`;
        case "PARTS_REQUEST_ISSUED":
            return `Issued ${m.request_code || "parts"}${m.quantity ? ` (×${m.quantity})` : ""}`;
        case "PARTS_REQUEST_ESCALATED":
            return `Escalated ${m.request_code || "request"} to Budget Office${m.budget_code ? ` (${m.budget_code})` : ""}`;
        case "PARTS_REQUEST_RECEIVED":
            return `Received ${m.request_code || "items"} at Supply Office`;
        case "BUDGET_ALLOCATION_UPSERTED":
            return `Department budget FY ${m.fiscal_year || ""}: PHP ${m.allocated_amount ?? "—"}`;
        case "BUDGET_REQUEST_APPROVED":
            return `Approved ${m.budget_code || "request"} (PHP ${m.approved_amount ?? "—"})`;
        case "BUDGET_REQUEST_REJECTED":
            return `Declined ${m.budget_code || "request"}`;
        case "BUDGET_REQUEST_ORDERED":
            return `Ordered ${m.budget_code || "request"}${m.po_reference ? ` (PO: ${m.po_reference})` : ""}`;
        default: {
            const entries = Object.entries(m)
                .filter(([, v]) => v !== null && v !== undefined && v !== "")
                .map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`);
            return entries.length ? truncateText(entries.join(" · "), 90) : "—";
        }
    }
}

function makePill(text, cls) {
    const span = document.createElement("span");
    span.className = `status-pill ${cls}`;
    span.textContent = text;
    return span;
}

function renderEmptyRow(tbody, colSpan, message) {
    tbody.innerHTML = "";
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = colSpan;
    td.className = "text-center text-muted py-4";
    td.textContent = message;
    tr.appendChild(td);
    tbody.appendChild(tr);
}

function renderProfileUi(profile) {
    const displayName = formatDisplayName(profile, "Admin");
    const initials = getInitials(profile, "A");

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
}

function switchView(viewId) {
    state.activeView = viewId;
    document.querySelectorAll(".dash-view").forEach((v) => {
        v.hidden = v.id !== viewId;
    });
    document.querySelectorAll("[data-view-target]").forEach((link) => {
        link.classList.toggle("active", link.getAttribute("data-view-target") === viewId);
    });
    document.querySelectorAll("[data-mobile-view]").forEach((tab) => {
        tab.classList.toggle("active", tab.getAttribute("data-mobile-view") === viewId);
    });

    if (viewId === "viewOverview") loadAnalytics();
    if (viewId === "viewTickets") loadTickets();
    if (viewId === "viewUsers") loadUnifiedUsers();
    if (viewId === "viewCategories") {
        loadCategories();
        loadDepartments();
        loadBuildings();
    }
    if (viewId === "viewLogs") loadLogs();
}

// ── 1. Overview & Chart.js Analytics ────────────────────────────────────────

function destroyChart(key) {
    if (state.charts[key]) {
        state.charts[key].destroy();
        state.charts[key] = null;
    }
}

function renderCharts(data) {
    if (typeof Chart === "undefined") return;

    const statusEl = document.getElementById("chartByStatus");
    const catEl = document.getElementById("chartByCategory");
    const bldgEl = document.getElementById("chartByBuilding");
    const monthEl = document.getElementById("chartMonthlyTrend");

    destroyChart("status");
    destroyChart("category");
    destroyChart("building");
    destroyChart("monthly");

    if (statusEl) {
        state.charts.status = new Chart(statusEl, {
            type: "doughnut",
            data: {
                labels: (data.by_status || []).map((x) => x.label),
                datasets: [{
                    data: (data.by_status || []).map((x) => x.count),
                    backgroundColor: ["#F59E0B", "#EA580C", "#4F46E5", "#16A34A", "#64748B", "#DC2626"],
                    borderWidth: 2,
                    borderColor: "#FFFFFF",
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { position: "bottom" } },
            },
        });
    }

    if (catEl) {
        state.charts.category = new Chart(catEl, {
            type: "bar",
            data: {
                labels: (data.by_category || []).map((x) => x.label),
                datasets: [{
                    label: "Tickets",
                    data: (data.by_category || []).map((x) => x.count),
                    backgroundColor: "#6B0F1A",
                    borderRadius: 6,
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { display: false } },
                scales: { y: { beginAtZero: true, ticks: { precision: 0 } } },
            },
        });
    }

    if (bldgEl) {
        state.charts.building = new Chart(bldgEl, {
            type: "bar",
            data: {
                labels: (data.by_building || []).map((x) => x.label),
                datasets: [{
                    label: "Tickets",
                    data: (data.by_building || []).map((x) => x.count),
                    backgroundColor: "#D4AF37",
                    borderRadius: 6,
                }],
            },
            options: {
                indexAxis: "y",
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { display: false } },
                scales: { x: { beginAtZero: true, ticks: { precision: 0 } } },
            },
        });
    }

    if (monthEl) {
        state.charts.monthly = new Chart(monthEl, {
            type: "line",
            data: {
                labels: (data.monthly_trend || []).map((x) => x.label),
                datasets: [{
                    label: "Tickets Filed",
                    data: (data.monthly_trend || []).map((x) => x.count),
                    borderColor: "#6B0F1A",
                    backgroundColor: "rgba(107, 15, 26, 0.12)",
                    fill: true,
                    tension: 0.3,
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { display: false } },
                scales: { y: { beginAtZero: true, ticks: { precision: 0 } } },
            },
        });
    }
}

function setChartSkeletonsVisible(visible) {
    document.querySelectorAll("#viewOverview .chart-skeleton").forEach((el) => {
        el.hidden = !visible;
    });
}

async function loadAnalytics({ silent = false } = {}) {
    if (!silent) {
        renderStatSkeletons([
            "kpiTotalTickets",
            "kpiPendingTickets",
            "kpiCompletedTickets",
            "kpiTotalUsers",
            "kpiTotalMaintenance",
            "kpiSmsSent",
        ]);
        setChartSkeletonsVisible(true);
    }
    try {
        const res = await adminService.getAnalytics(state.session.accessToken);
        const k = res.kpis || {};
        document.getElementById("kpiTotalTickets").textContent = String(k.total_tickets || 0);
        document.getElementById("kpiOpenTickets").textContent = String(k.open_tickets || 0);
        document.getElementById("kpiPendingTickets").textContent = String(k.pending || 0);
        document.getElementById("kpiInProgressTickets").textContent = String(k.in_progress || 0);
        document.getElementById("kpiOnHoldTickets").textContent = String(k.on_hold || 0);
        document.getElementById("kpiCompletedTickets").textContent = String((k.resolved || 0) + (k.closed || 0));
        document.getElementById("kpiAvgResolution").textContent =
            k.avg_resolution_hours !== null && k.avg_resolution_hours !== undefined
                ? `${k.avg_resolution_hours} hrs`
                : "—";
        document.getElementById("kpiTotalUsers").textContent = String(k.total_users || 0);
        document.getElementById("kpiTotalMaintenance").textContent = String(k.total_maintenance || 0);
        document.getElementById("kpiAvailMaintenance").textContent = String(k.available_maintenance || 0);
        document.getElementById("kpiSmsSent").textContent = String(k.sms_sent_count || 0);
        document.getElementById("kpiEmailFallback").textContent = String(k.email_fallback_count || 0);
        document.getElementById("kpiNotifFailed").textContent = String(k.failed_notifications_count || 0);

        setChartSkeletonsVisible(false);
        renderCharts(res);
    } catch (err) {
        setChartSkeletonsVisible(false);
        showToast(err.message || "Unable to load analytics.", "error");
    }
}

// ── 2. Categories & Shared Selectors ────────────────────────────────────────

async function loadCategories({ silent = false } = {}) {
    const tbody = document.getElementById("adminCategoriesBody");
    if (!silent) renderTableSkeleton(tbody, { rows: 5, cols: 4 });
    try {
        const cats = await adminService.listCategories(state.session.accessToken);
        state.categories = cats;

        // Sync category filter select in Tickets view
        const filterSel = document.getElementById("adminTicketCatFilter");
        if (filterSel) {
            const prev = filterSel.value;
            filterSel.innerHTML = `<option value="">All Categories</option>`;
            cats.forEach((c) => {
                const opt = document.createElement("option");
                opt.value = String(c.id);
                opt.textContent = c.name;
                filterSel.appendChild(opt);
            });
            filterSel.value = prev;
        }

        if (!tbody) return;
        tbody.innerHTML = "";
        if (!cats.length) {
            renderEmptyRow(tbody, 5, "No categories found.");
            return;
        }

        cats.forEach((cat) => {
            const tr = document.createElement("tr");

            const tdId = document.createElement("td");
            tdId.className = "fw-bold text-muted";
            tdId.textContent = `#${cat.id}`;

            const tdName = document.createElement("td");
            tdName.className = "fw-bold";
            tdName.textContent = cat.name;

            const tdDesc = document.createElement("td");
            tdDesc.className = "text-muted";
            tdDesc.textContent = cat.description || "—";

            const tdStatus = document.createElement("td");
            tdStatus.appendChild(
                makePill(
                    cat.is_active ? "Active" : "Inactive",
                    cat.is_active ? "status-active-acct" : "status-inactive-acct"
                )
            );

            const tdAct = document.createElement("td");
            tdAct.className = "text-end";
            const editBtn = document.createElement("button");
            editBtn.type = "button";
            editBtn.className = "btn-table-act";
            editBtn.textContent = "Edit";
            editBtn.addEventListener("click", () => openCategoryModal(cat));
            tdAct.appendChild(editBtn);

            tr.append(tdId, tdName, tdDesc, tdStatus, tdAct);
            tbody.appendChild(tr);
        });
    } catch (err) {
        if (tbody) renderEmptyRow(tbody, 5, err.message || "Failed to load categories.");
    }
}

function renderCategoryCheckboxes(containerId, selectedIds = []) {
    const wrap = document.getElementById(containerId);
    if (!wrap) return;
    wrap.innerHTML = "";
    const chosen = new Set(selectedIds.map(Number));

    state.categories
        .filter((c) => c.is_active || chosen.has(Number(c.id)))
        .forEach((cat) => {
            const label = document.createElement("label");
            label.className = "specialty-check-chip";
            const cb = document.createElement("input");
            cb.type = "checkbox";
            cb.value = String(cat.id);
            cb.checked = chosen.has(Number(cat.id));
            const txt = document.createTextNode(cat.name);
            label.append(cb, txt);
            wrap.appendChild(label);
        });
}

function openCategoryModal(cat = null) {
    state.editingCatId = cat ? cat.id : null;
    hideFeedback("categoryFeedback");
    document.getElementById("categoryModalTitle").textContent = cat ? `Edit Category #${cat.id}` : "Add Problem Category";
    document.getElementById("catNameInput").value = cat ? cat.name : "";
    document.getElementById("catDescInput").value = cat?.description || "";
    const activeWrap = document.getElementById("catActiveWrap");
    activeWrap.hidden = !cat;
    document.getElementById("catActiveCheck").checked = cat ? Boolean(cat.is_active) : true;
    bootstrap.Modal.getOrCreateInstance(document.getElementById("categoryModal")).show();
}

async function loadDepartments({ silent = false } = {}) {
    const tbody = document.getElementById("adminDepartmentsBody");
    if (!tbody) return;
    if (!silent) renderTableSkeleton(tbody, { rows: 4, cols: 5 });
    try {
        const depts = await adminService.listDepartments(state.session.accessToken);
        tbody.innerHTML = "";
        if (!depts.length) {
            renderEmptyRow(tbody, 4, "No campus departments configured yet.");
            return;
        }
        depts.forEach((dept) => {
            const tr = document.createElement("tr");

            const tdCode = document.createElement("td");
            tdCode.className = "fw-bold";
            tdCode.textContent = dept.code;

            const tdName = document.createElement("td");
            tdName.className = "fw-semibold";
            tdName.textContent = dept.name;

            const tdStatus = document.createElement("td");
            tdStatus.appendChild(
                makePill(
                    dept.is_active ? "Active" : "Inactive",
                    dept.is_active ? "status-active-acct" : "status-inactive-acct"
                )
            );

            const tdAct = document.createElement("td");
            tdAct.className = "text-end";
            const editBtn = document.createElement("button");
            editBtn.type = "button";
            editBtn.className = "btn-table-act";
            editBtn.textContent = "Edit";
            editBtn.addEventListener("click", () => openDepartmentModal(dept));
            tdAct.appendChild(editBtn);

            tr.append(tdCode, tdName, tdStatus, tdAct);
            tbody.appendChild(tr);
        });
    } catch (err) {
        renderEmptyRow(tbody, 4, err.message || "Failed to load departments.");
    }
}

function openDepartmentModal(dept = null) {
    state.editingDeptId = dept ? dept.id : null;
    hideFeedback("departmentFeedback");
    document.getElementById("departmentModalTitle").textContent = dept
        ? `Edit Department (${dept.code})`
        : "Add Campus Department";
    document.getElementById("deptCodeInput").value = dept ? dept.code : "";
    document.getElementById("deptNameInput").value = dept ? dept.name : "";
    document.getElementById("deptActiveWrap").hidden = !dept;
    document.getElementById("deptActiveCheck").checked = dept ? Boolean(dept.is_active) : true;
    bootstrap.Modal.getOrCreateInstance(document.getElementById("departmentModal")).show();
}

async function loadBuildings({ silent = false } = {}) {
    const tbody = document.getElementById("adminBuildingsBody");
    if (!tbody) return;
    if (!silent) renderTableSkeleton(tbody, { rows: 4, cols: 5 });
    try {
        const buildings = await adminService.listBuildings(state.session.accessToken);
        tbody.innerHTML = "";
        if (!buildings.length) {
            renderEmptyRow(tbody, 5, "No campus buildings configured yet.");
            return;
        }
        buildings.forEach((bldg) => {
            const tr = document.createElement("tr");

            const tdCode = document.createElement("td");
            tdCode.className = "fw-bold";
            tdCode.textContent = bldg.code || "—";

            const tdName = document.createElement("td");
            tdName.className = "fw-semibold";
            tdName.textContent = bldg.name;

            const tdRooms = document.createElement("td");
            const roomsWrap = document.createElement("div");
            roomsWrap.className = "d-flex flex-wrap align-items-center gap-1";
            (bldg.rooms || []).forEach((room) => {
                const chip = document.createElement("span");
                chip.className = room.is_active
                    ? "badge rounded-pill text-bg-light border text-dark d-inline-flex align-items-center gap-1"
                    : "badge rounded-pill text-bg-light border text-muted text-decoration-line-through d-inline-flex align-items-center gap-1";
                const lbl = document.createElement("span");
                lbl.style.cursor = "pointer";
                lbl.title = "Click to edit room";
                lbl.textContent = room.name;
                lbl.addEventListener("click", () => openRoomModal(bldg, room));

                const delBtn = document.createElement("button");
                delBtn.type = "button";
                delBtn.className = "btn-close";
                delBtn.style.fontSize = "0.55rem";
                delBtn.title = "Delete room";
                delBtn.setAttribute("aria-label", `Delete ${room.name}`);
                delBtn.addEventListener("click", async (ev) => {
                    ev.stopPropagation();
                    if (!window.confirm(`Delete room "${room.name}" from ${bldg.name}?`)) return;
                    try {
                        await adminService.deleteRoom(state.session.accessToken, room.id);
                        showToast(`Room "${room.name}" deleted.`, "success");
                        emitLiveSync("locations");
                        await loadBuildings();
                    } catch (err) {
                        showToast(err.message || "Failed to delete room.", "error");
                    }
                });
                chip.append(lbl, delBtn);
                roomsWrap.appendChild(chip);
            });
            const addRoomBtn = document.createElement("button");
            addRoomBtn.type = "button";
            addRoomBtn.className = "btn-table-act";
            addRoomBtn.textContent = "+ Rooms";
            addRoomBtn.title = "Add one or multiple rooms";
            addRoomBtn.addEventListener("click", () => openRoomModal(bldg, null));
            roomsWrap.appendChild(addRoomBtn);
            tdRooms.appendChild(roomsWrap);

            const tdStatus = document.createElement("td");
            tdStatus.appendChild(
                makePill(
                    bldg.is_active ? "Active" : "Inactive",
                    bldg.is_active ? "status-active-acct" : "status-inactive-acct"
                )
            );

            const tdAct = document.createElement("td");
            tdAct.className = "text-end text-nowrap";
            const editBtn = document.createElement("button");
            editBtn.type = "button";
            editBtn.className = "btn-table-act me-1";
            editBtn.textContent = "Edit";
            editBtn.addEventListener("click", () => openBuildingModal(bldg));

            const delBldgBtn = document.createElement("button");
            delBldgBtn.type = "button";
            delBldgBtn.className = "btn-table-act text-danger";
            delBldgBtn.textContent = "Delete";
            delBldgBtn.addEventListener("click", async () => {
                if (!window.confirm(`Delete building "${bldg.name}" and all its rooms?`)) return;
                try {
                    await adminService.deleteBuilding(state.session.accessToken, bldg.id);
                    showToast(`Building "${bldg.name}" deleted.`, "success");
                    emitLiveSync("locations");
                    await loadBuildings();
                } catch (err) {
                    showToast(err.message || "Failed to delete building.", "error");
                }
            });
            tdAct.append(editBtn, delBldgBtn);

            tr.append(tdCode, tdName, tdRooms, tdStatus, tdAct);
            tbody.appendChild(tr);
        });
    } catch (err) {
        renderEmptyRow(tbody, 5, err.message || "Failed to load buildings.");
    }
}

function openBuildingModal(bldg = null) {
    state.editingBuildingId = bldg ? bldg.id : null;
    hideFeedback("buildingFeedback");
    document.getElementById("buildingModalTitle").textContent = bldg
        ? `Edit Building (${bldg.name})`
        : "Add Campus Building";
    document.getElementById("buildingNameInput").value = bldg ? bldg.name : "";
    document.getElementById("buildingCodeInput").value = bldg?.code || "";
    document.getElementById("buildingActiveWrap").hidden = !bldg;
    document.getElementById("buildingActiveCheck").checked = bldg ? Boolean(bldg.is_active) : true;
    bootstrap.Modal.getOrCreateInstance(document.getElementById("buildingModal")).show();
}

const ROOM_ACRONYMS = new Set([
    "IT", "CR", "AVR", "HR", "ICT", "CS", "CE", "EE", "ME", "PE",
    "EVSU", "AC", "PC", "HVAC", "NSTP", "ROTC", "OSAS", "MIS", "DRRM", "TVET", "VIP",
]);
const ROOM_SMALL_WORDS = new Set(["of", "and", "in", "at", "on", "to", "for", "the"]);

function formatRoomPart(part, isFirst) {
    if (!part) return "";
    const ordMatch = /^(\d+)(st|nd|rd|th)$/i.exec(part);
    if (ordMatch) return `${ordMatch[1]}${ordMatch[2].toLowerCase()}`;
    const alnumMatch = /^(\d+)([A-Za-z]+)$/.exec(part);
    if (alnumMatch) return `${alnumMatch[1]}${alnumMatch[2].toUpperCase()}`;
    const upper = part.toUpperCase();
    if (ROOM_ACRONYMS.has(upper)) return upper;
    if (!isFirst && ROOM_SMALL_WORDS.has(part.toLowerCase())) return part.toLowerCase();
    if (part.length === 1 && /^[A-Za-z]$/.test(part)) return upper;
    return part[0].toUpperCase() + part.slice(1).toLowerCase();
}

function normalizeRoomName(raw) {
    let text = String(raw || "").replace(/\s+/g, " ").trim();
    if (!text) return "";
    text = text.replace(/^(?:rm\.?|room)(?=\s*\d)/i, "Room ");
    text = text.replace(/([A-Za-z])(\d)/g, "$1 $2");
    text = text.replace(/\s*-\s*/g, "-");
    text = text.replace(/\s+/g, " ").trim();
    return text
        .split(" ")
        .map((token, idx) =>
            token.includes("-")
                ? token
                      .split("-")
                      .map((sp, j) => formatRoomPart(sp, idx === 0 && j === 0))
                      .join("-")
                : formatRoomPart(token, idx === 0)
        )
        .join(" ");
}

function parseRoomInputList(raw) {
    return String(raw || "")
        .split(/[\n,;]+/)
        .map((s) => normalizeRoomName(s))
        .filter(Boolean);
}

function getRoomSubmitLabel() {
    if (state.editingRoomId) return "Save Room";
    const typed = parseRoomInputList(document.getElementById("roomQuickInput")?.value || "");
    const pendingKeys = new Set(state.pendingRooms.map((n) => n.toLowerCase()));
    let extraCount = 0;
    typed.forEach((n) => {
        const k = n.toLowerCase();
        if (!pendingKeys.has(k) && !state.roomExistingKeys.has(k)) {
            pendingKeys.add(k);
            extraCount += 1;
        }
    });
    const total = state.pendingRooms.length + extraCount;
    return total > 1 ? `Add ${total} Rooms` : "Add Room";
}

function renderPendingRoomQueue(skippedExisting = []) {
    const wrap = document.getElementById("roomQueueWrap");
    const chipsEl = document.getElementById("roomQueueChips");
    const countEl = document.getElementById("roomQueueCount");
    const hintEl = document.getElementById("roomDuplicateHint");
    const submitBtn = document.getElementById("btnSaveRoom");

    if (countEl) countEl.textContent = String(state.pendingRooms.length);
    if (wrap) wrap.hidden = state.pendingRooms.length === 0;
    if (chipsEl) {
        chipsEl.innerHTML = "";
        state.pendingRooms.forEach((name, idx) => {
            const chip = document.createElement("span");
            chip.className = "badge rounded-pill text-bg-light border text-dark d-inline-flex align-items-center gap-1 py-1 px-2";
            const txt = document.createElement("span");
            txt.textContent = name;
            const rmBtn = document.createElement("button");
            rmBtn.type = "button";
            rmBtn.className = "btn-close";
            rmBtn.style.fontSize = "0.52rem";
            rmBtn.setAttribute("aria-label", `Remove ${name}`);
            rmBtn.addEventListener("click", () => {
                state.pendingRooms.splice(idx, 1);
                renderPendingRoomQueue();
            });
            chip.append(txt, rmBtn);
            chipsEl.appendChild(chip);
        });
    }
    if (hintEl) {
        if (skippedExisting.length) {
            hintEl.textContent = `Already exists in this building (skipped): ${skippedExisting.slice(0, 5).join(", ")}${skippedExisting.length > 5 ? ` +${skippedExisting.length - 5} more` : ""}`;
            hintEl.hidden = false;
        } else {
            hintEl.textContent = "";
            hintEl.hidden = true;
        }
    }
    if (submitBtn && !state.editingRoomId) {
        submitBtn.textContent = getRoomSubmitLabel();
    }
}

function queueRoomNames(rawList) {
    hideFeedback("roomFeedback");
    const existingQueued = new Set(state.pendingRooms.map((n) => n.toLowerCase()));
    const skippedExisting = [];
    for (const raw of rawList) {
        const clean = normalizeRoomName(raw);
        if (!clean) continue;
        if (clean.length > 120) {
            showFeedback("roomFeedback", `"${clean.slice(0, 30)}…" exceeds 120 characters.`, "error");
            continue;
        }
        const key = clean.toLowerCase();
        if (state.roomExistingKeys.has(key)) {
            skippedExisting.push(clean);
            continue;
        }
        if (existingQueued.has(key)) continue;
        if (state.pendingRooms.length >= 100) {
            showFeedback("roomFeedback", "Maximum of 100 rooms can be added at once.", "error");
            break;
        }
        existingQueued.add(key);
        state.pendingRooms.push(clean);
    }
    renderPendingRoomQueue(skippedExisting);
}

function openRoomModal(bldg, room = null) {
    state.roomParentBuildingId = bldg.id;
    state.roomParentBuildingName = bldg.name;
    state.editingRoomId = room ? room.id : null;
    state.pendingRooms = [];
    state.roomExistingKeys = new Set((bldg.rooms || []).map((r) => String(r.name || "").trim().toLowerCase()));
    hideFeedback("roomFeedback");

    document.getElementById("roomModalTitle").textContent = room ? `Edit Room (${room.name})` : "Add Rooms";
    document.getElementById("roomBuildingLabel").textContent = bldg.name;

    const addFields = document.getElementById("roomAddFields");
    const editFields = document.getElementById("roomEditFields");
    if (addFields) addFields.hidden = Boolean(room);
    if (editFields) editFields.hidden = !room;

    if (room) {
        document.getElementById("roomNameInput").value = room.name || "";
        document.getElementById("roomActiveCheck").checked = Boolean(room.is_active);
        document.getElementById("btnSaveRoom").textContent = "Save Room";
    } else {
        document.getElementById("roomQuickInput").value = "";
        renderPendingRoomQueue();
    }

    const modalEl = document.getElementById("roomModal");
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    modalEl.addEventListener(
        "shown.bs.modal",
        () => {
            const focusTarget = room
                ? document.getElementById("roomNameInput")
                : document.getElementById("roomQuickInput");
            focusTarget?.focus();
        },
        { once: true }
    );
    modal.show();
}

// ── 3. All Tickets & Manual Override ────────────────────────────────────────

async function loadTickets({ silent = false } = {}) {
    const tbody = document.getElementById("adminTicketsBody");
    if (!silent) renderTableSkeleton(tbody, { rows: 6, cols: 7 });
    try {
        const tickets = await adminService.listTickets(state.session.accessToken, {
            status: state.ticketStatus,
            categoryId: state.ticketCategoryId || null,
            search: state.ticketSearch,
        });
        tbody.innerHTML = "";
        if (!tickets.length) {
            renderEmptyRow(tbody, 7, "No tickets match the current filter.");
            return;
        }

        tickets.forEach((t) => {
            const tr = document.createElement("tr");

            const tdCode = document.createElement("td");
            tdCode.className = "fw-bold";
            tdCode.style.color = "var(--dash-maroon)";
            tdCode.textContent = t.ticket_code;

            const tdAsset = document.createElement("td");
            const assetEl = document.createElement("div");
            assetEl.className = "fw-semibold";
            assetEl.textContent = t.asset;
            const locEl = document.createElement("small");
            locEl.className = "text-muted";
            locEl.textContent = `${t.building} · ${t.room}`;
            tdAsset.append(assetEl, locEl);

            const tdCat = document.createElement("td");
            tdCat.textContent = t.category_name;

            const tdRep = document.createElement("td");
            tdRep.textContent = t.reporter_school_id
                ? `${t.reporter_name} (${t.reporter_school_id})`
                : t.reporter_name;

            const tdAss = document.createElement("td");
            tdAss.textContent = t.assigned_to_name || "Unassigned";

            const tdSt = document.createElement("td");
            const safeStatus = Object.prototype.hasOwnProperty.call(STATUS_LABELS, t.status) ? t.status : "pending";
            tdSt.appendChild(makePill(STATUS_LABELS[t.status] || String(t.status || "Pending"), `status-${safeStatus}`));

            const tdAct = document.createElement("td");
            tdAct.className = "text-end";
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "btn-table-act";
            btn.textContent = "Inspect";
            btn.addEventListener("click", () => openAdminTicketModal(t.id));
            tdAct.appendChild(btn);

            tr.append(tdCode, tdAsset, tdCat, tdRep, tdAss, tdSt, tdAct);
            tbody.appendChild(tr);
        });
    } catch (err) {
        renderEmptyRow(tbody, 7, err.message || "Failed to load tickets.");
    }
}

async function openAdminTicketModal(ticketId) {
    const modalEl = document.getElementById("adminTicketModal");
    document.getElementById("atLoading").hidden = false;
    document.getElementById("atBody").hidden = true;
    hideFeedback("atFeedback");
    bootstrap.Modal.getOrCreateInstance(modalEl).show();

    try {
        if (!state.maintenanceList.length) {
            state.maintenanceList = await adminService.listMaintenance(state.session.accessToken);
        }
        const detail = await adminService.getTicketDetail(state.session.accessToken, ticketId);
        populateAdminTicketModal(detail);
        document.getElementById("atLoading").hidden = true;
        document.getElementById("atBody").hidden = false;
    } catch (err) {
        document.getElementById("atLoading").hidden = true;
        showFeedback("atFeedback", err.message || "Unable to load ticket detail.", "error");
    }
}

function populateAdminTicketModal(detail) {
    state.activeTicket = detail;
    hideFeedback("atFeedback");
    document.getElementById("atCode").textContent = detail.ticket_code;
    const sw = document.getElementById("atStatusWrap");
    sw.innerHTML = "";
    const safeDetailStatus = Object.prototype.hasOwnProperty.call(STATUS_LABELS, detail.status) ? detail.status : "pending";
    sw.appendChild(makePill(STATUS_LABELS[detail.status] || String(detail.status || "Pending"), `status-${safeDetailStatus}`));

    document.getElementById("atAsset").textContent = detail.asset;
    document.getElementById("atCategory").textContent = detail.category_name;
    document.getElementById("atReporter").textContent = detail.reporter_school_id
        ? `${detail.reporter_name} (${detail.reporter_school_id})`
        : detail.reporter_name;
    document.getElementById("atBuilding").textContent = detail.building;
    document.getElementById("atRoom").textContent = detail.room;
    document.getElementById("atAssignee").textContent = detail.assigned_to_name || "Unassigned";
    document.getElementById("atCreatedAt").textContent = fmtDate(detail.created_at);
    document.getElementById("atDescription").textContent = detail.description;

    const pWrap = document.getElementById("atPhotoWrap");
    const pImg = document.getElementById("atPhotoImg");
    const safePhotoUrl = safeMediaUrl(detail.photo_url);
    if (safePhotoUrl) {
        pImg.src = safePhotoUrl;
        pWrap.hidden = false;
    } else {
        pImg.removeAttribute("src");
        pWrap.hidden = true;
    }

    const rWrap = document.getElementById("atResPhotoWrap");
    const rImg = document.getElementById("atResPhotoImg");
    const safeResPhotoUrl = safeMediaUrl(detail.resolution_photo_url);
    if (safeResPhotoUrl) {
        rImg.src = safeResPhotoUrl;
        rWrap.hidden = false;
    } else {
        rImg.removeAttribute("src");
        rWrap.hidden = true;
    }

    const tl = document.getElementById("atTimeline");
    tl.innerHTML = "";
    (detail.updates || []).forEach((u) => {
        const li = document.createElement("li");
        li.className = "timeline-item";
        const dot = document.createElement("span");
        dot.className = "timeline-dot";
        const head = document.createElement("div");
        head.className = "fw-semibold small";
        head.textContent = `${STATUS_LABELS[u.new_status] || u.new_status} (${u.actor_role}) · ${fmtDate(u.created_at)}`;
        const rem = document.createElement("div");
        rem.className = "text-muted small";
        rem.textContent = u.remarks || "";
        li.append(dot, head, rem);
        tl.appendChild(li);
    });
}

// ── 4. Maintenance Personnel & Invitations ──────────────────────────────────

async function loadMaintenanceAndInvites({ silent = false } = {}) {
    const maintBody = document.getElementById("adminMaintBody");
    const invBody = document.getElementById("adminInvitesBody");
    if (!silent) {
        renderTableSkeleton(maintBody, { rows: 4, cols: 6 });
        renderTableSkeleton(invBody, { rows: 3, cols: 5 });
    }
    try {
        const [staff, invites] = await Promise.all([
            adminService.listMaintenance(state.session.accessToken, { search: state.unifiedUserSearch }),
            adminService.listInvitations(state.session.accessToken),
        ]);
        if (!state.unifiedUserSearch) state.maintenanceList = staff;

        maintBody.innerHTML = "";
        if (!staff.length) {
            renderEmptyRow(maintBody, 6, "No maintenance personnel found.");
        } else {
            staff.forEach((p) => {
                const tr = document.createElement("tr");

                const tdName = document.createElement("td");
                const nDiv = document.createElement("div");
                nDiv.className = "fw-bold";
                nDiv.textContent = p.display_name;
                const eDiv = document.createElement("small");
                eDiv.className = "text-muted d-block";
                eDiv.textContent = p.department ? `${p.email} · ${p.department}` : p.email;
                tdName.append(nDiv, eDiv);

                const tdSpecs = document.createElement("td");
                (p.specialties || []).forEach((s) => {
                    const b = document.createElement("span");
                    b.className = "spec-pill";
                    b.textContent = s.name;
                    tdSpecs.appendChild(b);
                });

                const tdChannel = document.createElement("td");
                const chBadge = document.createElement("span");
                if (p.phone_number) {
                    chBadge.className = "sms-ready-badge";
                    chBadge.innerHTML = `<i class="bi bi-phone"></i>`;
                    chBadge.appendChild(document.createTextNode(` ${p.phone_number} · SMS Ready`));
                } else {
                    chBadge.className = "gmail-fallback-badge";
                    chBadge.innerHTML = `<i class="bi bi-envelope"></i>`;
                    chBadge.appendChild(document.createTextNode(" Gmail Fallback"));
                }
                tdChannel.appendChild(chBadge);

                const tdDuty = document.createElement("td");
                tdDuty.appendChild(
                    makePill(
                        p.is_available ? "On Duty" : "Off Duty",
                        p.is_available ? "status-resolved" : "status-closed"
                    )
                );

                const tdAcct = document.createElement("td");
                tdAcct.appendChild(
                    makePill(
                        p.is_active ? "Active" : "Inactive",
                        p.is_active ? "status-active-acct" : "status-inactive-acct"
                    )
                );

                const tdAct = document.createElement("td");
                tdAct.className = "text-end";
                const btn = document.createElement("button");
                btn.type = "button";
                btn.className = "btn-table-act";
                btn.textContent = "Edit";
                btn.addEventListener("click", () => openEditMaintModal(p));
                tdAct.appendChild(btn);

                tr.append(tdName, tdSpecs, tdChannel, tdDuty, tdAcct, tdAct);
                maintBody.appendChild(tr);
            });
        }

        invBody.innerHTML = "";
        if (!invites.length) {
            renderEmptyRow(invBody, 6, "No invitations sent yet.");
        } else {
            invites.forEach((inv) => {
                const tr = document.createElement("tr");

                const tdEmail = document.createElement("td");
                tdEmail.className = "fw-semibold";
                tdEmail.textContent = inv.email;

                const tdCats = document.createElement("td");
                (inv.categories || []).forEach((c) => {
                    const b = document.createElement("span");
                    b.className = "spec-pill";
                    b.textContent = c.name;
                    tdCats.appendChild(b);
                });

                const tdDept = document.createElement("td");
                tdDept.textContent = inv.department || "—";

                const tdSt = document.createElement("td");
                const safeInvStatus = ["pending", "accepted", "expired", "revoked"].includes(inv.status) ? inv.status : "pending";
                tdSt.appendChild(makePill(inv.status, `status-${safeInvStatus}`));

                const tdExp = document.createElement("td");
                tdExp.className = "small text-muted";
                tdExp.textContent = fmtDate(inv.expires_at);

                const tdAct = document.createElement("td");
                tdAct.className = "text-end";
                if (inv.status !== "accepted") {
                    const resendBtn = document.createElement("button");
                    resendBtn.type = "button";
                    resendBtn.className = "btn-table-act me-1";
                    resendBtn.textContent = "Resend";
                    resendBtn.addEventListener("click", async () => {
                        await adminService.resendInvitation(state.session.accessToken, inv.id);
                        showToast(`Invitation resent to ${inv.email}.`, "success");
                        await loadMaintenanceAndInvites();
                    });
                    tdAct.appendChild(resendBtn);
                }
                if (inv.status === "pending") {
                    const revBtn = document.createElement("button");
                    revBtn.type = "button";
                    revBtn.className = "btn-table-act danger";
                    revBtn.textContent = "Revoke";
                    revBtn.addEventListener("click", async () => {
                        await adminService.revokeInvitation(state.session.accessToken, inv.id);
                        showToast("Invitation revoked.", "info");
                        await loadMaintenanceAndInvites();
                    });
                    tdAct.appendChild(revBtn);
                }

                tr.append(tdEmail, tdCats, tdDept, tdSt, tdExp, tdAct);
                invBody.appendChild(tr);
            });
        }
    } catch (err) {
        renderEmptyRow(maintBody, 6, err.message || "Failed to load workforce.");
    }
}

function openEditMaintModal(person) {
    state.editingMaintId = person.id;
    hideFeedback("editMaintFeedback");
    document.getElementById("editMaintIdentity").textContent = `${person.display_name} (${person.email})`;
    renderCategoryCheckboxes(
        "editMaintCategoryChecks",
        (person.specialties || []).map((s) => s.id)
    );
    document.getElementById("editMaintPhone").value = person.phone_number || "";
    document.getElementById("editMaintDept").value = person.department || "";
    document.getElementById("editMaintAvail").checked = Boolean(person.is_available);
    document.getElementById("editMaintActive").checked = Boolean(person.is_active);
    bootstrap.Modal.getOrCreateInstance(document.getElementById("editMaintModal")).show();
}

// ── 4B. Supply & Budget Office Personnel & Invitations ──────────────────────

const OFFICE_ROLE_LABELS = {
    supply_office: "Supply Office",
    budget_office: "Budget Office",
};

async function loadOfficesAndInvites({ silent = false } = {}) {
    const staffBody = document.getElementById("adminOfficesBody");
    const invBody = document.getElementById("adminOfficeInvitesBody");
    if (!staffBody || !invBody) return;
    if (!silent) {
        renderTableSkeleton(staffBody, { rows: 4, cols: 6 });
        renderTableSkeleton(invBody, { rows: 3, cols: 5 });
    }
    const roleFilter = ["supply_office", "budget_office"].includes(state.userRoleFilter)
        ? state.userRoleFilter
        : null;
    try {
        const [staff, invites] = await Promise.all([
            adminService.listOffices(state.session.accessToken, {
                role: roleFilter,
                search: state.unifiedUserSearch,
            }),
            adminService.listOfficeInvitations(state.session.accessToken, { role: roleFilter }),
        ]);

        staffBody.innerHTML = "";
        if (!staff.length) {
            renderEmptyRow(staffBody, 5, "No Supply or Budget Office staff found.");
        } else {
            staff.forEach((p) => {
                const tr = document.createElement("tr");

                const tdName = document.createElement("td");
                const nDiv = document.createElement("div");
                nDiv.className = "fw-bold";
                nDiv.textContent = p.display_name;
                const eDiv = document.createElement("small");
                eDiv.className = "text-muted d-block";
                eDiv.textContent = p.email;
                tdName.append(nDiv, eDiv);

                const tdRole = document.createElement("td");
                tdRole.appendChild(
                    makePill(
                        OFFICE_ROLE_LABELS[p.role] || p.role,
                        p.role === "supply_office" ? "status-in_progress" : "status-on_hold"
                    )
                );

                const tdPhone = document.createElement("td");
                tdPhone.className = "small";
                tdPhone.textContent = p.phone_number || "Email notifications";

                const tdAcct = document.createElement("td");
                tdAcct.appendChild(
                    makePill(
                        p.is_active ? "Active" : "Inactive",
                        p.is_active ? "status-active-acct" : "status-inactive-acct"
                    )
                );

                const tdAct = document.createElement("td");
                tdAct.className = "text-end";
                const editBtn = document.createElement("button");
                editBtn.type = "button";
                editBtn.className = "btn-table-act";
                editBtn.textContent = "Edit";
                editBtn.addEventListener("click", () => openEditOfficeModal(p));
                tdAct.appendChild(editBtn);

                tr.append(tdName, tdRole, tdPhone, tdAcct, tdAct);
                staffBody.appendChild(tr);
            });
        }

        invBody.innerHTML = "";
        if (!invites.length) {
            renderEmptyRow(invBody, 5, "No office invitations sent yet.");
        } else {
            invites.forEach((inv) => {
                const tr = document.createElement("tr");

                const tdEmail = document.createElement("td");
                tdEmail.className = "fw-semibold";
                tdEmail.textContent = inv.email;

                const tdRole = document.createElement("td");
                tdRole.appendChild(
                    makePill(
                        OFFICE_ROLE_LABELS[inv.role] || inv.role,
                        inv.role === "supply_office" ? "status-in_progress" : "status-on_hold"
                    )
                );

                const tdSt = document.createElement("td");
                const cls =
                    inv.status === "accepted"
                        ? "status-resolved"
                        : inv.status === "pending"
                        ? "status-pending"
                        : "status-closed";
                tdSt.appendChild(makePill(inv.status, cls));

                const tdExp = document.createElement("td");
                tdExp.className = "small text-muted";
                tdExp.textContent = fmtDate(inv.expires_at);

                const tdAct = document.createElement("td");
                tdAct.className = "text-end d-flex gap-1 justify-content-end";
                if (inv.status === "pending") {
                    const resendBtn = document.createElement("button");
                    resendBtn.type = "button";
                    resendBtn.className = "btn-table-act";
                    resendBtn.textContent = "Resend";
                    resendBtn.addEventListener("click", async () => {
                        try {
                            await adminService.resendOfficeInvite(state.session.accessToken, inv.id);
                            showToast(`Invitation resent to ${inv.email}.`, "success");
                            await loadOfficesAndInvites();
                        } catch (err) {
                            showToast(err.message || "Resend failed.", "error");
                        }
                    });

                    const revBtn = document.createElement("button");
                    revBtn.type = "button";
                    revBtn.className = "btn-table-act danger";
                    revBtn.textContent = "Revoke";
                    revBtn.addEventListener("click", async () => {
                        try {
                            await adminService.revokeOfficeInvite(state.session.accessToken, inv.id);
                            showToast(`Invitation for ${inv.email} revoked.`, "info");
                            await loadOfficesAndInvites();
                        } catch (err) {
                            showToast(err.message || "Revoke failed.", "error");
                        }
                    });
                    tdAct.append(resendBtn, revBtn);
                } else {
                    const done = document.createElement("span");
                    done.className = "text-muted small";
                    done.textContent = "—";
                    tdAct.appendChild(done);
                }

                tr.append(tdEmail, tdRole, tdSt, tdExp, tdAct);
                invBody.appendChild(tr);
            });
        }
    } catch (err) {
        renderEmptyRow(staffBody, 5, err.message || "Failed to load office staff.");
    }
}

function openEditOfficeModal(person) {
    state.editingOffice = { id: person.id, role: person.role };
    hideFeedback("editOfficeFeedback");
    const roleLabel = OFFICE_ROLE_LABELS[person.role] || person.role;
    document.getElementById("editOfficeIdentity").textContent = `${person.display_name} (${roleLabel} · ${person.email})`;
    document.getElementById("editOfficePhone").value = person.phone_number || "";
    document.getElementById("editOfficeActive").checked = Boolean(person.is_active);
    bootstrap.Modal.getOrCreateInstance(document.getElementById("editOfficeModal")).show();
}

// ── 5. Unified Users Management ──────────────────────────────────────────────

function syncUsersFilterUi() {
    const f = state.userRoleFilter;
    const showStudents = f === "all" || f === "users";
    const showMaint = f === "all" || f === "maintenance";
    const showOffices = f === "all" || f === "supply_office" || f === "budget_office";

    const studentsPanel = document.getElementById("panelUsersStudents");
    const maintPanel = document.getElementById("panelUsersMaintenance");
    const officesPanel = document.getElementById("panelUsersOffices");
    if (studentsPanel) studentsPanel.hidden = !showStudents;
    if (maintPanel) maintPanel.hidden = !showMaint;
    if (officesPanel) officesPanel.hidden = !showOffices;

    const btnInvite = document.getElementById("btnOpenInviteModal");
    if (btnInvite) btnInvite.hidden = f === "users";
}

async function loadUnifiedUsers({ silent = false } = {}) {
    syncUsersFilterUi();
    const f = state.userRoleFilter;
    const tasks = [];
    if (f === "all" || f === "users") tasks.push(loadUsers({ silent }));
    if (f === "all" || f === "maintenance") tasks.push(loadMaintenanceAndInvites({ silent }));
    if (f === "all" || f === "supply_office" || f === "budget_office") tasks.push(loadOfficesAndInvites({ silent }));
    await Promise.all(tasks);
}

async function loadUsers({ silent = false } = {}) {
    const tbody = document.getElementById("adminUsersBody");
    if (!silent) renderTableSkeleton(tbody, { rows: 5, cols: 5 });
    try {
        const users = await adminService.listUsers(state.session.accessToken, {
            search: state.unifiedUserSearch,
        });
        tbody.innerHTML = "";
        if (!users.length) {
            renderEmptyRow(tbody, 5, "No registered users found.");
            return;
        }

        users.forEach((u) => {
            const tr = document.createElement("tr");

            const tdName = document.createElement("td");
            const n = document.createElement("div");
            n.className = "fw-bold";
            n.textContent = u.display_name;
            const e = document.createElement("small");
            e.className = "text-muted";
            e.textContent = u.email;
            tdName.append(n, e);

            const tdSid = document.createElement("td");
            tdSid.className = "fw-semibold";
            tdSid.textContent = u.school_id || "—";

            const tdProf = document.createElement("td");
            tdProf.appendChild(
                makePill(
                    u.profile_completed ? "Verified ID" : "Pending ID",
                    u.profile_completed ? "status-resolved" : "status-pending"
                )
            );

            const tdActStatus = document.createElement("td");
            tdActStatus.appendChild(
                makePill(
                    u.is_active ? "Active" : "Suspended",
                    u.is_active ? "status-active-acct" : "status-inactive-acct"
                )
            );

            const tdAction = document.createElement("td");
            tdAction.className = "text-end";
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = u.is_active ? "btn-table-act danger" : "btn-table-act primary";
            btn.textContent = u.is_active ? "Suspend" : "Reactivate";
            btn.addEventListener("click", async () => {
                try {
                    await adminService.toggleUserStatus(state.session.accessToken, u.id, !u.is_active);
                    showToast(`${u.display_name} is now ${!u.is_active ? "Active" : "Suspended"}.`, "success");
                    await loadUsers();
                } catch (err) {
                    showToast(err.message || "Unable to update account status.", "error");
                }
            });
            tdAction.appendChild(btn);

            tr.append(tdName, tdSid, tdProf, tdActStatus, tdAction);
            tbody.appendChild(tr);
        });
    } catch (err) {
        renderEmptyRow(tbody, 5, err.message || "Failed to load users.");
    }
}

// ── 6. Notification & Audit Logs ────────────────────────────────────────────

async function loadLogs({ silent = false } = {}) {
    if (state.logTab === "notifications") {
        const tbody = document.getElementById("adminNotifLogsBody");
        if (!silent) renderTableSkeleton(tbody, { rows: 5, cols: 6 });
        const channel = document.getElementById("logChannelFilter")?.value || "";
        const status = document.getElementById("logStatusFilter")?.value || "";
        try {
            const logs = await adminService.listNotificationLogs(state.session.accessToken, {
                channel,
                status,
            });
            tbody.innerHTML = "";
            if (!logs.length) {
                renderEmptyRow(tbody, 7, "No notification dispatch logs recorded yet.");
                return;
            }

            logs.forEach((l) => {
                const tr = document.createElement("tr");

                const tdTime = document.createElement("td");
                tdTime.className = "small text-muted";
                tdTime.textContent = fmtDate(l.sent_at);

                const tdTicket = document.createElement("td");
                tdTicket.className = "fw-bold";
                tdTicket.textContent = l.ticket_code || truncateText(l.event_label || l.ticket_id || "—", 42);

                const tdRec = document.createElement("td");
                const recName = document.createElement("div");
                recName.className = "fw-semibold";
                recName.textContent = l.recipient_name || l.recipient_id || (l.channel === "email" ? "Email Recipient" : "SMS Recipient");
                const recAddr = document.createElement("small");
                recAddr.className = "text-muted";
                recAddr.textContent = l.recipient_address;
                tdRec.append(recName, recAddr);

                const tdCh = document.createElement("td");
                if (l.channel === "sms") {
                    tdCh.textContent = l.event_label ? `SMS (${l.event_label})` : "Primary SMS";
                } else if (l.channel === "email") {
                    tdCh.textContent = "Gmail Notification";
                } else {
                    tdCh.textContent = `Gmail Failover (${l.fallback_reason || "fallback"})`;
                }

                const tdProv = document.createElement("td");
                tdProv.textContent = l.provider;

                const tdSt = document.createElement("td");
                const safeLogStatus = ["sent", "failed", "mocked"].includes(l.status) ? l.status : "failed";
                tdSt.appendChild(makePill(l.status, `status-${safeLogStatus}`));

                const tdAct = document.createElement("td");
                tdAct.className = "text-end";
                if (l.can_resend !== false) {
                    const btn = document.createElement("button");
                    btn.type = "button";
                    btn.className = "btn-table-act";
                    btn.textContent = "Resend";
                    btn.addEventListener("click", async () => {
                        try {
                            await adminService.resendNotification(state.session.accessToken, l.id);
                            showToast("Notification dispatch retried.", "success");
                            await loadLogs();
                        } catch (err) {
                            showToast(err.message || "Resend failed.", "error");
                        }
                    });
                    tdAct.appendChild(btn);
                } else {
                    const dash = document.createElement("span");
                    dash.className = "text-muted small";
                    dash.textContent = "—";
                    tdAct.appendChild(dash);
                }

                tr.append(tdTime, tdTicket, tdRec, tdCh, tdProv, tdSt, tdAct);
                tbody.appendChild(tr);
            });
        } catch (err) {
            renderEmptyRow(tbody, 7, err.message || "Failed to load notification logs.");
        }
        return;
    }

    const tbody = document.getElementById("adminAuditLogsBody");
    if (!silent) renderTableSkeleton(tbody, { rows: 5, cols: 5 });
    const actorRole = document.getElementById("auditRoleFilter")?.value || "";
    const entityType = document.getElementById("auditEntityFilter")?.value || "";
    try {
        const logs = await adminService.listAuditLogs(state.session.accessToken, {
            actorRole,
            entityType,
        });
        tbody.innerHTML = "";
        if (!logs.length) {
            renderEmptyRow(tbody, 5, "No audit log entries match the current filter.");
            return;
        }
        logs.forEach((a) => {
            const tr = document.createElement("tr");

            const tdTime = document.createElement("td");
            tdTime.className = "small text-muted";
            tdTime.textContent = fmtDate(a.created_at);

            const tdRole = document.createElement("td");
            tdRole.className = "fw-bold text-uppercase small";
            tdRole.textContent = a.actor_role;

            const tdAct = document.createElement("td");
            tdAct.className = "fw-semibold";
            tdAct.textContent = a.action;

            const tdEnt = document.createElement("td");
            tdEnt.textContent = a.entity_id ? `${a.entity_type} (${a.entity_id.slice(0, 8)}…)` : a.entity_type;

            const tdMeta = document.createElement("td");
            tdMeta.className = "small text-muted";
            tdMeta.textContent = formatAuditDetails(a.action, a.metadata);

            tr.append(tdTime, tdRole, tdAct, tdEnt, tdMeta);
            tbody.appendChild(tr);
        });
    } catch (err) {
        renderEmptyRow(tbody, 5, err.message || "Failed to load audit logs.");
    }
}

// ── 7. Bind Events & Modals ─────────────────────────────────────────────────

function initHandlers() {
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

    document.querySelectorAll("[data-mobile-view]").forEach((tab) => {
        tab.addEventListener("click", (e) => {
            e.preventDefault();
            switchView(tab.getAttribute("data-mobile-view"));
        });
    });

    // Tickets filters
    document.querySelectorAll("#ticketStatusPills .filter-pill").forEach((pill) => {
        pill.addEventListener("click", () => {
            document.querySelectorAll("#ticketStatusPills .filter-pill").forEach((p) => p.classList.remove("active"));
            pill.classList.add("active");
            state.ticketStatus = pill.getAttribute("data-status") || "all";
            loadTickets();
        });
    });
    document.getElementById("adminTicketCatFilter")?.addEventListener("change", (e) => {
        state.ticketCategoryId = e.target.value;
        loadTickets();
    });

    let ticketSearchT = null;
    document.getElementById("adminTicketSearch")?.addEventListener("input", (e) => {
        clearTimeout(ticketSearchT);
        state.ticketSearch = e.target.value;
        ticketSearchT = setTimeout(loadTickets, 280);
    });

    document.querySelectorAll("#userRoleFilterPills .filter-pill").forEach((pill) => {
        pill.addEventListener("click", () => {
            document.querySelectorAll("#userRoleFilterPills .filter-pill").forEach((p) => p.classList.remove("active"));
            pill.classList.add("active");
            state.userRoleFilter = pill.getAttribute("data-user-role") || "all";
            loadUnifiedUsers();
        });
    });

    let unifiedSearchT = null;
    document.getElementById("adminUnifiedUserSearch")?.addEventListener("input", (e) => {
        clearTimeout(unifiedSearchT);
        state.unifiedUserSearch = e.target.value;
        unifiedSearchT = setTimeout(loadUnifiedUsers, 280);
    });

    // Unified Invite Staff modal (Maintenance, Supply Office, Budget Office)
    const syncInviteRoleFields = () => {
        const role = document.getElementById("inviteRoleSelect")?.value || "maintenance";
        const maintWrap = document.getElementById("inviteMaintFieldsWrap");
        if (maintWrap) maintWrap.hidden = role !== "maintenance";
    };

    document.getElementById("inviteRoleSelect")?.addEventListener("change", syncInviteRoleFields);

    document.getElementById("btnOpenInviteModal")?.addEventListener("click", () => {
        hideFeedback("inviteMaintFeedback");
        document.getElementById("inviteMaintForm").reset();
        const roleSelect = document.getElementById("inviteRoleSelect");
        if (roleSelect) {
            roleSelect.value = ["maintenance", "supply_office", "budget_office"].includes(state.userRoleFilter)
                ? state.userRoleFilter
                : "maintenance";
        }
        syncInviteRoleFields();
        renderCategoryCheckboxes("inviteCategoryChecks", []);
        bootstrap.Modal.getOrCreateInstance(document.getElementById("inviteMaintModal")).show();
    });

    document.getElementById("inviteMaintForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("inviteMaintFeedback");
        const role = document.getElementById("inviteRoleSelect")?.value || "maintenance";
        const email = document.getElementById("inviteEmailInput").value.trim();

        if (!email) {
            showFeedback("inviteMaintFeedback", "Staff email address is required.", "error");
            return;
        }

        const btn = document.getElementById("btnSubmitInvite");
        if (role === "maintenance") {
            const department = document.getElementById("inviteDeptInput").value.trim() || null;
            const catIds = Array.from(
                document.querySelectorAll("#inviteCategoryChecks input:checked")
            ).map((cb) => Number(cb.value));
            if (!catIds.length) {
                showFeedback("inviteMaintFeedback", "Select at least one specialization category.", "error");
                return;
            }
            setButtonLoading(btn, true, "Send Invitation Link");
            try {
                await adminService.inviteMaintenance(state.session.accessToken, {
                    email,
                    categoryIds: catIds,
                    department,
                });
                bootstrap.Modal.getOrCreateInstance(document.getElementById("inviteMaintModal")).hide();
                showToast(`Invitation email sent to ${email}!`, "success");
                emitLiveSync("maintenance");
                await loadUnifiedUsers();
            } catch (err) {
                showFeedback("inviteMaintFeedback", err.message || "Unable to send invitation.", "error");
            } finally {
                setButtonLoading(btn, false, "Send Invitation Link");
            }
            return;
        }

        setButtonLoading(btn, true, "Send Invitation Link");
        try {
            await adminService.inviteOfficeStaff(state.session.accessToken, { email, role });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("inviteMaintModal")).hide();
            showToast(`Invitation email sent to ${email}!`, "success");
            emitLiveSync("offices");
            await loadUnifiedUsers();
        } catch (err) {
            showFeedback("inviteMaintFeedback", err.message || "Unable to send invitation.", "error");
        } finally {
            setButtonLoading(btn, false, "Send Invitation Link");
        }
    });

    // Edit maintenance modal
    document.getElementById("editMaintForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.editingMaintId) return;
        hideFeedback("editMaintFeedback");

        const catIds = Array.from(
            document.querySelectorAll("#editMaintCategoryChecks input:checked")
        ).map((cb) => Number(cb.value));
        if (!catIds.length) {
            showFeedback("editMaintFeedback", "Select at least one specialization category.", "error");
            return;
        }

        const btn = document.getElementById("btnSaveMaintEdit");
        setButtonLoading(btn, true, "Save Changes");
        try {
            await adminService.updateMaintenance(state.session.accessToken, state.editingMaintId, {
                category_ids: catIds,
                phone_number: document.getElementById("editMaintPhone").value.trim() || null,
                department: document.getElementById("editMaintDept").value.trim() || null,
                is_available: document.getElementById("editMaintAvail").checked,
                is_active: document.getElementById("editMaintActive").checked,
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("editMaintModal")).hide();
            showToast("Maintenance personnel updated.", "success");
            emitLiveSync("maintenance");
            await loadMaintenanceAndInvites();
        } catch (err) {
            showFeedback("editMaintFeedback", err.message || "Failed to update technician.", "error");
        } finally {
            setButtonLoading(btn, false, "Save Changes");
        }
    });

    // Category create / edit modal
    document.getElementById("btnOpenNewCategoryModal")?.addEventListener("click", () => openCategoryModal(null));
    document.getElementById("categoryForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("categoryFeedback");
        const name = document.getElementById("catNameInput").value.trim();
        const description = document.getElementById("catDescInput").value.trim() || null;
        if (name.length < 2) {
            showFeedback("categoryFeedback", "Category name must be at least 2 characters.", "error");
            return;
        }

        const btn = document.getElementById("btnSaveCategory");
        setButtonLoading(btn, true, "Save Category");
        try {
            if (state.editingCatId) {
                await adminService.updateCategory(state.session.accessToken, state.editingCatId, {
                    name,
                    description,
                    is_active: document.getElementById("catActiveCheck").checked,
                });
                showToast("Category updated.", "success");
            } else {
                await adminService.createCategory(state.session.accessToken, { name, description });
                showToast("Category added.", "success");
            }
            bootstrap.Modal.getOrCreateInstance(document.getElementById("categoryModal")).hide();
            emitLiveSync("categories");
            await loadCategories();
        } catch (err) {
            showFeedback("categoryFeedback", err.message || "Failed to save category.", "error");
        } finally {
            setButtonLoading(btn, false, "Save Category");
        }
    });

    document.getElementById("editOfficeForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.editingOffice) return;
        hideFeedback("editOfficeFeedback");
        const btn = document.getElementById("btnSaveOfficeEdit");
        setButtonLoading(btn, true, "Save Changes");
        try {
            await adminService.updateOfficeStaff(
                state.session.accessToken,
                state.editingOffice.role,
                state.editingOffice.id,
                {
                    phone_number: document.getElementById("editOfficePhone").value.trim() || null,
                    is_active: document.getElementById("editOfficeActive").checked,
                }
            );
            bootstrap.Modal.getOrCreateInstance(document.getElementById("editOfficeModal")).hide();
            showToast("Office staff account updated.", "success");
            emitLiveSync("offices");
            await loadOfficesAndInvites();
        } catch (err) {
            showFeedback("editOfficeFeedback", err.message || "Failed to update office staff.", "error");
        } finally {
            setButtonLoading(btn, false, "Save Changes");
        }
    });

    // Department create / edit modal
    document.getElementById("btnOpenNewDepartmentModal")?.addEventListener("click", () => openDepartmentModal(null));
    document.getElementById("departmentForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("departmentFeedback");
        const code = document.getElementById("deptCodeInput").value.trim().toUpperCase();
        const name = document.getElementById("deptNameInput").value.trim();
        if (code.length < 2 || name.length < 2) {
            showFeedback("departmentFeedback", "Department code and name are required (min 2 chars).", "error");
            return;
        }
        const btn = document.getElementById("btnSaveDepartment");
        setButtonLoading(btn, true, "Save Department");
        try {
            if (state.editingDeptId) {
                await adminService.updateDepartment(state.session.accessToken, state.editingDeptId, {
                    code,
                    name,
                    is_active: document.getElementById("deptActiveCheck").checked,
                });
                showToast("Department updated.", "success");
            } else {
                await adminService.createDepartment(state.session.accessToken, { code, name });
                showToast("Department added.", "success");
            }
            bootstrap.Modal.getOrCreateInstance(document.getElementById("departmentModal")).hide();
            emitLiveSync("departments");
            await loadDepartments();
        } catch (err) {
            showFeedback("departmentFeedback", err.message || "Failed to save department.", "error");
        } finally {
            setButtonLoading(btn, false, "Save Department");
        }
    });

    // Building create / edit modal
    document.getElementById("btnOpenNewBuildingModal")?.addEventListener("click", () => openBuildingModal(null));
    document.getElementById("buildingForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("buildingFeedback");
        const name = document.getElementById("buildingNameInput").value.trim();
        const code = document.getElementById("buildingCodeInput").value.trim().toUpperCase() || null;
        if (name.length < 2) {
            showFeedback("buildingFeedback", "Building name is required (min 2 chars).", "error");
            return;
        }
        const btn = document.getElementById("btnSaveBuilding");
        setButtonLoading(btn, true, "Save Building");
        try {
            if (state.editingBuildingId) {
                await adminService.updateBuilding(state.session.accessToken, state.editingBuildingId, {
                    name,
                    code,
                    is_active: document.getElementById("buildingActiveCheck").checked,
                });
                showToast("Building updated.", "success");
            } else {
                await adminService.createBuilding(state.session.accessToken, { name, code });
                showToast("Building added.", "success");
            }
            bootstrap.Modal.getOrCreateInstance(document.getElementById("buildingModal")).hide();
            emitLiveSync("locations");
            await loadBuildings();
        } catch (err) {
            showFeedback("buildingFeedback", err.message || "Failed to save building.", "error");
        } finally {
            setButtonLoading(btn, false, "Save Building");
        }
    });

    // Room create (single + bulk) / edit modal
    const roomQuickInput = document.getElementById("roomQuickInput");
    const commitQuickInput = () => {
        const items = parseRoomInputList(roomQuickInput?.value || "");
        if (!items.length) return;
        queueRoomNames(items);
        if (roomQuickInput) {
            roomQuickInput.value = "";
            roomQuickInput.focus();
        }
        const submitBtn = document.getElementById("btnSaveRoom");
        if (submitBtn && !state.editingRoomId) submitBtn.textContent = getRoomSubmitLabel();
    };

    document.getElementById("btnQueueRoom")?.addEventListener("click", commitQuickInput);

    roomQuickInput?.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
            const hasTyped = Boolean(roomQuickInput.value.trim());
            if (hasTyped) {
                e.preventDefault();
                commitQuickInput();
            } else if (!state.pendingRooms.length) {
                e.preventDefault();
            }
        } else if (e.key === ",") {
            e.preventDefault();
            commitQuickInput();
        }
    });

    roomQuickInput?.addEventListener("paste", (e) => {
        const pasted = e.clipboardData?.getData("text") || "";
        if (/[\n,;]/.test(pasted)) {
            e.preventDefault();
            const combined = `${roomQuickInput.value} ${pasted}`;
            queueRoomNames(parseRoomInputList(combined));
            roomQuickInput.value = "";
        }
    });

    roomQuickInput?.addEventListener("input", () => {
        const submitBtn = document.getElementById("btnSaveRoom");
        if (submitBtn && !state.editingRoomId) submitBtn.textContent = getRoomSubmitLabel();
    });

    document.getElementById("btnClearRoomQueue")?.addEventListener("click", () => {
        state.pendingRooms = [];
        renderPendingRoomQueue();
        roomQuickInput?.focus();
    });

    document.getElementById("roomForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("roomFeedback");
        const btn = document.getElementById("btnSaveRoom");
        const defaultLabel = getRoomSubmitLabel();

        if (state.editingRoomId) {
            const name = normalizeRoomName(document.getElementById("roomNameInput").value);
            if (!name) {
                showFeedback("roomFeedback", "Room name is required.", "error");
                return;
            }
            document.getElementById("roomNameInput").value = name;
            setButtonLoading(btn, true, defaultLabel);
            try {
                await adminService.updateRoom(state.session.accessToken, state.editingRoomId, {
                    name,
                    is_active: document.getElementById("roomActiveCheck").checked,
                });
                showToast("Room updated.", "success");
                bootstrap.Modal.getOrCreateInstance(document.getElementById("roomModal")).hide();
                emitLiveSync("locations");
                await loadBuildings();
            } catch (err) {
                showFeedback("roomFeedback", err.message || "Failed to update room.", "error");
            } finally {
                setButtonLoading(btn, false, defaultLabel);
            }
            return;
        }

        // Add mode: merge queued rooms with anything still typed in the quick input
        const unqueued = parseRoomInputList(roomQuickInput?.value || "");
        if (unqueued.length) {
            queueRoomNames(unqueued);
            if (roomQuickInput) roomQuickInput.value = "";
        }
        if (!state.pendingRooms.length) {
            showFeedback("roomFeedback", "Enter at least one new room name.", "error");
            return;
        }

        setButtonLoading(btn, true, defaultLabel);
        try {
            const res = await adminService.createRoomsBulk(state.session.accessToken, {
                building_id: state.roomParentBuildingId,
                names: [...state.pendingRooms],
            });
            const createdCount = res?.created?.length ?? state.pendingRooms.length;
            const skippedCount = res?.skipped?.length ?? 0;
            const msg = skippedCount
                ? `Added ${createdCount} room${createdCount === 1 ? "" : "s"} (${skippedCount} existing skipped).`
                : `Added ${createdCount} room${createdCount === 1 ? "" : "s"} to ${state.roomParentBuildingName}.`;
            showToast(msg, "success");
            bootstrap.Modal.getOrCreateInstance(document.getElementById("roomModal")).hide();
            emitLiveSync("locations");
            await loadBuildings();
        } catch (err) {
            showFeedback("roomFeedback", err.message || "Failed to add rooms.", "error");
        } finally {
            setButtonLoading(btn, false, getRoomSubmitLabel());
        }
    });

    // Logs sub-tabs & filters
    document.querySelectorAll(".log-tab-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
            document.querySelectorAll(".log-tab-btn").forEach((b) => b.classList.remove("active"));
            btn.classList.add("active");
            state.logTab = btn.getAttribute("data-log-tab") || "notifications";
            document.getElementById("panelNotificationLogs").hidden = state.logTab !== "notifications";
            document.getElementById("panelAuditLogs").hidden = state.logTab !== "audit";
            loadLogs();
        });
    });
    ["logChannelFilter", "logStatusFilter", "auditRoleFilter", "auditEntityFilter"].forEach((id) => {
        document.getElementById(id)?.addEventListener("change", loadLogs);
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

    // Profile -> Local Android SMS Gateway Test
    document.getElementById("adminTestSmsForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("profileSmsTestFeedback");
        const phoneInput = document.getElementById("adminTestSmsPhone");
        const msgInput = document.getElementById("adminTestSmsMessage");
        const phone = (phoneInput?.value || "").trim();
        const message = (msgInput?.value || "").trim() || null;

        if (!phone) {
            showFeedback("profileSmsTestFeedback", "Please enter a Philippine mobile number to test.", "error");
            phoneInput?.focus();
            return;
        }

        const btn = document.getElementById("btnSendTestSms");
        setButtonLoading(btn, true, "Send Test SMS");
        try {
            const res = await adminService.sendTestSms(state.session.accessToken, {
                phone_number: phone,
                message,
            });
            const detail = res.detail || (res.success ? "Test SMS sent." : "Test SMS did not send.");
            if (res.success) {
                showFeedback("profileSmsTestFeedback", detail, "success");
                showToast(detail, "success");
            } else {
                showFeedback("profileSmsTestFeedback", detail, "error");
                showToast(detail, "error");
            }
        } catch (err) {
            showFeedback("profileSmsTestFeedback", err.message || "Failed to send test SMS.", "error");
        } finally {
            setButtonLoading(btn, false, "Send Test SMS");
        }
    });

    const handleLogout = async (e) => {
        e.preventDefault();
        await authService.logout(state.session.accessToken, "admin");
        clearPortalSession("admin");
        broadcastPortalLogout("admin", "logout");
        window.location.href = "login.html";
    };
    document.getElementById("navLogout")?.addEventListener("click", handleLogout);
    document.getElementById("mobileLogoutBtn")?.addEventListener("click", handleLogout);
}

document.addEventListener("DOMContentLoaded", async () => {
    const session = requirePortalSession("admin", "login.html");
    if (!session) return;
    state.session = session;

    renderProfileUi(session.profile);
    initHandlers();

    const verifyProfilePromise = authService
        .getMe(session.accessToken)
        .then((fresh) => {
            updatePortalProfile("admin", fresh);
            state.session.profile = fresh;
            renderProfileUi(fresh);
            return true;
        })
        .catch((err) => {
            if (err?.code === "SESSION_EXPIRED") return false;
            expirePortalSession("admin", { broadcast: true, loginPath: "login.html" });
            return false;
        });

    await Promise.all([verifyProfilePromise, loadCategories(), loadAnalytics()]);

    const refreshActiveView = () => {
        if (state.activeView === "viewOverview") loadAnalytics({ silent: true });
        else if (state.activeView === "viewTickets") loadTickets({ silent: true });
        else if (state.activeView === "viewUsers") loadUnifiedUsers({ silent: true });
        else if (state.activeView === "viewCategories") {
            loadCategories({ silent: true });
            loadDepartments({ silent: true });
            loadBuildings({ silent: true });
        }
        else if (state.activeView === "viewLogs") loadLogs({ silent: true });
    };
    const syncLive = () => {
        if (document.visibilityState !== "visible") return;
        refreshActiveView();
    };
    document.addEventListener("visibilitychange", syncLive);
    window.addEventListener("focus", syncLive);
    onLiveSync(refreshActiveView);
    setInterval(syncLive, 8000);
});

