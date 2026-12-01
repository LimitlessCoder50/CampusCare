/**
 * CampusCare V1 — Budget Office Dashboard Controller
 */

import {
    broadcastPortalLogout,
    clearPortalSession,
    expirePortalSession,
    isAccessTokenExpiringSoon,
    requirePortalSession,
    updatePortalProfile,
} from "../core/session.js";
import {
    emitLiveSync,
    hideFeedback,
    onLiveSync,
    safeMediaUrl,
    setButtonLoading,
    showFeedback,
    showToast,
} from "../core/ui.js";
import { authService } from "../services/auth.service.js";
import { budgetService } from "../services/budget.service.js?v=20261130a";

const STATUS_META = {
    pending: { label: "Pending Review", cls: "text-bg-warning" },
    approved: { label: "Approved", cls: "text-bg-success" },
    rejected: { label: "Declined", cls: "text-bg-danger" },
};

const WARRANTY_META = {
    active: { label: "Warranty Active", cls: "text-bg-success" },
    expired: { label: "Warranty Expired", cls: "text-bg-danger" },
    none: { label: "No Warranty", cls: "text-bg-secondary" },
};

const currentYear = new Date().getFullYear();

const BUDGET_CACHE_PREFIX = "cc_cache_budget_";

const state = {
    session: null,
    activeView: "viewBudgetRequests",
    fiscalYear: currentYear,
    statusFilter: "all",
    searchQuery: "",
    departments: [],
    budgets: [],
    requests: [],
    pendingCount: 0,
    activeRequest: null,
    dashboardInFlight: false,
    hasHydrated: false,
};

function budgetCacheKey(fy = state.fiscalYear) {
    const uid = state.session?.profile?.id || "staff";
    return `${BUDGET_CACHE_PREFIX}${uid}_${fy}`;
}

function readBudgetCache(fy = state.fiscalYear) {
    try {
        const raw = sessionStorage.getItem(budgetCacheKey(fy));
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        return parsed && typeof parsed === "object" ? parsed : null;
    } catch (_) {
        return null;
    }
}

function writeBudgetCache(payload, fy = state.fiscalYear) {
    try {
        sessionStorage.setItem(budgetCacheKey(fy), JSON.stringify({ ...payload, ts: Date.now() }));
    } catch (_) {
        /* ignore quota errors */
    }
}

function clearBudgetCaches() {
    try {
        Object.keys(sessionStorage).forEach((k) => {
            if (k.startsWith(BUDGET_CACHE_PREFIX)) sessionStorage.removeItem(k);
        });
    } catch (_) {
        /* ignore */
    }
}

function renderBudgetSkeletons() {
    ["kpiTotalAllocated", "kpiTotalCommitted", "kpiTotalRemaining", "kpiPendingBudgetReqs"].forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.innerHTML = `<span class="placeholder-glow"><span class="placeholder col-8 rounded"></span></span>`;
    });
    const listEl = document.getElementById("budgetRequestsList");
    if (listEl) {
        listEl.innerHTML = [1, 2, 3].map(() => `
            <div class="border rounded-3 p-3 bg-white placeholder-glow">
                <div class="d-flex justify-content-between align-items-center mb-2">
                    <span class="placeholder col-4 rounded"></span>
                    <span class="placeholder col-2 rounded"></span>
                </div>
                <span class="placeholder col-7 rounded d-block mb-2"></span>
                <span class="placeholder col-5 rounded d-block"></span>
            </div>
        `).join("");
    }
    const grid = document.getElementById("deptBudgetsGrid");
    if (grid) {
        grid.innerHTML = [1, 2].map(() => `
            <div class="col-12 col-md-6">
                <div class="card border-0 shadow-sm h-100 placeholder-glow" style="border-radius: var(--card-radius);">
                    <div class="card-body">
                        <span class="placeholder col-4 rounded d-block mb-2"></span>
                        <span class="placeholder col-6 rounded d-block mb-3"></span>
                        <span class="placeholder col-12 rounded d-block"></span>
                    </div>
                </div>
            </div>
        `).join("");
    }
}

function syncAllocDeptDatalist() {
    const list = document.getElementById("allocDeptList");
    if (!list) return;
    const names = new Set();
    state.departments.forEach((d) => { if (d?.name) names.add(d.name); });
    state.budgets.forEach((b) => { if (b?.department_name) names.add(b.department_name); });
    list.innerHTML = "";
    Array.from(names).sort().forEach((name) => {
        const opt = document.createElement("option");
        opt.value = name;
        list.appendChild(opt);
    });
}

