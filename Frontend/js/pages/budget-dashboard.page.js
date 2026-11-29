/**
 * CampusCare V1 — Budget Office Dashboard Controller
 */

import {
    broadcastPortalLogout,
    clearPortalSession,
    expirePortalSession,
    requirePortalSession,
    updatePortalProfile,
} from "../core/session.js";
import {
    emitLiveSync,
    hideFeedback,
    onLiveSync,
    setButtonLoading,
    showFeedback,
    showToast,
} from "../core/ui.js";
import { authService } from "../services/auth.service.js";
import { budgetService } from "../services/budget.service.js";

const STATUS_META = {
    pending: { label: "Pending Review", cls: "text-bg-warning" },
    approved_ordered: { label: "Approved & Ordered", cls: "text-bg-success" },
    rejected: { label: "Declined", cls: "text-bg-danger" },
};

const currentYear = new Date().getFullYear();

const state = {
    session: null,
    activeView: "viewBudgetRequests",
    fiscalYear: currentYear,
    statusFilter: "all",
    searchQuery: "",
    departments: [],
    budgets: [],
    requests: [],
    activeRequest: null,
};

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

        const top = document.createElement("div");
        top.className = "d-flex flex-wrap align-items-center justify-content-between gap-2 mb-2";
        const left = document.createElement("div");
        left.className = "d-flex flex-wrap align-items-center gap-2";
        const codeEl = document.createElement("strong");
        codeEl.textContent = `${req.budget_code} · ${req.request_code} (${req.ticket_code})`;
        const statusBadge = document.createElement("span");
        statusBadge.className = `badge rounded-pill ${st.cls}`;
        statusBadge.textContent = st.label;
        const deptBadge = document.createElement("span");
        deptBadge.className = "badge rounded-pill text-bg-light border";
        deptBadge.textContent = `${req.department_name} (FY ${req.fiscal_year})`;
        left.append(codeEl, statusBadge, deptBadge);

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
            btnApprove.innerHTML = `<i class="bi bi-bag-check me-1"></i> Approve &amp; Order`;
            btnApprove.onclick = () => openApproveModal(req);
            const btnReject = document.createElement("button");
            btnReject.className = "btn btn-sm btn-outline-danger fw-semibold";
            btnReject.innerHTML = `<i class="bi bi-x-circle me-1"></i> Decline`;
            btnReject.onclick = () => openRejectModal(req);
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

        if (req.order_reference || req.budget_remarks) {
            const line3 = document.createElement("div");
            line3.className = "mt-2 p-2 bg-light rounded border";
            line3.textContent = `${req.order_reference ? `Order Ref: ${req.order_reference} · ` : ""}${req.approved_amount ? `Approved: ${fmtPhp(req.approved_amount)} · ` : ""}${req.expected_delivery_date ? `ETA: ${req.expected_delivery_date} · ` : ""}${req.budget_remarks || ""}`.replace(/ · $/, "");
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
        grid.innerHTML = `<div class="col-12 text-muted small">No departments configured yet.</div>`;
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
        col.querySelector(".act-edit-alloc").onclick = () => openAllocationModal(b.department_id, b.allocated_amount);
        grid.appendChild(col);
    });
}

async function loadDashboard({ silent = false } = {}) {
    try {
        const res = await budgetService.getDashboard(state.session.accessToken, {
            fiscalYear: state.fiscalYear,
            status: state.statusFilter,
            search: state.searchQuery,
        });
        const k = res.kpis || {};
        document.getElementById("kpiTotalAllocated").textContent = fmtPhp(k.total_allocated);
        document.getElementById("kpiTotalCommitted").textContent = fmtPhp(k.total_committed);
        document.getElementById("kpiTotalRemaining").textContent = fmtPhp(k.total_remaining);
        document.getElementById("kpiPendingBudgetReqs").textContent = String(k.pending_requests || 0);
        state.budgets = res.budgets || [];
        state.requests = res.requests || [];
        renderRequests();
        renderDeptBudgets();
    } catch (err) {
        if (!silent) showToast(err.message || "Unable to load budget data.", "error");
    }
}

