/**
 * CampusCare V1 — Supply Office Dashboard Controller
 */

import {
    broadcastPortalLogout,
    clearPortalSession,
    expirePortalSession,
    requirePortalSession,
    updatePortalProfile,
} from "../core/session.js";
import {
    bindPasswordStrength,
    bindPasswordToggles,
    emitLiveSync,
    escapeHtml,
    hideFeedback,
    onLiveSync,
    safeMediaUrl,
    setButtonLoading,
    showFeedback,
    showToast,
} from "../core/ui.js";
import { authService } from "../services/auth.service.js?v=20261127e";
import { supplyService } from "../services/supply.service.js?v=20261127e";

const REQ_STATUS_META = {
    pending_supply: { label: "Pending Supply", cls: "text-bg-warning" },
    awaiting_budget: { label: "Awaiting Budget", cls: "text-bg-primary" },
    ordered: { label: "Ordered — Awaiting Arrival", cls: "text-bg-info" },
    arrived: { label: "Arrived at Supply", cls: "text-bg-success" },
    issued: { label: "Issued", cls: "text-bg-success" },
    budget_rejected: { label: "Budget Declined", cls: "text-bg-danger" },
    cancelled: { label: "Cancelled", cls: "text-bg-secondary" },
};

const WARRANTY_META = {
    active: { label: "Warranty Active", cls: "text-bg-success" },
    expired: { label: "Warranty Expired", cls: "text-bg-danger" },
    none: { label: "No Warranty", cls: "text-bg-secondary" },
};

const state = {
    session: null,
    activeView: "viewRequests",
    statusFilter: "all",
    searchQuery: "",
    partsSearch: "",
    lowStockOnly: false,
    partsCategory: "",
    assetWarranty: "",
    assetSearch: "",
    requests: [],
    parts: [],
    assets: [],
    categories: [],
    departments: [],
    activeRequest: null,
    issueSelectedPartId: null,
    editingPart: null,
    deletingPart: null,
    editingAsset: null,
};