function renderKpisFromState() {
    const totalAllocated = state.budgets.reduce((sum, b) => sum + Number(b.allocated_amount || 0), 0);
    const totalCommitted = state.budgets.reduce((sum, b) => sum + Number(b.committed_amount || 0), 0);
    const totalRemaining = state.budgets.reduce((sum, b) => sum + Number(b.remaining_amount || 0), 0);
    document.getElementById("kpiTotalAllocated").textContent = fmtPhp(totalAllocated);
    document.getElementById("kpiTotalCommitted").textContent = fmtPhp(totalCommitted);
    document.getElementById("kpiTotalRemaining").textContent = fmtPhp(totalRemaining);
    document.getElementById("kpiPendingBudgetReqs").textContent = String(state.pendingCount || 0);
    return {
        total_allocated: Number(totalAllocated.toFixed(2)),
        total_committed: Number(totalCommitted.toFixed(2)),
        total_remaining: Number(totalRemaining.toFixed(2)),
        pending_requests: state.pendingCount || 0,
    };
}

function persistBudgetStateIfUnfiltered() {
    if (state.statusFilter !== "all" || state.searchQuery.trim() !== "") return;
    const kpis = renderKpisFromState();
    writeBudgetCache({
        fiscal_year: state.fiscalYear,
        kpis,
        budgets: state.budgets,
        requests: state.requests,
    });
}

function applyDashboardData(res, { persist = true } = {}) {
    const k = res.kpis || {};
    state.budgets = res.budgets || [];
    state.requests = res.requests || [];
    state.pendingCount = Number(k.pending_requests || 0);
    state.hasHydrated = true;
    document.getElementById("kpiTotalAllocated").textContent = fmtPhp(k.total_allocated);
    document.getElementById("kpiTotalCommitted").textContent = fmtPhp(k.total_committed);
    document.getElementById("kpiTotalRemaining").textContent = fmtPhp(k.total_remaining);
    document.getElementById("kpiPendingBudgetReqs").textContent = String(state.pendingCount);
    syncAllocDeptDatalist();
    renderRequests();
    renderDeptBudgets();
    if (persist && state.statusFilter === "all" && state.searchQuery.trim() === "") {
        writeBudgetCache({
            fiscal_year: state.fiscalYear,
            kpis: k,
            budgets: state.budgets,
            requests: state.requests,
        });
    }
}

function applyUpdatedBudgetRequest(updatedReq, prevStatus = null) {
    if (!updatedReq) return;
    if (prevStatus === "pending" && updatedReq.status !== "pending") {
        state.pendingCount = Math.max(0, state.pendingCount - 1);
    }

    const idx = state.requests.findIndex((r) => String(r.id) === String(updatedReq.id));
    const matchesFilter = state.statusFilter === "all" || state.statusFilter === updatedReq.status;
    if (idx >= 0) {
        if (matchesFilter) state.requests[idx] = updatedReq;
        else state.requests.splice(idx, 1);
    } else if (matchesFilter) {
        state.requests.unshift(updatedReq);
    }

    // Propagate updated department balances to matching department card & sibling requests
    if (Number(updatedReq.fiscal_year) === Number(state.fiscalYear)) {
        const bIdx = state.budgets.findIndex((b) => Number(b.department_id) === Number(updatedReq.department_id));
        if (bIdx >= 0) {
            const alloc = Number(updatedReq.department_allocated_budget ?? state.budgets[bIdx].allocated_amount);
            const comm = Number(updatedReq.department_committed_budget ?? state.budgets[bIdx].committed_amount);
            const rem = Number(updatedReq.department_remaining_budget ?? Math.max(0, alloc - comm));
            state.budgets[bIdx] = {
                ...state.budgets[bIdx],
                allocated_amount: alloc,
                committed_amount: comm,
                remaining_amount: rem,
                utilization_pct: alloc > 0 ? Number(((comm / alloc) * 100).toFixed(1)) : 0,
            };
        }
    }
    state.requests.forEach((r) => {
        if (
            Number(r.department_id) === Number(updatedReq.department_id) &&
            Number(r.fiscal_year) === Number(updatedReq.fiscal_year)
        ) {
            r.department_allocated_budget = updatedReq.department_allocated_budget;
            r.department_committed_budget = updatedReq.department_committed_budget;
            r.department_remaining_budget = updatedReq.department_remaining_budget;
        }
    });

    renderKpisFromState();
    renderRequests();
    renderDeptBudgets();
    persistBudgetStateIfUnfiltered();
}