async function loadDepartments() {
    state.departments = (await budgetService.listDepartments(state.session.accessToken)) || [];
    const sel = document.getElementById("allocDeptSelect");
    if (sel) {
        sel.innerHTML = state.departments.map((d) => `<option value="${d.id}">${d.code} — ${d.name}</option>`).join("");
    }
}

function openApproveModal(req) {
    state.activeRequest = req;
    document.getElementById("approveSummaryText").textContent = `${req.budget_code}: ${req.quantity}x ${req.item_name} for ${req.department_name} (Remaining: ${fmtPhp(req.department_remaining_budget)})`;
    document.getElementById("approveAmountInput").value = String(req.estimated_cost);
    document.getElementById("approveOrderRefInput").value = "";
    document.getElementById("approveEtaInput").value = "";
    document.getElementById("approveRemarksInput").value = "";
    bootstrap.Modal.getOrCreateInstance(document.getElementById("approveOrderModal")).show();
}

function openRejectModal(req) {
    state.activeRequest = req;
    document.getElementById("rejectSummaryText").textContent = `${req.budget_code}: ${req.quantity}x ${req.item_name} (${fmtPhp(req.estimated_cost)} requested)`;
    document.getElementById("rejectReasonInput").value = "";
    bootstrap.Modal.getOrCreateInstance(document.getElementById("rejectBudgetModal")).show();
}

function openAllocationModal(deptId = null, amount = "") {
    if (deptId) document.getElementById("allocDeptSelect").value = String(deptId);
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

    document.getElementById("approveOrderForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.activeRequest) return;
        const btn = document.getElementById("btnConfirmApproveOrder");
        setButtonLoading(btn, true, "Approve & Order");
        try {
            await budgetService.approveAndOrder(state.session.accessToken, state.activeRequest.id, {
                approved_amount: Number(document.getElementById("approveAmountInput").value),
                order_reference: document.getElementById("approveOrderRefInput").value.trim(),
                expected_delivery_date: document.getElementById("approveEtaInput").value || null,
                budget_remarks: document.getElementById("approveRemarksInput").value.trim() || null,
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("approveOrderModal")).hide();
            showToast("Budget approved and item ordered! Supply Office notified.", "success");
            emitLiveSync("tickets");
            loadDashboard();
        } catch (err) {
            showToast(err.message || "Unable to approve request.", "error");
        } finally {
            setButtonLoading(btn, false, "Approve & Order");
        }
    });

    document.getElementById("rejectBudgetForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.activeRequest) return;
        const btn = document.getElementById("btnConfirmRejectBudget");
        setButtonLoading(btn, true, "Decline Request");
        try {
            await budgetService.rejectRequest(state.session.accessToken, state.activeRequest.id, {
                budget_remarks: document.getElementById("rejectReasonInput").value.trim(),
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("rejectBudgetModal")).hide();
            showToast("Budget request declined. Supply & Maintenance notified.", "info");
            emitLiveSync("tickets");
            loadDashboard();
        } catch (err) {
            showToast(err.message || "Unable to decline request.", "error");
        } finally {
            setButtonLoading(btn, false, "Decline Request");
        }
    });

    document.getElementById("allocationForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const btn = document.getElementById("btnSaveAllocation");
        setButtonLoading(btn, true, "Save Allocation");
        try {
            await budgetService.upsertAllocation(state.session.accessToken, {
                department_id: Number(document.getElementById("allocDeptSelect").value),
                fiscal_year: Number(document.getElementById("allocYearInput").value),
                allocated_amount: Number(document.getElementById("allocAmountInput").value),
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("allocationModal")).hide();
            showToast("Department budget allocation saved.", "success");
            loadDashboard();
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

    const verifyPromise = authService.getMe(session.accessToken).then((fresh) => {
        updatePortalProfile("budget_office", fresh);
        state.session.profile = fresh;
        renderProfileUi(fresh);
        return true;
    }).catch((err) => {
        if (err?.code === "SESSION_EXPIRED") return false;
        expirePortalSession("budget_office", { broadcast: true, loginPath: "login.html" });
        return false;
    });

    await Promise.all([verifyPromise, loadDepartments(), loadDashboard()]);

    const refresh = () => {
        if (document.visibilityState !== "visible") return;
        loadDashboard({ silent: true });
    };
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("focus", refresh);
    onLiveSync(refresh);
    setInterval(refresh, 8000);
});