function fmtCurrency(v) {
    return v === null || v === undefined ? "—" : `₱${Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function renderProfileUi(profile) {
    if (!profile) return;
    const initials = `${(profile.first_name || "S")[0]}${(profile.last_name || "")[0] || ""}`.toUpperCase();
    document.querySelectorAll(".user-initials").forEach((el) => { el.textContent = initials; });
    document.querySelectorAll(".user-display-name").forEach((el) => { el.textContent = profile.display_name || "Supply Office"; });
    document.querySelectorAll(".user-greeting-name").forEach((el) => { el.textContent = profile.first_name || "Supply Office"; });
    document.querySelectorAll(".user-email-text").forEach((el) => { el.textContent = profile.email || ""; });
    const firstInput = document.getElementById("profileFirstNameInput");
    const middleInput = document.getElementById("profileMiddleNameInput");
    const lastInput = document.getElementById("profileLastNameInput");
    if (firstInput) firstInput.value = profile.first_name || "";
    if (middleInput) middleInput.value = profile.middle_name || "";
    if (lastInput) lastInput.value = profile.last_name || "";
}

function switchView(viewId) {
    state.activeView = viewId;
    document.querySelectorAll(".dash-view").forEach((el) => {
        el.hidden = el.id !== viewId;
    });
    document.querySelectorAll("[data-view-target]").forEach((el) => {
        el.classList.toggle("active", el.getAttribute("data-view-target") === viewId);
    });
    document.querySelectorAll("[data-mobile-view]").forEach((el) => {
        el.classList.toggle("active", el.getAttribute("data-mobile-view") === viewId);
    });
    if (viewId === "viewRequests") loadRequests();
    else if (viewId === "viewInventory") loadInventory();
    else if (viewId === "viewAssets") loadAssets();
}

function populateCatalogSelects() {
    const catOpts = state.categories.map((c) => `<option value="${c.id}">${c.name}</option>`).join("");
    const deptOpts = state.departments.map((d) => `<option value="${d.id}">${d.code} — ${d.name}</option>`).join("");
    ["partCatSelect", "assetCatSelect"].forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.innerHTML = catOpts;
    });
    const partsCatFilter = document.getElementById("partsCategoryFilter");
    if (partsCatFilter) {
        const currentVal = state.partsCategory || partsCatFilter.value || "";
        partsCatFilter.innerHTML = `<option value="">All Categories</option>${catOpts}`;
        partsCatFilter.value = currentVal;
    }
    ["escDeptSelect", "assetDeptSelect"].forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.innerHTML = deptOpts;
    });
}

async function loadCatalogs() {
    const [cats, depts, parts, assets] = await Promise.all([
        supplyService.listCategories(state.session.accessToken),
        supplyService.listDepartments(state.session.accessToken),
        supplyService.listParts(state.session.accessToken),
        supplyService.listAssets(state.session.accessToken),
    ]);
    state.categories = cats || [];
    state.departments = depts || [];
    state.parts = parts || [];
    state.assets = assets || [];
    populateCatalogSelects();
}

function renderRequests() {
    const listEl = document.getElementById("requestsList");
    if (!listEl) return;
    listEl.innerHTML = "";
    if (!state.requests.length) {
        listEl.innerHTML = `
            <div class="text-center text-muted py-5">
                <i class="bi bi-inbox fs-2 d-block mb-2 opacity-50"></i>
                <div class="small fw-semibold">No supply requests match this filter.</div>
            </div>
        `;
        return;
    }

    state.requests.forEach((req) => {
        const st = REQ_STATUS_META[req.status] || { label: req.status, cls: "text-bg-secondary" };
        const wr = WARRANTY_META[req.warranty_status] || WARRANTY_META.none;
        const card = document.createElement("div");
        card.className = "border rounded-3 p-3 bg-white";
        card.style.cursor = "pointer";
        card.title = "Click to inspect full ticket, reporter, and request details";
        card.addEventListener("click", () => openRequestDetailModal(req));

        const top = document.createElement("div");
        top.className = "d-flex flex-wrap align-items-center justify-content-between gap-2 mb-2";
        const leftTop = document.createElement("div");
        leftTop.className = "d-flex flex-wrap align-items-center gap-2";
        const codeSpan = document.createElement("strong");
        codeSpan.className = "text-primary";
        codeSpan.textContent = `${req.request_code} · ${req.ticket_code}`;
        const badge = document.createElement("span");
        badge.className = `badge rounded-pill ${st.cls}`;
        badge.textContent = st.label;
        const typeBadge = document.createElement("span");
        typeBadge.className = "badge rounded-pill text-bg-light border";
        typeBadge.textContent = req.request_type === "asset_replacement" ? "Asset Replacement" : "Spare Part";
        leftTop.append(codeSpan, badge, typeBadge);
        if (req.asset_tag) {
            const wBadge = document.createElement("span");
            wBadge.className = `badge rounded-pill ${wr.cls}`;
            wBadge.textContent = `${req.asset_tag}: ${wr.label}`;
            leftTop.appendChild(wBadge);
        }

        const actions = document.createElement("div");
        actions.className = "d-flex flex-wrap gap-2";
        if (req.status === "pending_supply") {
            const btnIssue = document.createElement("button");
            btnIssue.className = "btn btn-sm btn-success fw-semibold";
            btnIssue.innerHTML = `<i class="bi bi-check2-circle me-1"></i> Issue from Stock`;
            btnIssue.onclick = (e) => { e.stopPropagation(); openIssueModal(req); };
            const btnBudget = document.createElement("button");
            btnBudget.className = "btn btn-sm btn-outline-primary fw-semibold";
            btnBudget.innerHTML = `<i class="bi bi-cash-coin me-1"></i> Request Budget`;
            btnBudget.onclick = (e) => { e.stopPropagation(); openEscalateModal(req); };
            actions.append(btnIssue, btnBudget);
        } else if (req.status === "ordered") {
            const btnArrive = document.createElement("button");
            btnArrive.className = "btn btn-sm btn-primary fw-semibold";
            btnArrive.innerHTML = `<i class="bi bi-truck me-1"></i> Mark Arrived`;
            btnArrive.onclick = (e) => { e.stopPropagation(); openArriveModal(req); };
            actions.appendChild(btnArrive);
        } else if (req.status === "arrived") {
            const btnIssueNow = document.createElement("button");
            btnIssueNow.className = "btn btn-sm btn-success fw-semibold";
            btnIssueNow.innerHTML = `<i class="bi bi-check2-circle me-1"></i> Issue to Maintenance`;
            btnIssueNow.onclick = (e) => { e.stopPropagation(); openIssueModal(req); };
            actions.appendChild(btnIssueNow);
        } else if (req.status === "budget_rejected") {
            const btnReEsc = document.createElement("button");
            btnReEsc.className = "btn btn-sm btn-outline-primary fw-semibold";
            btnReEsc.innerHTML = `<i class="bi bi-arrow-repeat me-1"></i> Resubmit Budget`;
            btnReEsc.onclick = (e) => { e.stopPropagation(); openEscalateModal(req); };
            actions.appendChild(btnReEsc);
        }

        top.append(leftTop, actions);

        const body = document.createElement("div");
        body.className = "small text-dark";
        const itemLine = document.createElement("div");
        itemLine.className = "fw-semibold";
        itemLine.textContent = `${req.quantity}x ${req.item_name} — ${req.ticket_asset} (${req.ticket_building} · ${req.ticket_room})`;
        const justLine = document.createElement("div");
        justLine.className = "text-muted mt-1";
        const reporterText = req.reporter_name ? ` · Reporter: ${req.reporter_name}` : "";
        justLine.textContent = `Requested by ${req.requester_name}${reporterText} — ${req.justification}`;
        body.append(itemLine, justLine);

        if (req.spare_part_name) {
            const stockLine = document.createElement("div");
            stockLine.className = "text-muted mt-1";
            stockLine.textContent = `Catalog Part: ${req.spare_part_name} (In Stock: ${req.spare_part_stock ?? 0})`;
            body.appendChild(stockLine);
        }
        if (req.budget_request) {
            const br = req.budget_request;
            const brLine = document.createElement("div");
            brLine.className = "mt-2 p-2 bg-light rounded border small";
            brLine.textContent = `${br.budget_code} · ${br.department_name} · Est: ${fmtCurrency(br.estimated_cost)}${br.order_reference ? ` · Order Ref: ${br.order_reference}` : ""}${br.budget_remarks ? ` · Note: ${br.budget_remarks}` : ""}`;
            body.appendChild(brLine);
        }

        card.append(top, body);
        listEl.appendChild(card);
    });
}

async function loadRequests({ silent = false } = {}) {
    try {
        const res = await supplyService.getDashboard(state.session.accessToken, {
            status: state.statusFilter,
            search: state.searchQuery,
        });
        const s = res.stats || {};
        document.getElementById("kpiPendingSupply").textContent = String(s.pending_supply || 0);
        document.getElementById("kpiAwaitingBudget").textContent = String(s.awaiting_budget || 0);
        document.getElementById("kpiOrderedArrived").textContent = String((s.ordered || 0) + (s.arrived || 0));
        document.getElementById("kpiLowStock").textContent = String(s.low_stock_parts || 0);
        state.requests = res.requests || [];
        renderRequests();
    } catch (err) {
        if (!silent) showToast(err.message || "Unable to load requests.", "error");
    }
}

async function loadInventory() {
    try {
        const [parts, txs] = await Promise.all([
            supplyService.listParts(state.session.accessToken, {
                categoryId: state.partsCategory || null,
                search: state.partsSearch,
                lowStockOnly: state.lowStockOnly,
            }),
            supplyService.listTransactions(state.session.accessToken),
        ]);
        if (!state.partsSearch && !state.lowStockOnly && !state.partsCategory) state.parts = parts || [];

        const tbody = document.getElementById("partsTableBody");
        tbody.innerHTML = "";
        if (!parts.length) {
            tbody.innerHTML = `<tr><td colspan="6" class="text-center text-muted py-3">No spare parts found.</td></tr>`;
        } else {
            parts.forEach((p) => {
                const tr = document.createElement("tr");
                tr.innerHTML = `
                    <td class="fw-semibold"></td>
                    <td></td>
                    <td></td>
                    <td><span class="badge ${p.is_low_stock ? "text-bg-danger" : "text-bg-light border"}">${p.quantity_on_hand} ${p.unit}</span></td>
                    <td>${fmtCurrency(p.unit_cost)}</td>
                    <td class="text-end">
                        <button type="button" class="btn btn-xs btn-sm btn-outline-secondary me-1 act-edit">Edit</button>
                        <button type="button" class="btn btn-xs btn-sm btn-outline-danger act-delete">Delete</button>
                    </td>
                `;
                tr.children[0].textContent = p.sku;
                tr.children[1].textContent = p.name;
                tr.children[2].textContent = p.category_name;
                tr.querySelector(".act-edit").onclick = () => openPartModal(p);
                tr.querySelector(".act-delete").onclick = () => openDeletePartModal(p);
                tbody.appendChild(tr);
            });
        }

        const txBody = document.getElementById("transactionsTableBody");
        txBody.innerHTML = "";
        if (!txs.length) {
            txBody.innerHTML = `<tr><td colspan="6" class="text-center text-muted py-3">No transactions recorded yet.</td></tr>`;
        } else {
            txs.slice(0, 20).forEach((t) => {
                const tr = document.createElement("tr");
                tr.innerHTML = `
                    <td></td>
                    <td><span class="badge text-bg-light border">${t.transaction_type}</span></td>
                    <td class="${t.quantity_delta >= 0 ? "text-success fw-bold" : "text-danger fw-bold"}">${t.quantity_delta >= 0 ? `+${t.quantity_delta}` : t.quantity_delta}</td>
                    <td>${t.balance_after}</td>
                    <td></td>
                    <td class="text-muted">${t.created_at ? new Date(t.created_at).toLocaleString() : ""}</td>
                `;
                tr.children[0].textContent = `${t.spare_part_name} (${t.sku})`;
                tr.children[4].textContent = t.remarks || "—";
                txBody.appendChild(tr);
            });
        }
    } catch (err) {
        showToast(err.message || "Unable to load inventory.", "error");
    }
}

async function loadAssets() {
    try {
        const assets = await supplyService.listAssets(state.session.accessToken, {
            warrantyStatus: state.assetWarranty || null,
            search: state.assetSearch,
        });
        if (!state.assetWarranty && !state.assetSearch) state.assets = assets || [];

        const tbody = document.getElementById("assetsTableBody");
        tbody.innerHTML = "";
        if (!assets.length) {
            tbody.innerHTML = `<tr><td colspan="6" class="text-center text-muted py-3">No assets found.</td></tr>`;
            return;
        }
        assets.forEach((a) => {
            const wm = WARRANTY_META[a.warranty_status] || WARRANTY_META.none;
            const tr = document.createElement("tr");
            tr.innerHTML = `
                <td class="fw-semibold"></td>
                <td></td>
                <td></td>
                <td></td>
                <td><span class="badge rounded-pill ${wm.cls}">${wm.label}</span><div class="text-muted" style="font-size:0.72rem;">${a.warranty_expires_at || ""}</div></td>
                <td class="text-end"><button type="button" class="btn btn-sm btn-outline-secondary act-edit">Edit</button></td>
            `;
            tr.children[0].textContent = a.asset_tag;
            tr.children[1].textContent = a.name;
            tr.children[2].textContent = a.department_name;
            tr.children[3].textContent = `${a.building} · ${a.room}`;
            tr.querySelector(".act-edit").onclick = () => openAssetModal(a);
            tbody.appendChild(tr);
        });
    } catch (err) {
        showToast(err.message || "Unable to load assets.", "error");
    }
}

function openRequestDetailModal(req) {
    const st = REQ_STATUS_META[req.status] || { label: req.status, cls: "text-bg-secondary" };
    document.getElementById("rdReqCode").textContent = req.request_code;
    document.getElementById("rdTicketCode").textContent = `· ${req.ticket_code}`;

    const stWrap = document.getElementById("rdStatusBadge");
    stWrap.className = `badge rounded-pill ${st.cls}`;
    stWrap.textContent = st.label;

    const tpWrap = document.getElementById("rdTypeBadge");
    tpWrap.className = "badge rounded-pill text-bg-light border";
    tpWrap.textContent = req.request_type === "asset_replacement" ? "Asset Replacement" : "Spare Part";

    const repLabel = req.reporter_name
        ? (req.reporter_school_id ? `${req.reporter_name} (${req.reporter_school_id})` : req.reporter_name)
        : "—";
    document.getElementById("rdReporter").textContent = repLabel;
    document.getElementById("rdReporterEmail").textContent = req.reporter_email || "";
    document.getElementById("rdLocation").textContent = `${req.ticket_building || "—"} · ${req.ticket_room || "—"}`;
    document.getElementById("rdTicketAsset").textContent = req.ticket_asset || "—";

    const filedDate = req.ticket_created_at
        ? new Date(req.ticket_created_at).toLocaleString("en-PH", { dateStyle: "medium", timeStyle: "short" })
        : "";
    document.getElementById("rdTicketMeta").textContent = [req.ticket_category_name, filedDate].filter(Boolean).join(" · ") || "—";
    document.getElementById("rdTicketDesc").textContent = req.ticket_description || "No description recorded.";

    const photoWrap = document.getElementById("rdPhotoWrap");
    const photoImg = document.getElementById("rdPhotoImg");
    const safeUrl = safeMediaUrl(req.ticket_photo_url);
    if (safeUrl) {
        photoImg.src = safeUrl;
        photoWrap.hidden = false;
    } else {
        photoImg.removeAttribute("src");
        photoWrap.hidden = true;
    }

    const reqDate = req.created_at
        ? new Date(req.created_at).toLocaleString("en-PH", { dateStyle: "medium", timeStyle: "short" })
        : "";
    const reqAtEl = document.getElementById("rdRequestedAt");
    reqAtEl.innerHTML = reqDate ? `<i class="bi bi-clock me-1"></i>` : "";
    if (reqDate) reqAtEl.appendChild(document.createTextNode(reqDate));

    document.getElementById("rdItemName").textContent = req.item_name || "—";
    document.getElementById("rdItemQtyBadge").textContent = `Qty: ${req.quantity || 1}`;
    document.getElementById("rdRequester").textContent = req.requester_name || "—";
    const deptBadge = document.getElementById("rdRequesterDept");
    if (req.requester_department) {
        deptBadge.textContent = req.requester_department;
        deptBadge.hidden = false;
    } else {
        deptBadge.hidden = true;
    }
    document.getElementById("rdRequesterEmail").textContent = req.requester_email || "";
    document.getElementById("rdJustification").textContent = req.justification || "—";

    const invParts = [];
    if (req.spare_part_name) invParts.push(`Catalog Part: ${req.spare_part_name} (In Stock: ${req.spare_part_stock ?? 0})`);
    if (req.asset_tag) {
        const wr = WARRANTY_META[req.warranty_status] || WARRANTY_META.none;
        invParts.push(`Asset ${req.asset_tag} (${wr.label}${req.warranty_expires_at ? ` · Exp: ${req.warranty_expires_at}` : ""})`);
    }
    if (req.department_name) invParts.push(`Department: ${req.department_name}`);
    document.getElementById("rdInventoryText").textContent = invParts.join(" · ");
    document.getElementById("rdInventoryWrap").hidden = invParts.length === 0;

    const br = req.budget_request;
    if (br) {
        const brParts = [
            `${br.budget_code} (${br.department_name} · FY ${br.fiscal_year})`,
            `Estimated: ${fmtCurrency(br.estimated_cost)}`,
        ];
        if (br.approved_amount !== null && br.approved_amount !== undefined) {
            brParts.push(`Approved: ${fmtCurrency(br.approved_amount)}`);
        }
        if (br.order_reference) brParts.push(`PO/Order Ref: ${br.order_reference}`);
        if (br.expected_delivery_date) brParts.push(`Expected Delivery: ${br.expected_delivery_date}`);
        if (br.budget_remarks) brParts.push(`Note: ${br.budget_remarks}`);
        document.getElementById("rdBudgetText").textContent = brParts.join(" · ");
        document.getElementById("rdBudgetWrap").hidden = false;
    } else {
        document.getElementById("rdBudgetWrap").hidden = true;
    }

    document.getElementById("rdSupplyRemarks").textContent = req.supply_remarks || "";
    document.getElementById("rdSupplyRemarksWrap").hidden = !req.supply_remarks;

    const actionsWrap = document.getElementById("rdModalActions");
    actionsWrap.innerHTML = "";
    const detailModalEl = document.getElementById("requestDetailModal");
    const runAfterClose = (fn) => {
        bootstrap.Modal.getOrCreateInstance(detailModalEl).hide();
        fn(req);
    };
    if (req.status === "pending_supply") {
        const b1 = document.createElement("button");
        b1.type = "button";
        b1.className = "btn btn-sm btn-success fw-semibold";
        b1.innerHTML = `<i class="bi bi-check2-circle me-1"></i> Issue from Stock`;
        b1.onclick = () => runAfterClose(openIssueModal);
        const b2 = document.createElement("button");
        b2.type = "button";
        b2.className = "btn btn-sm btn-outline-primary fw-semibold";
        b2.innerHTML = `<i class="bi bi-cash-coin me-1"></i> Request Budget`;
        b2.onclick = () => runAfterClose(openEscalateModal);
        actionsWrap.append(b1, b2);
    } else if (req.status === "ordered") {
        const b1 = document.createElement("button");
        b1.type = "button";
        b1.className = "btn btn-sm btn-primary fw-semibold";
        b1.innerHTML = `<i class="bi bi-truck me-1"></i> Mark Arrived`;
        b1.onclick = () => runAfterClose(openArriveModal);
        actionsWrap.appendChild(b1);
    } else if (req.status === "arrived") {
        const b1 = document.createElement("button");
        b1.type = "button";
        b1.className = "btn btn-sm btn-success fw-semibold";
        b1.innerHTML = `<i class="bi bi-check2-circle me-1"></i> Issue to Maintenance`;
        b1.onclick = () => runAfterClose(openIssueModal);
        actionsWrap.appendChild(b1);
    } else if (req.status === "budget_rejected") {
        const b1 = document.createElement("button");
        b1.type = "button";
        b1.className = "btn btn-sm btn-outline-primary fw-semibold";
        b1.innerHTML = `<i class="bi bi-arrow-repeat me-1"></i> Resubmit Budget`;
        b1.onclick = () => runAfterClose(openEscalateModal);
        actionsWrap.appendChild(b1);
    }

    bootstrap.Modal.getOrCreateInstance(detailModalEl).show();
}

function formatPartDisplayLabel(part) {
    return `${part.sku} · ${part.name}`;
}

function resolveTypedIssuePart(rawText) {
    const query = String(rawText || "").trim().toLowerCase();
    if (!query) return null;
    if (state.issueSelectedPartId) {
        const selected = state.parts.find((p) => String(p.id) === String(state.issueSelectedPartId));
        if (selected && formatPartDisplayLabel(selected).toLowerCase() === query) {
            return selected;
        }
    }
    const exactMatches = state.parts.filter(
        (p) =>
            formatPartDisplayLabel(p).toLowerCase() === query ||
            String(p.sku || "").toLowerCase() === query ||
            String(p.name || "").toLowerCase() === query
    );
    return exactMatches.length === 1 ? exactMatches[0] : null;
}

function renderIssuePartSuggestions(query = "") {
    const box = document.getElementById("issuePartSuggestions");
    if (!box) return;
    const term = String(query || "").trim().toLowerCase();
    const matches = state.parts.filter((p) => {
        if (!term) return true;
        return (
            String(p.sku || "").toLowerCase().includes(term) ||
            String(p.name || "").toLowerCase().includes(term) ||
            formatPartDisplayLabel(p).toLowerCase().includes(term)
        );
    });
    box.innerHTML = "";
    if (!matches.length) {
        box.innerHTML = `<div class="list-group-item small text-danger py-2 px-3">Part does not exist in inventory.</div>`;
        box.hidden = false;
        return;
    }
    const reqQty = Number(state.activeRequest?.quantity || 1);
    matches.slice(0, 3).forEach((p) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "list-group-item list-group-item-action py-2 px-3 small d-flex justify-content-between align-items-center gap-2";
        const stockCls = p.quantity_on_hand < reqQty ? "text-bg-danger" : "text-bg-light border";
        btn.innerHTML = `
            <span class="text-truncate"><strong>${escapeHtml(p.sku)}</strong> · ${escapeHtml(p.name)}</span>
            <span class="badge ${stockCls} flex-shrink-0">Stock: ${p.quantity_on_hand} ${escapeHtml(p.unit || "pcs")}</span>
        `;
        btn.addEventListener("mousedown", (ev) => {
            ev.preventDefault();
            state.issueSelectedPartId = p.id;
            const inputEl = document.getElementById("issuePartInput");
            if (inputEl) {
                inputEl.value = formatPartDisplayLabel(p);
                inputEl.classList.remove("is-invalid");
            }
            hideFeedback("issueFormFeedback");
            box.hidden = true;
        });
        box.appendChild(btn);
    });
    box.hidden = false;
}

function openIssueModal(req) {
    state.activeRequest = req;
    hideFeedback("issueFormFeedback");
    document.getElementById("issueSummaryText").textContent = `${req.request_code}: ${req.quantity}x ${req.item_name} for ${req.ticket_code}`;
    const partInput = document.getElementById("issuePartInput");
    partInput.classList.remove("is-invalid");
    const prelinked = req.spare_part_id
        ? state.parts.find((p) => String(p.id) === String(req.spare_part_id))
        : null;
    state.issueSelectedPartId = prelinked ? prelinked.id : null;
    partInput.value = prelinked ? formatPartDisplayLabel(prelinked) : "";
    const suggestionsBox = document.getElementById("issuePartSuggestions");
    if (suggestionsBox) suggestionsBox.hidden = true;

    const assetSel = document.getElementById("issueAssetSelect");
    assetSel.innerHTML = `<option value="">-- Optional asset link --</option>` +
        state.assets.map((a) => `<option value="${a.id}">${a.asset_tag} · ${a.name}</option>`).join("");
    assetSel.value = req.asset_id || "";
    document.getElementById("issueRemarksInput").value = "";
    bootstrap.Modal.getOrCreateInstance(document.getElementById("issueModal")).show();
}

function openEscalateModal(req) {
    state.activeRequest = req;
    document.getElementById("escalateSummaryText").textContent = `${req.request_code}: ${req.quantity}x ${req.item_name} (${req.ticket_code})`;
    if (req.department_id) document.getElementById("escDeptSelect").value = String(req.department_id);
    document.getElementById("escCostInput").value = "";
    document.getElementById("escQuoteInput").value = "";
    bootstrap.Modal.getOrCreateInstance(document.getElementById("escalateBudgetModal")).show();
}

function openArriveModal(req) {
    state.activeRequest = req;
    document.getElementById("arriveSummaryText").textContent = `${req.request_code}: ${req.quantity}x ${req.item_name} (Ref: ${req.budget_request?.order_reference || "—"})`;
    document.getElementById("arriveRemarksInput").value = "";
    document.getElementById("arriveIssueNow").checked = true;
    bootstrap.Modal.getOrCreateInstance(document.getElementById("arriveModal")).show();
}

function categorySkuPrefix(categoryName) {
    const tokens = String(categoryName || "").match(/[A-Za-z0-9]+/g) || [];
    if (!tokens.length) return "PART";
    const first = tokens[0].toUpperCase();
    if (first.length === 1 && tokens.length > 1) {
        return (first + tokens[1].toUpperCase()).slice(0, 4);
    }
    return first.slice(0, 4);
}

function updateAutoSkuPreview() {
    if (state.editingPart) return;
    const catId = Number(document.getElementById("partCatSelect")?.value || 0);
    const cat = state.categories.find((c) => Number(c.id) === catId);
    const prefix = categorySkuPrefix(cat?.name);
    const re = new RegExp(`^${prefix}-(\\d+)$`);
    let maxNum = 0;
    state.parts.forEach((p) => {
        const m = String(p.sku || "").toUpperCase().match(re);
        if (m) maxNum = Math.max(maxNum, Number(m[1]));
    });
    const skuInput = document.getElementById("partSkuInput");
    if (skuInput) skuInput.value = `${prefix}-${String(maxNum + 1).padStart(4, "0")}`;
}

function clearPartFormErrors() {
    hideFeedback("partFormFeedback");
    ["partCatSelect", "partNameInput", "partQtyInput", "partCostInput"].forEach((id) => {
        document.getElementById(id)?.classList.remove("is-invalid");
    });
}

function openPartModal(part = null) {
    state.editingPart = part;
    clearPartFormErrors();
    document.getElementById("partModalTitle").textContent = part ? `Edit ${part.sku}` : "Add Spare Part";
    const skuInput = document.getElementById("partSkuInput");
    if (part?.category_id) document.getElementById("partCatSelect").value = String(part.category_id);
    if (part) {
        skuInput.value = part.sku || "";
    } else {
        updateAutoSkuPreview();
    }
    document.getElementById("partNameInput").value = part?.name || "";
    const unitSelect = document.getElementById("partUnitInput");
    unitSelect.querySelectorAll("option[data-custom-unit]").forEach((opt) => opt.remove());
    const targetUnit = part?.unit || "pcs";
    if (!Array.from(unitSelect.options).some((opt) => opt.value === targetUnit)) {
        const customOpt = document.createElement("option");
        customOpt.value = targetUnit;
        customOpt.textContent = targetUnit;
        customOpt.dataset.customUnit = "true";
        unitSelect.appendChild(customOpt);
    }
    unitSelect.value = targetUnit;
    document.getElementById("partQtyWrap").hidden = false;
    document.getElementById("partQtyLabel").textContent = part ? "Stock Qty *" : "Initial Qty *";
    const qtyInput = document.getElementById("partQtyInput");
    qtyInput.required = true;
    qtyInput.min = part ? "0" : "1";
    qtyInput.value = part ? String(part.quantity_on_hand ?? 0) : "";
    document.getElementById("partCostInput").value = part?.unit_cost ?? "";
    bootstrap.Modal.getOrCreateInstance(document.getElementById("partModal")).show();
}

function openDeletePartModal(part) {
    state.deletingPart = part;
    hideFeedback("deletePartFeedback");
    document.getElementById("deletePartLabel").textContent = `${part.sku} · ${part.name}`;
    bootstrap.Modal.getOrCreateInstance(document.getElementById("deletePartConfirmModal")).show();
}

function openAssetModal(asset = null) {
    state.editingAsset = asset;
    document.getElementById("assetModalTitle").textContent = asset ? `Edit ${asset.asset_tag}` : "Register Campus Asset";
    const tagInput = document.getElementById("assetTagInput");
    tagInput.value = asset?.asset_tag || "";
    tagInput.readOnly = Boolean(asset);
    document.getElementById("assetNameInput").value = asset?.name || "";
    if (asset?.category_id) document.getElementById("assetCatSelect").value = String(asset.category_id);
    if (asset?.department_id) document.getElementById("assetDeptSelect").value = String(asset.department_id);
    document.getElementById("assetBuildingInput").value = asset?.building || "";
    document.getElementById("assetRoomInput").value = asset?.room || "";
    document.getElementById("assetSerialInput").value = asset?.serial_number || "";
    document.getElementById("assetSupplierInput").value = asset?.supplier || "";
    document.getElementById("assetPurchaseDate").value = asset?.purchase_date || "";
    document.getElementById("assetWarrantyDate").value = asset?.warranty_expires_at || "";
    bootstrap.Modal.getOrCreateInstance(document.getElementById("assetModal")).show();
}

function initHandlers() {
    bindPasswordToggles();
    bindPasswordStrength(
        document.getElementById("supplyNewPwdInput"),
        document.getElementById("supplyPwdStrengthBar"),
        document.getElementById("supplyPwdStrengthText"),
        8
    );

    const appEl = document.querySelector(".dashboard-app");
    document.getElementById("sidebarBrandToggle")?.addEventListener("click", () => {
        appEl?.classList.toggle("sidebar-expanded");
    });

    document.querySelectorAll("[data-view-target]").forEach((el) => {
        el.addEventListener("click", (e) => { e.preventDefault(); switchView(el.getAttribute("data-view-target")); });
    });
    document.querySelectorAll("[data-mobile-view]").forEach((el) => {
        el.addEventListener("click", (e) => { e.preventDefault(); switchView(el.getAttribute("data-mobile-view")); });
    });

    document.querySelectorAll(".req-pill").forEach((pill) => {
        pill.addEventListener("click", () => {
            state.statusFilter = pill.getAttribute("data-status") || "all";
            document.querySelectorAll(".req-pill").forEach((p) => {
                p.classList.toggle("active", p === pill);
            });
            loadRequests();
        });
    });

    let t1;
    document.getElementById("reqSearchInput")?.addEventListener("input", (e) => {
        clearTimeout(t1);
        t1 = setTimeout(() => { state.searchQuery = e.target.value; loadRequests(); }, 250);
    });
    let t2;
    document.getElementById("partsSearchInput")?.addEventListener("input", (e) => {
        clearTimeout(t2);
        t2 = setTimeout(() => { state.partsSearch = e.target.value; loadInventory(); }, 250);
    });
    document.getElementById("partsStockFilter")?.addEventListener("change", (e) => {
        state.lowStockOnly = e.target.value === "low";
        loadInventory();
    });
    document.getElementById("partsCategoryFilter")?.addEventListener("change", (e) => {
        state.partsCategory = e.target.value;
        loadInventory();
    });
    document.getElementById("assetWarrantyFilter")?.addEventListener("change", (e) => {
        state.assetWarranty = e.target.value;
        loadAssets();
    });
    let t3;
    document.getElementById("assetSearchInput")?.addEventListener("input", (e) => {
        clearTimeout(t3);
        t3 = setTimeout(() => { state.assetSearch = e.target.value; loadAssets(); }, 250);
    });

    document.getElementById("btnAddPart")?.addEventListener("click", () => openPartModal(null));
    document.getElementById("partCatSelect")?.addEventListener("change", updateAutoSkuPreview);
    document.getElementById("btnAddAsset")?.addEventListener("click", () => openAssetModal(null));

    const issuePartInput = document.getElementById("issuePartInput");
    const issueSuggestionsBox = document.getElementById("issuePartSuggestions");
    issuePartInput?.addEventListener("focus", () => {
        renderIssuePartSuggestions(issuePartInput.value);
    });
    issuePartInput?.addEventListener("input", () => {
        state.issueSelectedPartId = null;
        issuePartInput.classList.remove("is-invalid");
        hideFeedback("issueFormFeedback");
        renderIssuePartSuggestions(issuePartInput.value);
    });
    document.addEventListener("click", (e) => {
        const wrap = document.getElementById("issuePartPickerWrap");
        if (issueSuggestionsBox && wrap && !wrap.contains(e.target)) {
            issueSuggestionsBox.hidden = true;
        }
    });

    document.getElementById("issueForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.activeRequest) return;
        hideFeedback("issueFormFeedback");
        issuePartInput?.classList.remove("is-invalid");

        const typedPart = issuePartInput?.value.trim() || "";
        const matchedPart = resolveTypedIssuePart(typedPart);
        const requiresInventoryPart = state.activeRequest.status === "pending_supply" || Boolean(typedPart);
        if (requiresInventoryPart && !matchedPart) {
            issuePartInput?.classList.add("is-invalid");
            issuePartInput?.focus();
            showFeedback(
                "issueFormFeedback",
                typedPart
                    ? "Part does not exist in inventory. Please select an existing part from the suggestions."
                    : "Please type and select an existing spare part from inventory.",
                "error"
            );
            return;
        }
        if (
            matchedPart &&
            state.activeRequest.status === "pending_supply" &&
            Number(matchedPart.quantity_on_hand || 0) < Number(state.activeRequest.quantity || 1)
        ) {
            issuePartInput?.classList.add("is-invalid");
            issuePartInput?.focus();
            showFeedback(
                "issueFormFeedback",
                `Insufficient stock for ${matchedPart.sku} (${matchedPart.quantity_on_hand} available, ${state.activeRequest.quantity} requested).`,
                "error"
            );
            return;
        }

        const btn = document.getElementById("btnConfirmIssue");
        setButtonLoading(btn, true, "Issue to Maintenance");
        try {
            await supplyService.issueRequest(state.session.accessToken, state.activeRequest.id, {
                spare_part_id: matchedPart ? matchedPart.id : null,
                asset_id: document.getElementById("issueAssetSelect").value || null,
                supply_remarks: document.getElementById("issueRemarksInput").value.trim() || null,
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("issueModal")).hide();
            showToast("Parts approved and issued to Maintenance.", "success");
            emitLiveSync("tickets");
            await Promise.all([loadRequests(), loadCatalogs()]);
        } catch (err) {
            showFeedback("issueFormFeedback", err.message || "Unable to issue parts.", "error");
        } finally {
            setButtonLoading(btn, false, "Issue to Maintenance");
        }
    });

    document.getElementById("escalateBudgetForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.activeRequest) return;
        const btn = document.getElementById("btnConfirmEscalate");
        setButtonLoading(btn, true, "Submit to Budget Office");
        try {
            await supplyService.requestBudget(state.session.accessToken, state.activeRequest.id, {
                department_id: Number(document.getElementById("escDeptSelect").value),
                estimated_cost: Number(document.getElementById("escCostInput").value),
                quotation_notes: document.getElementById("escQuoteInput").value.trim(),
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("escalateBudgetModal")).hide();
            showToast("Budget request submitted to Budget Office.", "success");
            emitLiveSync("tickets");
            loadRequests();
        } catch (err) {
            showToast(err.message || "Unable to submit budget request.", "error");
        } finally {
            setButtonLoading(btn, false, "Submit to Budget Office");
        }
    });

    document.getElementById("arriveForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.activeRequest) return;
        const btn = document.getElementById("btnConfirmArrive");
        setButtonLoading(btn, true, "Confirm Arrival");
        try {
            await supplyService.markArrived(state.session.accessToken, state.activeRequest.id, {
                supply_remarks: document.getElementById("arriveRemarksInput").value.trim() || null,
                issue_immediately: document.getElementById("arriveIssueNow").checked,
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("arriveModal")).hide();
            showToast("Item arrival recorded.", "success");
            emitLiveSync("tickets");
            loadRequests();
        } catch (err) {
            showToast(err.message || "Unable to record arrival.", "error");
        } finally {
            setButtonLoading(btn, false, "Confirm Arrival");
        }
    });

    const partFormEl = document.getElementById("partForm");
    partFormEl?.addEventListener("input", clearPartFormErrors);
    partFormEl?.addEventListener("change", clearPartFormErrors);
    partFormEl?.addEventListener("submit", async (e) => {
        e.preventDefault();
        clearPartFormErrors();

        const showPartError = (inputId, message) => {
            const el = document.getElementById(inputId);
            el?.classList.add("is-invalid");
            el?.focus();
            showFeedback("partFormFeedback", message, "error");
        };

        const categoryId = Number(document.getElementById("partCatSelect").value);
        if (!categoryId) {
            showPartError("partCatSelect", "Please select a category.");
            return;
        }
        const partName = document.getElementById("partNameInput").value.trim();
        if (partName.length < 2) {
            showPartError("partNameInput", "Part name must be at least 2 characters.");
            return;
        }
        const isEdit = Boolean(state.editingPart);
        const qtyLabel = isEdit ? "Stock quantity" : "Initial quantity";
        const qtyRaw = document.getElementById("partQtyInput").value.trim();
        const qty = Number(qtyRaw);
        if (!qtyRaw) {
            showPartError("partQtyInput", isEdit ? "Stock quantity is required." : "Initial quantity is required and must be greater than 0.");
            return;
        }
        if (!Number.isInteger(qty) || (isEdit ? qty < 0 : qty <= 0)) {
            showPartError(
                "partQtyInput",
                isEdit
                    ? "Stock quantity must be a whole number (0 or greater)."
                    : "Initial quantity must be a whole number greater than 0."
            );
            return;
        }
        if (qty > 100000) {
            showPartError("partQtyInput", `${qtyLabel} cannot exceed 100,000.`);
            return;
        }
        const costRaw = document.getElementById("partCostInput").value.trim();
        const unitCost = Number(costRaw);
        if (!costRaw) {
            showPartError("partCostInput", "Unit cost is required and must be greater than 0.");
            return;
        }
        if (!Number.isFinite(unitCost) || unitCost <= 0) {
            showPartError("partCostInput", "Unit cost must be greater than 0.");
            return;
        }

        const btn = document.getElementById("btnSavePart");
        setButtonLoading(btn, true, "Save Spare Part");
        try {
            if (isEdit) {
                await supplyService.updatePart(state.session.accessToken, state.editingPart.id, {
                    name: partName,
                    category_id: categoryId,
                    unit: document.getElementById("partUnitInput").value.trim() || "pcs",
                    quantity_on_hand: qty,
                    unit_cost: unitCost,
                });
            } else {
                await supplyService.createPart(state.session.accessToken, {
                    name: partName,
                    category_id: categoryId,
                    unit: document.getElementById("partUnitInput").value.trim() || "pcs",
                    quantity_on_hand: qty,
                    unit_cost: unitCost,
                });
            }
            bootstrap.Modal.getOrCreateInstance(document.getElementById("partModal")).hide();
            showToast("Spare part saved.", "success");
            await Promise.all([loadInventory(), loadCatalogs(), loadRequests({ silent: true })]);
        } catch (err) {
            showFeedback("partFormFeedback", err.message || "Unable to save spare part.", "error");
        } finally {
            setButtonLoading(btn, false, "Save Spare Part");
        }
    });

    document.getElementById("btnConfirmDeletePart")?.addEventListener("click", async () => {
        if (!state.deletingPart) return;
        hideFeedback("deletePartFeedback");
        const btn = document.getElementById("btnConfirmDeletePart");
        setButtonLoading(btn, true, "Delete Spare Part");
        try {
            await supplyService.deletePart(state.session.accessToken, state.deletingPart.id);
            bootstrap.Modal.getOrCreateInstance(document.getElementById("deletePartConfirmModal")).hide();
            state.deletingPart = null;
            showToast("Spare part deleted.", "success");
            await Promise.all([loadInventory(), loadCatalogs(), loadRequests({ silent: true })]);
        } catch (err) {
            showFeedback("deletePartFeedback", err.message || "Unable to delete spare part.", "error");
        } finally {
            setButtonLoading(btn, false, "Delete Spare Part");
        }
    });

    document.getElementById("assetForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const btn = document.getElementById("btnSaveAsset");
        setButtonLoading(btn, true, "Save Asset");
        try {
            const payload = {
                name: document.getElementById("assetNameInput").value.trim(),
                category_id: Number(document.getElementById("assetCatSelect").value),
                department_id: Number(document.getElementById("assetDeptSelect").value),
                building: document.getElementById("assetBuildingInput").value.trim(),
                room: document.getElementById("assetRoomInput").value.trim(),
                serial_number: document.getElementById("assetSerialInput").value.trim() || null,
                supplier: document.getElementById("assetSupplierInput").value.trim() || null,
                purchase_date: document.getElementById("assetPurchaseDate").value || null,
                warranty_expires_at: document.getElementById("assetWarrantyDate").value || null,
            };
            if (state.editingAsset) {
                await supplyService.updateAsset(state.session.accessToken, state.editingAsset.id, payload);
            } else {
                await supplyService.createAsset(state.session.accessToken, {
                    ...payload,
                    asset_tag: document.getElementById("assetTagInput").value.trim(),
                });
            }
            bootstrap.Modal.getOrCreateInstance(document.getElementById("assetModal")).hide();
            showToast("Asset record saved.", "success");
            await Promise.all([loadAssets(), loadCatalogs()]);
        } catch (err) {
            showToast(err.message || "Unable to save asset.", "error");
        } finally {
            setButtonLoading(btn, false, "Save Asset");
        }
    });

    document.getElementById("supplyProfileForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("profileFeedback");
        const firstEl = document.getElementById("profileFirstNameInput");
        const middleEl = document.getElementById("profileMiddleNameInput");
        const lastEl = document.getElementById("profileLastNameInput");
        [firstEl, lastEl].forEach((el) => el?.classList.remove("is-invalid"));

        const firstName = firstEl.value.trim();
        const middleName = middleEl.value.trim() || null;
        const lastName = lastEl.value.trim();
        if (!firstName) {
            firstEl.classList.add("is-invalid");
            firstEl.focus();
            showFeedback("profileFeedback", "First name is required.", "error");
            return;
        }
        if (!lastName) {
            lastEl.classList.add("is-invalid");
            lastEl.focus();
            showFeedback("profileFeedback", "Last name is required.", "error");
            return;
        }

        const btn = document.getElementById("btnSaveSupplyProfile");
        setButtonLoading(btn, true, "Save Name");
        try {
            const updated = await supplyService.updateProfile(state.session.accessToken, {
                firstName,
                middleName,
                lastName,
            });
            updatePortalProfile("supply_office", updated);
            state.session.profile = updated;
            renderProfileUi(updated);
            showFeedback("profileFeedback", "Name updated successfully.", "success");
        } catch (err) {
            showFeedback("profileFeedback", err.message || "Unable to update profile.", "error");
        } finally {
            setButtonLoading(btn, false, "Save Name");
        }
    });

    document.getElementById("supplyPasswordForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("profileResetFeedback");
        const curEl = document.getElementById("supplyCurrentPwdInput");
        const newEl = document.getElementById("supplyNewPwdInput");
        const confirmEl = document.getElementById("supplyConfirmPwdInput");
        [curEl, newEl, confirmEl].forEach((el) => el?.classList.remove("is-invalid"));

        const currentPassword = curEl.value;
        const newPassword = newEl.value;
        const confirmPassword = confirmEl.value;

        if (!currentPassword) {
            curEl.classList.add("is-invalid");
            curEl.focus();
            showFeedback("profileResetFeedback", "Current password is required.", "error");
            return;
        }
        if (newPassword.length < 8) {
            newEl.classList.add("is-invalid");
            newEl.focus();
            showFeedback("profileResetFeedback", "New password must be at least 8 characters.", "error");
            return;
        }
        if (newPassword !== confirmPassword) {
            confirmEl.classList.add("is-invalid");
            confirmEl.focus();
            showFeedback("profileResetFeedback", "New passwords do not match.", "error");
            return;
        }

        const btn = document.getElementById("btnSupplyChangePwd");
        setButtonLoading(btn, true, "Update Password");
        try {
            const res = await authService.changePassword(
                state.session.accessToken,
                currentPassword,
                newPassword
            );
            e.target.reset();
            const barEl = document.getElementById("supplyPwdStrengthBar");
            const textEl = document.getElementById("supplyPwdStrengthText");
            if (barEl) {
                barEl.className = "strength-bar";
                barEl.style.width = "0%";
            }
            if (textEl) textEl.textContent = "Enter at least 8 characters";
            showFeedback("profileResetFeedback", res.message, "success");
        } catch (err) {
            showFeedback("profileResetFeedback", err.message || "Unable to update password.", "error");
        } finally {
            setButtonLoading(btn, false, "Update Password");
        }
    });

    const handleLogout = async (e) => {
        e.preventDefault();
        await authService.logout(state.session.accessToken, "supply_office");
        clearPortalSession("supply_office");
        broadcastPortalLogout("supply_office", "logout");
        window.location.href = "login.html";
    };
    document.getElementById("navLogout")?.addEventListener("click", handleLogout);
    document.getElementById("mobileLogoutBtn")?.addEventListener("click", handleLogout);
}

document.addEventListener("DOMContentLoaded", async () => {
    const session = requirePortalSession("supply_office", "login.html");
    if (!session) return;
    state.session = session;

    renderProfileUi(session.profile);
    initHandlers();

    const verifyPromise = authService.getMe(session.accessToken).then((fresh) => {
        updatePortalProfile("supply_office", fresh);
        state.session.profile = fresh;
        renderProfileUi(fresh);
        return true;
    }).catch((err) => {
        if (err?.code === "SESSION_EXPIRED") return false;
        expirePortalSession("supply_office", { broadcast: true, loginPath: "login.html" });
        return false;
    });

    await Promise.all([verifyPromise, loadCatalogs(), loadRequests()]);

    const refresh = () => {
        if (document.visibilityState !== "visible") return;
        if (state.activeView === "viewRequests") loadRequests({ silent: true });
        else if (state.activeView === "viewInventory") loadInventory();
        else if (state.activeView === "viewAssets") loadAssets();
    };
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("focus", refresh);
    onLiveSync(refresh);
    setInterval(refresh, 8000);
});