function applyUpdatedAllocation(updatedBudget) {
    if (!updatedBudget) return;
    if (!state.departments.some((d) => Number(d.id) === Number(updatedBudget.department_id))) {
        state.departments.push({
            id: updatedBudget.department_id,
            code: updatedBudget.department_code,
            name: updatedBudget.department_name,
            is_active: true,
        });
    }
    if (Number(updatedBudget.fiscal_year) === Number(state.fiscalYear)) {
        const idx = state.budgets.findIndex((b) => Number(b.department_id) === Number(updatedBudget.department_id));
        if (idx >= 0) state.budgets[idx] = updatedBudget;
        else {
            state.budgets.push(updatedBudget);
            state.budgets.sort((a, b) => String(a.department_name || "").localeCompare(String(b.department_name || "")));
        }
        state.requests.forEach((r) => {
            if (
                Number(r.department_id) === Number(updatedBudget.department_id) &&
                Number(r.fiscal_year) === Number(updatedBudget.fiscal_year)
            ) {
                r.department_allocated_budget = updatedBudget.allocated_amount;
                r.department_committed_budget = updatedBudget.committed_amount;
                r.department_remaining_budget = updatedBudget.remaining_amount;
            }
        });
        renderKpisFromState();
        renderDeptBudgets();
        renderRequests();
        persistBudgetStateIfUnfiltered();
    }
    syncAllocDeptDatalist();
}

function fmtPhp(val) {
    return `₱${Number(val || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function renderProfileUi(profile) {
    if (!profile) return;
    const initials = `${(profile.first_name || "B")[0]}${(profile.last_name || "")[0] || ""}`.toUpperCase();
    document.querySelectorAll(".user-initials").forEach((el) => { el.textContent = initials; });
    document.querySelectorAll(".user-display-name").forEach((el) => { el.textContent = profile.display_name || "Budget Office"; });
    document.querySelectorAll(".user-greeting-name").forEach((el) => { el.textContent = profile.first_name || "Budget Office"; });
    document.querySelectorAll(".user-email-text").forEach((el) => { el.textContent = profile.email || ""; });
    const phoneInput = document.getElementById("profilePhoneInput");
    if (phoneInput) phoneInput.value = profile.phone_number || "";
}

function switchView(viewId) {
    state.activeView = viewId;
    document.querySelectorAll(".dash-view").forEach((el) => { el.hidden = el.id !== viewId; });
    document.querySelectorAll("[data-view-target]").forEach((el) => {
        el.classList.toggle("active", el.getAttribute("data-view-target") === viewId);
    });
    document.querySelectorAll("[data-mobile-view]").forEach((el) => {
        el.classList.toggle("active", el.getAttribute("data-mobile-view") === viewId);
    });
}

function renderRequests() {
    const listEl = document.getElementById("budgetRequestsList");
    if (!listEl) return;
    listEl.innerHTML = "";
    if (!state.requests.length) {
        listEl.innerHTML = `<div class="text-center text-muted py-4 small">No budget requests match this filter.</div>`;
        return;
    }

    state.requests.forEach((req) => {
        const st = STATUS_META[req.status] || { label: req.status, cls: "text-bg-secondary" };
        const canCover = Number(req.department_remaining_budget) >= Number(req.estimated_cost);

        const card = document.createElement("div");
        card.className = "border rounded-3 p-3 bg-white";
        card.style.cursor = "pointer";
        card.title = "Click to inspect full request, ticket, and budget details";
        card.addEventListener("click", () => openBudgetRequestDetailModal(req));

        const top = document.createElement("div");
        top.className = "d-flex flex-wrap align-items-center justify-content-between gap-2 mb-2";
        const left = document.createElement("div");
        left.className = "d-flex flex-wrap align-items-center gap-2";
        const codeEl = document.createElement("strong");
        codeEl.textContent = req.is_direct_request
            ? `${req.budget_code} · ${req.request_code}`
            : `${req.budget_code} · ${req.request_code} (${req.ticket_code})`;
        const statusBadge = document.createElement("span");
        statusBadge.className = `badge rounded-pill ${st.cls}`;
        statusBadge.textContent = st.label;
        const deptBadge = document.createElement("span");
        deptBadge.className = "badge rounded-pill text-bg-light border";
        deptBadge.textContent = `${req.department_name} (FY ${req.fiscal_year})`;
        left.append(codeEl, statusBadge, deptBadge);
        if (req.is_direct_request) {
            const dirBadge = document.createElement("span");
            dirBadge.className = "badge rounded-pill text-bg-light border text-primary";
            dirBadge.textContent = "Direct Supply Request";
            left.appendChild(dirBadge);
        }

        if (req.status === "pending" && !canCover) {
            const warn = document.createElement("span");
            warn.className = "badge rounded-pill text-bg-danger";
            warn.textContent = "Exceeds Remaining Budget";
            left.appendChild(warn);
        }

        const actions = document.createElement("div");
        actions.className = "d-flex gap-2";
        if (req.status === "pending") {
            const btnApprove = document.createElement("button");
            btnApprove.className = "btn btn-sm btn-success fw-semibold";
            btnApprove.innerHTML = `<i class="bi bi-check2-circle me-1"></i> Approve`;
            btnApprove.onclick = (e) => { e.stopPropagation(); openApproveModal(req); };
            const btnReject = document.createElement("button");
            btnReject.className = "btn btn-sm btn-outline-danger fw-semibold";
            btnReject.innerHTML = `<i class="bi bi-x-circle me-1"></i> Decline`;
            btnReject.onclick = (e) => { e.stopPropagation(); openRejectModal(req); };
            actions.append(btnApprove, btnReject);
        }
        top.append(left, actions);

        const body = document.createElement("div");
        body.className = "small";
        const line1 = document.createElement("div");
        line1.className = "fw-semibold";
        line1.textContent = `${req.quantity}x ${req.item_name} — Estimated: ${fmtPhp(req.estimated_cost)} · Dept Remaining: ${fmtPhp(req.department_remaining_budget)}`;
        const line2 = document.createElement("div");
        line2.className = "text-muted mt-1";
        line2.textContent = `Supply Office (${req.requested_by_name}): ${req.quotation_notes}`;
        body.append(line1, line2);

        if ((req.approved_amount !== null && req.approved_amount !== undefined) || req.order_reference || req.budget_remarks) {
            const line3 = document.createElement("div");
            line3.className = "mt-2 p-2 bg-light rounded border";
            line3.textContent = `${req.approved_amount !== null && req.approved_amount !== undefined ? `Approved: ${fmtPhp(req.approved_amount)} · ` : ""}${req.order_reference ? `Order Ref: ${req.order_reference} · ` : ""}${req.expected_delivery_date ? `ETA: ${req.expected_delivery_date} · ` : ""}${req.budget_remarks || ""}`.replace(/ · $/, "");
            body.appendChild(line3);
        }

        card.append(top, body);
        listEl.appendChild(card);
    });
}

function renderDeptBudgets() {
    const grid = document.getElementById("deptBudgetsGrid");
    if (!grid) return;
    grid.innerHTML = "";
    if (!state.budgets.length) {
        grid.innerHTML = `<div class="col-12 text-muted small">No department budgets yet. Click "Set Department Allocation" to add a department.</div>`;
        return;
    }

    state.budgets.forEach((b) => {
        const col = document.createElement("div");
        col.className = "col-12 col-md-6";
        col.innerHTML = `
            <div class="card border-0 shadow-sm h-100" style="border-radius: var(--card-radius);">
                <div class="card-body">
                    <div class="d-flex justify-content-between align-items-start mb-2">
                        <div>
                            <span class="badge text-bg-light border mb-1">${b.department_code} · FY ${b.fiscal_year}</span>
                            <h6 class="fw-bold mb-0 dept-title"></h6>
                        </div>
                        <button type="button" class="btn btn-sm btn-outline-secondary act-edit-alloc">Edit</button>
                    </div>
                    <div class="progress mb-2" style="height: 8px;">
                        <div class="progress-bar ${b.utilization_pct >= 90 ? "bg-danger" : "bg-warning"}" style="width: ${Math.min(100, b.utilization_pct)}%"></div>
                    </div>
                    <div class="d-flex justify-content-between small text-muted">
                        <span>Allocated: <strong>${fmtPhp(b.allocated_amount)}</strong></span>
                        <span>Committed: <strong>${fmtPhp(b.committed_amount)}</strong></span>
                        <span>Remaining: <strong class="text-success">${fmtPhp(b.remaining_amount)}</strong></span>
                    </div>
                </div>
            </div>
        `;
        col.querySelector(".dept-title").textContent = b.department_name;
        col.querySelector(".act-edit-alloc").onclick = () => openAllocationModal(b.department_name, b.allocated_amount);
        grid.appendChild(col);
    });
}

async function loadDashboard({ silent = false } = {}) {
    if (state.dashboardInFlight && silent) return;
    state.dashboardInFlight = true;
    try {
        const res = await budgetService.getDashboard(state.session.accessToken, {
            fiscalYear: state.fiscalYear,
            status: state.statusFilter,
            search: state.searchQuery,
        });
        applyDashboardData(res, { persist: true });
    } catch (err) {
        if (!silent) showToast(err.message || "Unable to load budget data.", "error");
    } finally {
        state.dashboardInFlight = false;
    }
}

async function loadDepartments() {
    state.departments = (await budgetService.listDepartments(state.session.accessToken)) || [];
    syncAllocDeptDatalist();
}

function openBudgetRequestDetailModal(req) {
    const st = STATUS_META[req.status] || { label: req.status, cls: "text-bg-secondary" };
    document.getElementById("bdBudgetCode").textContent = req.budget_code || "—";
    document.getElementById("bdReqTicketCodes").textContent = req.is_direct_request
        ? `· ${req.request_code || "—"} · Direct Supply Stock Request`
        : `· ${req.request_code || "—"} · ${req.ticket_code || "—"}`;

    const stEl = document.getElementById("bdStatusBadge");
    stEl.className = `badge rounded-pill ${st.cls}`;
    stEl.textContent = st.label;

    const tpEl = document.getElementById("bdTypeBadge");
    tpEl.className = "badge rounded-pill text-bg-light border";
    tpEl.textContent = req.request_type === "asset_replacement"
        ? (req.is_direct_request ? "Campus Asset" : "Asset Replacement")
        : "Spare Part";

    document.getElementById("bdDeptLabel").textContent = `${req.department_code || "DEPT"} — ${req.department_name || "—"} (FY ${req.fiscal_year})`;
    document.getElementById("bdDeptAllocated").textContent = fmtPhp(req.department_allocated_budget);
    document.getElementById("bdDeptCommitted").textContent = fmtPhp(req.department_committed_budget);
    document.getElementById("bdDeptRemaining").textContent = fmtPhp(req.department_remaining_budget);
    document.getElementById("bdEstimatedCost").textContent = fmtPhp(req.estimated_cost);

    const impactBanner = document.getElementById("bdBudgetImpactBanner");
    if (req.status === "pending") {
        const projected = Number(req.department_remaining_budget || 0) - Number(req.estimated_cost || 0);
        if (projected >= 0) {
            impactBanner.className = "small p-2 rounded border bg-success-subtle text-success-emphasis border-success-subtle fw-semibold";
            impactBanner.textContent = `Sufficient funds — Projected remaining balance after approval: ${fmtPhp(projected)}`;
        } else {
            impactBanner.className = "small p-2 rounded border bg-danger-subtle text-danger-emphasis border-danger-subtle fw-semibold";
            impactBanner.textContent = `Insufficient funds — Exceeds remaining department budget by ${fmtPhp(Math.abs(projected))}`;
        }
        impactBanner.hidden = false;
    } else {
        impactBanner.hidden = true;
    }

    const reviewWrap = document.getElementById("bdReviewOutcomeWrap");
    if (req.status !== "pending" || req.order_reference || req.budget_remarks) {
        const parts = [];
        if (req.approved_amount !== null && req.approved_amount !== undefined) parts.push(`Approved: ${fmtPhp(req.approved_amount)}`);
        if (req.reviewed_by_name) {
            const revDate = req.reviewed_at ? ` (${new Date(req.reviewed_at).toLocaleString("en-PH", { dateStyle: "medium", timeStyle: "short" })})` : "";
            parts.push(`Reviewed by ${req.reviewed_by_name}${revDate}`);
        }
        if (req.order_reference) parts.push(`PO/Order Ref: ${req.order_reference}`);
        if (req.expected_delivery_date) parts.push(`Expected Delivery: ${req.expected_delivery_date}`);
        if (req.budget_remarks) parts.push(`Remarks: ${req.budget_remarks}`);
        document.getElementById("bdReviewOutcomeText").textContent = parts.join(" · ") || "—";
        reviewWrap.hidden = parts.length === 0;
    } else {
        reviewWrap.hidden = true;
    }

    const reqDate = req.created_at
        ? new Date(req.created_at).toLocaleString("en-PH", { dateStyle: "medium", timeStyle: "short" })
        : "";
    const reqAtEl = document.getElementById("bdRequestedAt");
    reqAtEl.innerHTML = reqDate ? `<i class="bi bi-clock me-1"></i>` : "";
    if (reqDate) reqAtEl.appendChild(document.createTextNode(reqDate));

    document.getElementById("bdItemName").textContent = req.item_name || "—";
    document.getElementById("bdItemQtyBadge").textContent = `Qty: ${req.quantity || 1}`;
    document.getElementById("bdSupplyRequester").textContent = req.requested_by_name || "Supply Office";
    document.getElementById("bdSupplyEmail").textContent = req.requested_by_email || "";
    document.getElementById("bdQuotationNotes").textContent = req.quotation_notes || "—";

    document.getElementById("bdMaintRequester").textContent = req.is_direct_request
        ? "Supply Office (Direct Request)"
        : (req.maintenance_requester_name || "Maintenance Technician");
    const maintDeptEl = document.getElementById("bdMaintDept");
    if (req.maintenance_requester_department && !req.is_direct_request) {
        maintDeptEl.textContent = req.maintenance_requester_department;
        maintDeptEl.hidden = false;
    } else {
        maintDeptEl.hidden = true;
    }
    document.getElementById("bdMaintEmail").textContent = req.is_direct_request ? "" : (req.maintenance_requester_email || "");
    document.getElementById("bdJustification").textContent = req.justification || "—";

    const invParts = [];
    if (req.spare_part_name) invParts.push(`Catalog Part: ${req.spare_part_name} (In Stock: ${req.spare_part_stock ?? 0})`);
    if (req.asset_tag) {
        const wr = WARRANTY_META[req.warranty_status] || WARRANTY_META.none;
        invParts.push(`Asset ${req.asset_tag} (${wr.label}${req.warranty_expires_at ? ` · Exp: ${req.warranty_expires_at}` : ""})`);
    }
    if (req.parts_request_status) invParts.push(`Procurement Status: ${req.parts_request_status}`);
    document.getElementById("bdInventoryText").textContent = invParts.join(" · ");
    document.getElementById("bdInventoryWrap").hidden = invParts.length === 0;

    document.getElementById("bdSupplyRemarks").textContent = req.supply_remarks || "";
    document.getElementById("bdSupplyRemarksWrap").hidden = !req.supply_remarks;

    const repLabel = req.is_direct_request
        ? "Supply Office (Direct Request)"
        : (req.reporter_name
            ? (req.reporter_school_id ? `${req.reporter_name} (${req.reporter_school_id})` : req.reporter_name)
            : "—");
    document.getElementById("bdReporter").textContent = repLabel;
    document.getElementById("bdReporterEmail").textContent = req.is_direct_request ? "" : (req.reporter_email || "");
    document.getElementById("bdLocation").textContent = `${req.ticket_building || "—"} · ${req.ticket_room || "—"}`;
    document.getElementById("bdTicketAsset").textContent = req.ticket_asset || "—";

    const filedDate = req.ticket_created_at
        ? new Date(req.ticket_created_at).toLocaleString("en-PH", { dateStyle: "medium", timeStyle: "short" })
        : "";
    document.getElementById("bdTicketMeta").textContent = [req.ticket_category_name, filedDate].filter(Boolean).join(" · ") || "—";
    document.getElementById("bdTicketDesc").textContent = req.is_direct_request
        ? "Standalone Supply Office procurement request (not linked to a maintenance report)."
        : (req.ticket_description || "No description recorded.");

    const photoWrap = document.getElementById("bdPhotoWrap");
    const photoImg = document.getElementById("bdPhotoImg");
    const safeUrl = safeMediaUrl(req.ticket_photo_url);
    if (safeUrl) {
        photoImg.src = safeUrl;
        photoWrap.hidden = false;
    } else {
        photoImg.removeAttribute("src");
        photoWrap.hidden = true;
    }

    const actionsWrap = document.getElementById("bdModalActions");
    actionsWrap.innerHTML = "";
    const detailModalEl = document.getElementById("budgetRequestDetailModal");
    const runAfterClose = (fn) => {
        bootstrap.Modal.getOrCreateInstance(detailModalEl).hide();
        fn(req);
    };
    if (req.status === "pending") {
        const bApprove = document.createElement("button");
        bApprove.type = "button";
        bApprove.className = "btn btn-sm btn-success fw-semibold";
        bApprove.innerHTML = `<i class="bi bi-check2-circle me-1"></i> Approve`;
        bApprove.onclick = () => runAfterClose(openApproveModal);
        const bDecline = document.createElement("button");
        bDecline.type = "button";
        bDecline.className = "btn btn-sm btn-outline-danger fw-semibold";
        bDecline.innerHTML = `<i class="bi bi-x-circle me-1"></i> Decline`;
        bDecline.onclick = () => runAfterClose(openRejectModal);
        actionsWrap.append(bApprove, bDecline);
    }

    bootstrap.Modal.getOrCreateInstance(detailModalEl).show();
}

function openApproveModal(req) {
    state.activeRequest = req;
    document.getElementById("approveSummaryText").textContent = `${req.budget_code}: ${req.quantity}x ${req.item_name} for ${req.department_name} (Remaining: ${fmtPhp(req.department_remaining_budget)})`;
    document.getElementById("approveAmountInput").value = fmtPhp(req.estimated_cost);
    document.getElementById("approveRemarksInput").value = "";
    bootstrap.Modal.getOrCreateInstance(document.getElementById("approveBudgetModal")).show();
}

function openRejectModal(req) {
    state.activeRequest = req;
    document.getElementById("rejectSummaryText").textContent = `${req.budget_code}: ${req.quantity}x ${req.item_name} (${fmtPhp(req.estimated_cost)} requested)`;
    document.getElementById("rejectReasonInput").value = "";
    bootstrap.Modal.getOrCreateInstance(document.getElementById("rejectBudgetModal")).show();
}

function openAllocationModal(deptName = "", amount = "") {
    document.getElementById("allocDeptInput").value = deptName || "";
    document.getElementById("allocYearInput").value = String(state.fiscalYear);
    document.getElementById("allocAmountInput").value = amount !== "" ? String(amount) : "";
    bootstrap.Modal.getOrCreateInstance(document.getElementById("allocationModal")).show();
}

function initHandlers() {
    const appEl = document.querySelector(".dashboard-app");
    document.getElementById("sidebarBrandToggle")?.addEventListener("click", () => {
        appEl?.classList.toggle("sidebar-expanded");
    });

    const fySel = document.getElementById("fiscalYearSelect");
    if (fySel) {
        fySel.innerHTML = [currentYear - 1, currentYear, currentYear + 1]
            .map((y) => `<option value="${y}" ${y === state.fiscalYear ? "selected" : ""}>${y}</option>`)
            .join("");
        fySel.addEventListener("change", () => {
            state.fiscalYear = Number(fySel.value);
            const cached = readBudgetCache(state.fiscalYear);
            if (cached) applyDashboardData(cached, { persist: false });
            else renderBudgetSkeletons();
            loadDashboard();
        });
    }

    document.querySelectorAll("[data-view-target]").forEach((el) => {
        el.addEventListener("click", (e) => { e.preventDefault(); switchView(el.getAttribute("data-view-target")); });
    });
    document.querySelectorAll("[data-mobile-view]").forEach((el) => {
        el.addEventListener("click", (e) => { e.preventDefault(); switchView(el.getAttribute("data-mobile-view")); });
    });

    document.querySelectorAll(".bud-pill").forEach((pill) => {
        pill.addEventListener("click", () => {
            state.statusFilter = pill.getAttribute("data-status") || "all";
            document.querySelectorAll(".bud-pill").forEach((p) => {
                const active = p === pill;
                p.classList.toggle("active", active);
                p.classList.toggle("btn-dark", active);
                p.classList.toggle("btn-outline-secondary", !active);
            });
            loadDashboard();
        });
    });

    let t;
    document.getElementById("budSearchInput")?.addEventListener("input", (e) => {
        clearTimeout(t);
        t = setTimeout(() => { state.searchQuery = e.target.value; loadDashboard(); }, 250);
    });

    document.getElementById("btnSetAllocation")?.addEventListener("click", () => openAllocationModal());

    document.getElementById("approveBudgetForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.activeRequest) return;
        const btn = document.getElementById("btnConfirmApproveBudget");
        const prevStatus = state.activeRequest.status;
        setButtonLoading(btn, true, "Approve Budget");
        try {
            const updated = await budgetService.approveRequest(state.session.accessToken, state.activeRequest.id, {
                budget_remarks: document.getElementById("approveRemarksInput").value.trim() || null,
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("approveBudgetModal")).hide();
            applyUpdatedBudgetRequest(updated, prevStatus);
            showToast("Budget approved! Supply Office notified to place the order.", "success");
            emitLiveSync("tickets");
        } catch (err) {
            showToast(err.message || "Unable to approve request.", "error");
        } finally {
            setButtonLoading(btn, false, "Approve Budget");
        }
    });

    document.getElementById("rejectBudgetForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.activeRequest) return;
        const btn = document.getElementById("btnConfirmRejectBudget");
        const prevStatus = state.activeRequest.status;
        setButtonLoading(btn, true, "Decline Request");
        try {
            const updated = await budgetService.rejectRequest(state.session.accessToken, state.activeRequest.id, {
                budget_remarks: document.getElementById("rejectReasonInput").value.trim(),
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("rejectBudgetModal")).hide();
            applyUpdatedBudgetRequest(updated, prevStatus);
            showToast("Budget request declined. Supply & Maintenance notified.", "info");
            emitLiveSync("tickets");
        } catch (err) {
            showToast(err.message || "Unable to decline request.", "error");
        } finally {
            setButtonLoading(btn, false, "Decline Request");
        }
    });

    document.getElementById("allocationForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const deptName = document.getElementById("allocDeptInput").value.trim();
        if (deptName.length < 2) {
            showToast("Department name must be at least 2 characters.", "error");
            return;
        }
        const btn = document.getElementById("btnSaveAllocation");
        setButtonLoading(btn, true, "Save Allocation");
        try {
            const saved = await budgetService.upsertAllocation(state.session.accessToken, {
                department_name: deptName,
                fiscal_year: Number(document.getElementById("allocYearInput").value),
                allocated_amount: Number(document.getElementById("allocAmountInput").value),
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("allocationModal")).hide();
            applyUpdatedAllocation(saved);
            showToast("Department budget allocation saved.", "success");
            emitLiveSync("departments");
        } catch (err) {
            showToast(err.message || "Unable to save allocation.", "error");
        } finally {
            setButtonLoading(btn, false, "Save Allocation");
        }
    });

    document.getElementById("budgetProfileForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("profileFeedback");
        const btn = document.getElementById("btnSaveBudgetProfile");
        setButtonLoading(btn, true, "Save Contact Details");
        try {
            const updated = await budgetService.updateProfile(state.session.accessToken, {
                phoneNumber: document.getElementById("profilePhoneInput").value.trim() || null,
            });
            updatePortalProfile("budget_office", updated);
            state.session.profile = updated;
            renderProfileUi(updated);
            showFeedback("profileFeedback", "Contact details saved.", "success");
        } catch (err) {
            showFeedback("profileFeedback", err.message || "Unable to update profile.", "error");
        } finally {
            setButtonLoading(btn, false, "Save Contact Details");
        }
    });

    document.getElementById("btnBudgetResetPwd")?.addEventListener("click", async function () {
        hideFeedback("profileResetFeedback");
        setButtonLoading(this, true, "Send Reset Link to Gmail");
        try {
            const res = await authService.requestProfilePasswordReset(state.session.accessToken);
            showFeedback("profileResetFeedback", res.message, "success");
        } catch (err) {
            showFeedback("profileResetFeedback", err.message || "Failed to send reset link.", "error");
        } finally {
            setButtonLoading(this, false, "Send Reset Link to Gmail");
        }
    });

    const handleLogout = async (e) => {
        e.preventDefault();
        clearBudgetCaches();
        await authService.logout(state.session.accessToken, "budget_office");
        clearPortalSession("budget_office");
        broadcastPortalLogout("budget_office", "logout");
        window.location.href = "login.html";
    };
    document.getElementById("navLogout")?.addEventListener("click", handleLogout);
    document.getElementById("mobileLogoutBtn")?.addEventListener("click", handleLogout);
}

document.addEventListener("DOMContentLoaded", async () => {
    const session = requirePortalSession("budget_office", "login.html");
    if (!session) return;
    state.session = session;

    renderProfileUi(session.profile);
    initHandlers();

    // Stale-while-revalidate: paint cached data immediately or show Bootstrap skeletons
    const cached = readBudgetCache(state.fiscalYear);
    if (cached) {
        applyDashboardData(cached, { persist: false });
    } else {
        renderBudgetSkeletons();
    }

    // Skip redundant /auth/me waterfall when a valid token & profile are already present in session
    const bootTasks = [loadDashboard({ silent: Boolean(cached) }), loadDepartments()];
    if (!session.profile || isAccessTokenExpiringSoon(session)) {
        bootTasks.push(
            authService.getMe(session.accessToken).then((fresh) => {
                updatePortalProfile("budget_office", fresh);
                state.session.profile = fresh;
                renderProfileUi(fresh);
            }).catch((err) => {
                if (err?.code === "SESSION_EXPIRED") return;
                if (err?.status === 401 || err?.status === 403) {
                    expirePortalSession("budget_office", { broadcast: true, loginPath: "login.html" });
                }
            })
        );
    }

    await Promise.all(bootTasks);

    const refresh = () => {
        if (document.visibilityState !== "visible") return;
        loadDashboard({ silent: true });
    };
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("focus", refresh);
    onLiveSync(refresh);
    setInterval(refresh, 15000);
});
