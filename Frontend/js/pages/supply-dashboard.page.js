/**
 * CampusCare V1 — Supply Office Dashboard Controller
 */

import {
    broadcastPortalLogout,
    clearPortalSession,
    expirePortalSession,
    isAccessTokenExpiringSoon,
    requirePortalSession,
    updatePortalProfile,
} from "../core/session.js?v=20261202c";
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
} from "../core/ui.js?v=20261203a";
import { authService } from "../services/auth.service.js?v=20261202c";
import { supplyService } from "../services/supply.service.js?v=20261202e";

const REQ_STATUS_META = {
    pending_supply: { label: "Pending Supply", cls: "text-bg-warning" },
    awaiting_budget: { label: "Awaiting Budget", cls: "text-bg-secondary" },
    budget_approved: { label: "Budget Approved", cls: "text-bg-primary" },
    ordered: { label: "Ordered — Awaiting Arrival", cls: "text-bg-info" },
    arrived: { label: "Arrived at Supply", cls: "text-bg-success" },
    issued: { label: "Issued — Awaiting Claim", cls: "text-bg-info" },
    claimed: { label: "Claimed by Maintenance", cls: "text-bg-success" },
    stocked: { label: "Stocked / Received", cls: "text-bg-success" },
    supply_rejected: { label: "Declined by Supply", cls: "text-bg-danger" },
    budget_rejected: { label: "Budget Declined", cls: "text-bg-danger" },
    cancelled: { label: "Cancelled", cls: "text-bg-secondary" },
};

const WARRANTY_META = {
    active: { label: "Warranty Active", cls: "text-bg-success" },
    expired: { label: "Warranty Expired", cls: "text-bg-danger" },
    none: { label: "No Warranty", cls: "text-bg-secondary" },
};

const SUPPLY_CACHE_PREFIX = "cc_cache_supply_";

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
    ordersTab: "ready",
    ordersSearch: "",
    readyOrders: [],
    incomingOrders: [],
    ordersInFlight: false,
    notifiedDueOrderIds: new Set(),
    stats: {
        pending_supply: 0,
        awaiting_budget: 0,
        budget_approved: 0,
        ordered: 0,
        arrived: 0,
        low_stock_parts: 0,
    },
    requests: [],
    parts: [],
    transactions: [],
    assets: [],
    categories: [],
    departments: [],
    locations: { buildings: [], assets: [] },
    activeRequest: null,
    issueSelectedPartId: null,
    issueSelectedAssetId: null,
    editingPart: null,
    deletingPart: null,
    editingAsset: null,
    requestsInFlight: false,
    inventoryInFlight: false,
    assetsInFlight: false,
};

function supplyCacheKey() {
    const uid = state.session?.profile?.id || "staff";
    return `${SUPPLY_CACHE_PREFIX}${uid}`;
}

function readSupplyCache() {
    try {
        const raw = sessionStorage.getItem(supplyCacheKey());
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        return parsed && typeof parsed === "object" ? parsed : null;
    } catch (_) {
        return null;
    }
}

function writeSupplyCache(partial = {}) {
    try {
        const existing = readSupplyCache() || {};
        sessionStorage.setItem(supplyCacheKey(), JSON.stringify({ ...existing, ...partial, ts: Date.now() }));
    } catch (_) {
        /* ignore quota errors */
    }
}

function clearSupplyCaches() {
    try {
        Object.keys(sessionStorage).forEach((k) => {
            if (k.startsWith(SUPPLY_CACHE_PREFIX)) sessionStorage.removeItem(k);
        });
    } catch (_) {
        /* ignore */
    }
}

function renderSupplySkeletons() {
    ["kpiPendingSupply", "kpiAwaitingBudget", "kpiOrderedArrived", "kpiLowStock"].forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.innerHTML = `<span class="placeholder-glow"><span class="placeholder col-5 rounded"></span></span>`;
    });
    const listEl = document.getElementById("requestsList");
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
}

function renderTableSkeleton(tbodyId, cols, rows = 4) {
    const tbody = document.getElementById(tbodyId);
    if (!tbody) return;
    tbody.innerHTML = Array.from({ length: rows }, () => `
        <tr class="placeholder-glow">
            ${Array.from({ length: cols }, () => `<td><span class="placeholder col-8 rounded"></span></td>`).join("")}
        </tr>
    `).join("");
}

function updateOrdersNavBadge() {
    const readyCount = state.readyOrders.length;
    const dueTodayCount = state.incomingOrders.filter(
        (r) => getDeliveryEtaInfo(r.budget_request?.expected_delivery_date).status === "due_today"
    ).length;
    const badgeCount = readyCount + dueTodayCount;
    const badgeText = badgeCount > 99 ? "99+" : String(badgeCount);
    ["sidebarOrdersBadge", "mobileOrdersBadge"].forEach((id) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.textContent = badgeText;
        el.hidden = badgeCount <= 0;
    });
}

function renderSupplyStats() {
    const s = state.stats || {};
    document.getElementById("kpiPendingSupply").textContent = String(s.pending_supply || 0);
    document.getElementById("kpiAwaitingBudget").textContent = String(s.awaiting_budget || 0);
    document.getElementById("kpiOrderedArrived").textContent = String(
        (s.budget_approved || 0) + (s.ordered || 0) + (s.arrived || 0)
    );
    document.getElementById("kpiLowStock").textContent = String(s.low_stock_parts || 0);

    updateOrdersNavBadge();

    const kpiReady = document.getElementById("kpiOrdersReady");
    const kpiIncoming = document.getElementById("kpiOrdersIncoming");
    if (kpiReady) kpiReady.textContent = String(s.budget_approved || 0);
    if (kpiIncoming) kpiIncoming.textContent = String(Number(s.ordered || 0));
}

function getLocalTodayIso() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
}

function getDeliveryEtaInfo(expectedDateStr) {
    if (!expectedDateStr) {
        return { status: "none", label: "No ETA set", badgeCls: "text-bg-light border text-muted", isDue: false };
    }
    const clean = String(expectedDateStr).slice(0, 10);
    const today = getLocalTodayIso();
    if (clean < today) {
        return {
            status: "overdue",
            label: `Delivery Overdue (ETA ${clean})`,
            badgeCls: "text-bg-danger",
            isDue: true,
        };
    }
    if (clean === today) {
        return {
            status: "due_today",
            label: `Arriving Today (${clean})`,
            badgeCls: "text-bg-warning",
            isDue: true,
        };
    }
    return {
        status: "upcoming",
        label: `Expected ${clean}`,
        badgeCls: "text-bg-light border text-secondary",
        isDue: false,
    };
}

function notifyDueDeliveries(incomingOrders) {
    (incomingOrders || []).forEach((req) => {
        const eta = getDeliveryEtaInfo(req.budget_request?.expected_delivery_date);
        if (!eta.isDue) return;
        if (state.notifiedDueOrderIds.has(req.id)) return;
        state.notifiedDueOrderIds.add(req.id);
        const rawRef = (req.budget_request?.order_reference || "").trim();
        const poRef = rawRef ? (/^po[\s#-]/i.test(rawRef) ? ` · ${rawRef}` : ` · PO ${rawRef}`) : "";
        const msg = eta.status === "overdue"
            ? `Order ${req.request_code} (${req.item_name}${poRef}) is past its estimated delivery date (${req.budget_request.expected_delivery_date}).`
            : `Order ${req.request_code} (${req.item_name}${poRef}) is estimated to arrive today!`;
        showToast(
            msg,
            eta.status === "overdue" ? "warning" : "info",
            5500,
            eta.status === "overdue" ? "Delivery Overdue" : "Arriving Today"
        );
    });
}

function syncOrderBucketsFromRequests(requests) {
    if (state.statusFilter !== "all" || (state.searchQuery || "").trim() !== "") return;
    state.readyOrders = (requests || []).filter((r) => r.status === "budget_approved");
    state.incomingOrders = (requests || []).filter((r) => r.status === "ordered");
    updateOrdersNavBadge();
    notifyDueDeliveries(state.incomingOrders);
    if (state.activeView === "viewOrders") {
        renderOrders();
    } else {
        updateOrdersTabCountsAndBanner();
    }
}

function updateOrdersTabCountsAndBanner() {
    updateOrdersNavBadge();
    const readyCountEl = document.getElementById("ordersReadyTabCount");
    const incCountEl = document.getElementById("ordersIncomingTabCount");
    if (readyCountEl) readyCountEl.textContent = String(state.readyOrders.length);
    if (incCountEl) incCountEl.textContent = String(state.incomingOrders.length);

    const dueOrders = state.incomingOrders.filter((r) =>
        getDeliveryEtaInfo(r.budget_request?.expected_delivery_date).isDue
    );
    const dueSub = document.getElementById("kpiOrdersDueSub");
    if (dueSub) {
        dueSub.textContent = dueOrders.length
            ? `${dueOrders.length} delivery date${dueOrders.length === 1 ? "" : "s"} arrived / overdue`
            : "Actively placed — awaiting delivery";
        dueSub.classList.toggle("text-warning-emphasis", dueOrders.length > 0);
        dueSub.classList.toggle("fw-semibold", dueOrders.length > 0);
    }

    const banner = document.getElementById("ordersDueBanner");
    const bannerText = document.getElementById("ordersDueBannerText");
    if (banner && bannerText) {
        if (dueOrders.length > 0) {
            const codes = dueOrders.slice(0, 3).map((r) => `${r.request_code} (${r.item_name})`).join(", ");
            const extra = dueOrders.length > 3 ? ` +${dueOrders.length - 3} more` : "";
            bannerText.textContent = `${dueOrders.length} incoming order${dueOrders.length === 1 ? " has" : "s have"} reached the estimated delivery date: ${codes}${extra}.`;
            banner.hidden = false;
        } else {
            banner.hidden = true;
        }
    }
}

function persistSupplyRequestsIfUnfiltered() {
    if (state.statusFilter !== "all" || state.searchQuery.trim() !== "") return;
    writeSupplyCache({ stats: state.stats, requests: state.requests });
}

function applyUpdatedPartsRequest(updatedReq, { prevStatus = null, isNew = false } = {}) {
    if (!updatedReq) return;
    const decStat = (st) => {
        if (!st || !state.stats) return;
        if (st in state.stats) state.stats[st] = Math.max(0, Number(state.stats[st] || 0) - 1);
    };
    const incStat = (st) => {
        if (!st || !state.stats) return;
        if (st in state.stats) state.stats[st] = Number(state.stats[st] || 0) + 1;
    };
    if (isNew) {
        incStat(updatedReq.status);
    } else if (prevStatus && prevStatus !== updatedReq.status) {
        decStat(prevStatus);
        incStat(updatedReq.status);
    }

    // Sync local spare part stock if present on response
    if (updatedReq.spare_part_id && updatedReq.spare_part_stock !== null && updatedReq.spare_part_stock !== undefined) {
        const pIdx = state.parts.findIndex((p) => String(p.id) === String(updatedReq.spare_part_id));
        if (pIdx >= 0) {
            const newQty = Number(updatedReq.spare_part_stock);
            state.parts[pIdx] = {
                ...state.parts[pIdx],
                quantity_on_hand: newQty,
                is_low_stock: newQty <= Number(state.parts[pIdx].reorder_level || 2),
            };
            state.stats.low_stock_parts = state.parts.filter((p) => p.is_low_stock).length;
            writeSupplyCache({ parts: state.parts });
            if (state.activeView === "viewInventory") renderPartsTable(getFilteredParts());
        }
    }

    const idx = state.requests.findIndex((r) => String(r.id) === String(updatedReq.id));
    const matchesStatus = state.statusFilter === "all" || state.statusFilter === updatedReq.status;
    if (idx >= 0) {
        if (matchesStatus) state.requests[idx] = updatedReq;
        else state.requests.splice(idx, 1);
    } else if (matchesStatus) {
        state.requests.unshift(updatedReq);
    }

    // Keep Orders view buckets in sync immediately
    state.readyOrders = state.readyOrders.filter((r) => String(r.id) !== String(updatedReq.id));
    state.incomingOrders = state.incomingOrders.filter((r) => String(r.id) !== String(updatedReq.id));
    if (updatedReq.status === "budget_approved") {
        state.readyOrders.unshift(updatedReq);
    } else if (updatedReq.status === "ordered") {
        state.incomingOrders.unshift(updatedReq);
        notifyDueDeliveries([updatedReq]);
    }

    renderSupplyStats();
    renderRequests();
    if (state.activeView === "viewOrders") {
        renderOrders();
    } else {
        updateOrdersTabCountsAndBanner();
    }
    persistSupplyRequestsIfUnfiltered();
}

function getFilteredParts() {
    const term = (state.partsSearch || "").trim().toLowerCase();
    return state.parts.filter((p) => {
        if (state.partsCategory && String(p.category_id) !== String(state.partsCategory)) return false;
        if (state.lowStockOnly && !p.is_low_stock) return false;
        if (term && !String(p.name || "").toLowerCase().includes(term) && !String(p.sku || "").toLowerCase().includes(term)) {
            return false;
        }
        return true;
    });
}

function getFilteredAssets() {
    const term = (state.assetSearch || "").trim().toLowerCase();
    return state.assets.filter((a) => {
        if (state.assetWarranty && a.warranty_status !== state.assetWarranty) return false;
        if (term) {
            const hay = [a.asset_tag, a.name, a.brand, a.supplier, a.building, a.room, a.serial_number]
                .filter(Boolean).join(" ").toLowerCase();
            if (!hay.includes(term)) return false;
        }
        return true;
    });
}

function applyUpdatedPart(savedPart) {
    if (!savedPart) return;
    const idx = state.parts.findIndex((p) => String(p.id) === String(savedPart.id));
    if (idx >= 0) state.parts[idx] = savedPart;
    else {
        state.parts.push(savedPart);
        state.parts.sort((a, b) => String(a.name || "").localeCompare(String(b.name || "")));
    }
    state.stats.low_stock_parts = state.parts.filter((p) => p.is_low_stock).length;
    renderSupplyStats();
    renderPartsTable(getFilteredParts());
    writeSupplyCache({ parts: state.parts, stats: state.stats });
}

function removeDeletedPart(partId) {
    state.parts = state.parts.filter((p) => String(p.id) !== String(partId));
    state.stats.low_stock_parts = state.parts.filter((p) => p.is_low_stock).length;
    renderSupplyStats();
    renderPartsTable(getFilteredParts());
    writeSupplyCache({ parts: state.parts, stats: state.stats });
}

function applyUpdatedAsset(savedAsset) {
    if (!savedAsset) return;
    const idx = state.assets.findIndex((a) => String(a.id) === String(savedAsset.id));
    if (idx >= 0) state.assets[idx] = savedAsset;
    else {
        state.assets.push(savedAsset);
        state.assets.sort((a, b) => String(a.asset_tag || "").localeCompare(String(b.asset_tag || "")));
    }
    renderAssetsTable(getFilteredAssets());
    writeSupplyCache({ assets: state.assets });
}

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
    if (viewId === "viewRequests") {
        loadRequests({ silent: state.requests.length > 0 });
    } else if (viewId === "viewOrders") {
        renderOrders();
        loadOrders({ silent: state.readyOrders.length > 0 || state.incomingOrders.length > 0 });
    } else if (viewId === "viewInventory") {
        if (state.parts.length) renderPartsTable(getFilteredParts());
        else renderTableSkeleton("partsTableBody", 6, 4);
        if (state.transactions.length) renderTransactionsTable(state.transactions);
        else renderTableSkeleton("transactionsTableBody", 6, 3);
        loadInventory({ silent: state.parts.length > 0 });
    } else if (viewId === "viewAssets") {
        if (state.assets.length) renderAssetsTable(getFilteredAssets());
        else renderTableSkeleton("assetsTableBody", 7, 4);
        loadAssets({ silent: state.assets.length > 0 });
    }
}

function syncAssetRoomSuggestions() {
    const bldgSelect = document.getElementById("assetBuildingSelect");
    const datalist = document.getElementById("assetRoomSuggestions");
    if (!bldgSelect || !datalist) return;
    const chosen = bldgSelect.value.trim().toLowerCase();
    datalist.innerHTML = "";
    if (!chosen) return;
    const bldg = (state.locations?.buildings || []).find(
        (b) => String(b.name || "").trim().toLowerCase() === chosen
    );
    (bldg?.rooms || []).forEach((room) => {
        const opt = document.createElement("option");
        opt.value = room.name;
        datalist.appendChild(opt);
    });
}

function populateAssetBuildingSelect(selectedBuilding = "") {
    const el = document.getElementById("assetBuildingSelect");
    if (!el) return;
    const targetVal = selectedBuilding !== undefined ? selectedBuilding : (el.value || "");
    el.innerHTML = '<option value="">— Unassigned (Supply Storeroom) —</option>';
    const buildings = state.locations?.buildings || [];
    buildings.forEach((b) => {
        const opt = document.createElement("option");
        opt.value = b.name;
        opt.textContent = b.code ? `${b.name} (${b.code})` : b.name;
        el.appendChild(opt);
    });
    if (targetVal && !buildings.some((b) => b.name === targetVal)) {
        const legacyOpt = document.createElement("option");
        legacyOpt.value = targetVal;
        legacyOpt.textContent = targetVal;
        el.appendChild(legacyOpt);
    }
    el.value = targetVal || "";
    syncAssetRoomSuggestions();
}

function populateCatalogSelects() {
    const catOpts = state.categories
        .map((c) => `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)}</option>`)
        .join("");
    const deptOpts = state.departments
        .map((d) => `<option value="${escapeHtml(d.id)}">${escapeHtml(d.code)} — ${escapeHtml(d.name)}</option>`)
        .join("");
    ["partCatSelect", "assetCatSelect", "drCatSelect"].forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.innerHTML = catOpts;
    });
    const partsCatFilter = document.getElementById("partsCategoryFilter");
    if (partsCatFilter) {
        const currentVal = state.partsCategory || partsCatFilter.value || "";
        partsCatFilter.innerHTML = `<option value="">All Categories</option>${catOpts}`;
        partsCatFilter.value = currentVal;
    }
    ["escDeptSelect", "drDeptSelect"].forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.innerHTML = deptOpts;
    });
    populateAssetBuildingSelect();
}

async function loadCatalogs() {
    const [cats, depts, parts, assets, locations] = await Promise.all([
        supplyService.listCategories(state.session.accessToken),
        supplyService.listDepartments(state.session.accessToken),
        supplyService.listParts(state.session.accessToken),
        supplyService.listAssets(state.session.accessToken),
        supplyService.listLocations(state.session.accessToken).catch(() => ({ buildings: [], assets: [] })),
    ]);
    state.categories = cats || [];
    state.departments = depts || [];
    state.parts = parts || [];
    state.assets = assets || [];
    state.locations = {
        buildings: Array.isArray(locations?.buildings) ? locations.buildings : [],
        assets: Array.isArray(locations?.assets) ? locations.assets : [],
    };
    populateCatalogSelects();
    writeSupplyCache({
        categories: state.categories,
        departments: state.departments,
        parts: state.parts,
        assets: state.assets,
    });
}

function buildSupplyActionButtons(req) {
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
        if (!req.is_direct_request) {
            const btnDecline = document.createElement("button");
            btnDecline.className = "btn btn-sm btn-outline-danger fw-semibold";
            btnDecline.innerHTML = `<i class="bi bi-x-circle me-1"></i> Decline`;
            btnDecline.onclick = (e) => { e.stopPropagation(); openDeclineModal(req); };
            actions.appendChild(btnDecline);
        }
    } else if (req.status === "budget_approved") {
        const btnOrder = document.createElement("button");
        btnOrder.className = "btn btn-sm btn-primary fw-semibold";
        btnOrder.innerHTML = `<i class="bi bi-bag-check me-1"></i> Place Order`;
        btnOrder.onclick = (e) => { e.stopPropagation(); openPlaceOrderModal(req); };
        actions.appendChild(btnOrder);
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
    return actions;
}

function appendRequestMetaExtras(container, req) {
    if (req.spare_part_name) {
        const stockLine = document.createElement("div");
        stockLine.className = "text-muted mt-1 small";
        stockLine.textContent = `Catalog Part: ${req.spare_part_name} (In Stock: ${req.spare_part_stock ?? 0})`;
        container.appendChild(stockLine);
    }
    if (req.budget_request) {
        const br = req.budget_request;
        const brLine = document.createElement("div");
        brLine.className = "mt-2 p-2 bg-white rounded border small";
        brLine.textContent = `${br.budget_code} · ${br.department_name} · Est: ${fmtCurrency(br.estimated_cost)}${br.approved_amount !== null && br.approved_amount !== undefined ? ` · Approved: ${fmtCurrency(br.approved_amount)}` : ""}${br.order_reference ? ` · Order Ref: ${br.order_reference}` : ""}${br.budget_remarks ? ` · Note: ${br.budget_remarks}` : ""}`;
        container.appendChild(brLine);
    } else if (req.status === "supply_rejected" && req.supply_remarks) {
        const declLine = document.createElement("div");
        declLine.className = "mt-2 p-2 bg-danger-subtle text-danger-emphasis rounded border border-danger-subtle small";
        declLine.textContent = `Supply Note: ${req.supply_remarks}`;
        container.appendChild(declLine);
    }
}

function renderSingleRequestCard(req) {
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
    codeSpan.textContent = req.is_direct_request
        ? `${req.request_code} · Direct Stock`
        : `${req.request_code} · ${req.ticket_code}`;
    const badge = document.createElement("span");
    badge.className = `badge rounded-pill ${st.cls}`;
    badge.textContent = st.label;
    const typeBadge = document.createElement("span");
    typeBadge.className = "badge rounded-pill text-bg-light border";
    typeBadge.textContent = req.request_type === "asset_replacement"
        ? (req.is_direct_request ? "Campus Asset" : "Asset Replacement")
        : "Spare Part";
    leftTop.append(codeSpan, badge, typeBadge);
    if (req.is_direct_request) {
        const dirBadge = document.createElement("span");
        dirBadge.className = "badge rounded-pill text-bg-light border text-primary";
        dirBadge.textContent = "Supply Stock Request";
        leftTop.appendChild(dirBadge);
    }
    if (req.asset_tag) {
        const wBadge = document.createElement("span");
        wBadge.className = `badge rounded-pill ${wr.cls}`;
        wBadge.textContent = `${req.asset_tag}: ${wr.label}`;
        leftTop.appendChild(wBadge);
    }

    top.append(leftTop, buildSupplyActionButtons(req));

    const body = document.createElement("div");
    body.className = "small text-dark";
    const itemLine = document.createElement("div");
    itemLine.className = "fw-semibold";
    itemLine.textContent = req.is_direct_request
        ? `${req.quantity}x ${req.item_name} — ${req.department_name || "Supply Office Stockroom"}`
        : `${req.quantity}x ${req.item_name} — ${req.ticket_asset} (${req.ticket_building} · ${req.ticket_room})`;
    const justLine = document.createElement("div");
    justLine.className = "text-muted mt-1";
    const reporterText = req.reporter_name ? ` · Reporter: ${req.reporter_name}` : "";
    justLine.textContent = req.is_direct_request
        ? `Direct Supply Request by ${req.requester_name} — ${req.justification}`
        : `Requested by ${req.requester_name}${reporterText} — ${req.justification}`;
    body.append(itemLine, justLine);
    appendRequestMetaExtras(body, req);

    card.append(top, body);
    return card;
}

function renderGroupedTicketCard(items) {
    const first = items[0];
    const card = document.createElement("div");
    card.className = "border rounded-3 p-3 bg-white";

    const header = document.createElement("div");
    header.className = "mb-2";
    const titleRow = document.createElement("div");
    titleRow.className = "d-flex flex-wrap align-items-center gap-2";

    const ticketStrong = document.createElement("strong");
    ticketStrong.className = "text-primary";
    ticketStrong.textContent = first.ticket_code;

    const countBadge = document.createElement("span");
    countBadge.className = "badge rounded-pill text-bg-light border text-dark";
    countBadge.textContent = `${items.length} Items Requested`;

    const locSpan = document.createElement("span");
    locSpan.className = "small fw-semibold text-dark";
    locSpan.textContent = `${first.ticket_asset} (${first.ticket_building} · ${first.ticket_room})`;

    titleRow.append(ticketStrong, countBadge, locSpan);

    const uniqueJustifications = [...new Set(items.map((r) => (r.justification || "").trim()).filter(Boolean))];
    const sharedJustification = uniqueJustifications.length === 1 ? uniqueJustifications[0] : null;
    const subRow = document.createElement("div");
    subRow.className = "small text-muted mt-1";
    const reporterText = first.reporter_name ? ` · Reporter: ${first.reporter_name}` : "";
    subRow.textContent = sharedJustification
        ? `Requested by ${first.requester_name}${reporterText} — ${sharedJustification}`
        : `Requested by ${first.requester_name}${reporterText}`;

    header.append(titleRow, subRow);

    const rowsWrap = document.createElement("div");
    rowsWrap.className = "vstack gap-2";

    items.forEach((req) => {
        const st = REQ_STATUS_META[req.status] || { label: req.status, cls: "text-bg-secondary" };
        const wr = WARRANTY_META[req.warranty_status] || WARRANTY_META.none;
        const row = document.createElement("div");
        row.className = "p-2 px-3 bg-light rounded-3 border";
        row.style.cursor = "pointer";
        row.title = "Click to inspect full item and ticket details";
        row.addEventListener("click", () => openRequestDetailModal(req));

        const rowTop = document.createElement("div");
        rowTop.className = "d-flex flex-wrap align-items-center justify-content-between gap-2";

        const left = document.createElement("div");
        left.className = "d-flex flex-wrap align-items-center gap-2 small";

        const itemStrong = document.createElement("strong");
        itemStrong.className = "text-dark";
        itemStrong.textContent = `${req.quantity}x ${req.item_name}`;

        const prCode = document.createElement("span");
        prCode.className = "text-muted fw-semibold";
        prCode.textContent = req.request_code;

        const badge = document.createElement("span");
        badge.className = `badge rounded-pill ${st.cls}`;
        badge.textContent = st.label;

        const typeBadge = document.createElement("span");
        typeBadge.className = "badge rounded-pill text-bg-white border text-secondary";
        typeBadge.textContent = req.request_type === "asset_replacement" ? "Asset Replacement" : "Spare Part";

        left.append(itemStrong, prCode, badge, typeBadge);
        if (req.asset_tag) {
            const wBadge = document.createElement("span");
            wBadge.className = `badge rounded-pill ${wr.cls}`;
            wBadge.textContent = `${req.asset_tag}: ${wr.label}`;
            left.appendChild(wBadge);
        }

        rowTop.append(left, buildSupplyActionButtons(req));
        row.appendChild(rowTop);

        if (!sharedJustification && req.justification) {
            const note = document.createElement("div");
            note.className = "small text-muted mt-1";
            note.textContent = req.justification;
            row.appendChild(note);
        }
        appendRequestMetaExtras(row, req);
        rowsWrap.appendChild(row);
    });

    card.append(header, rowsWrap);
    return card;
}

function renderRequests() {
    const listEl = document.getElementById("requestsList");
    if (!listEl) return;
    listEl.innerHTML = "";
    const visibleRequests = state.requests.filter(
        (req) => req.status !== "budget_approved" && req.status !== "ordered"
    );
    if (!visibleRequests.length) {
        listEl.innerHTML = `
            <div class="text-center text-muted py-5">
                <i class="bi bi-inbox fs-2 d-block mb-2 opacity-50"></i>
                <div class="small fw-semibold">No supply requests match this filter.</div>
            </div>
        `;
        return;
    }

    const groups = [];
    const ticketGroupMap = new Map();
    visibleRequests.forEach((req) => {
        if (!req.is_direct_request && req.ticket_id) {
            let grp = ticketGroupMap.get(req.ticket_id);
            if (!grp) {
                grp = [];
                ticketGroupMap.set(req.ticket_id, grp);
                groups.push(grp);
            }
            grp.push(req);
        } else {
            groups.push([req]);
        }
    });

    groups.forEach((grp) => {
        listEl.appendChild(grp.length > 1 ? renderGroupedTicketCard(grp) : renderSingleRequestCard(grp[0]));
    });
}

async function loadRequests({ silent = false } = {}) {
    if (state.requestsInFlight && silent) return;
    state.requestsInFlight = true;
    try {
        const res = await supplyService.getDashboard(state.session.accessToken, {
            status: state.statusFilter,
            search: state.searchQuery,
        });
        state.stats = { ...state.stats, ...(res.stats || {}) };
        state.requests = res.requests || [];
        syncOrderBucketsFromRequests(state.requests);
        renderSupplyStats();
        renderRequests();
        persistSupplyRequestsIfUnfiltered();
    } catch (err) {
        if (!silent) showToast(err.message || "Unable to load requests.", "error");
    } finally {
        state.requestsInFlight = false;
    }
}

function renderOrders() {
    updateOrdersTabCountsAndBanner();
    const listEl = document.getElementById("ordersList");
    if (!listEl) return;

    const isIncoming = state.ordersTab === "incoming";
    const source = isIncoming ? state.incomingOrders : state.readyOrders;
    const term = (state.ordersSearch || "").trim().toLowerCase();

    let items = source.filter((req) => {
        if (!term) return true;
        const hay = [
            req.request_code,
            req.ticket_code,
            req.item_name,
            req.department_name,
            req.requester_name,
            req.budget_request?.budget_code,
            req.budget_request?.order_reference,
            req.budget_request?.expected_delivery_date,
        ].filter(Boolean).join(" ").toLowerCase();
        return hay.includes(term);
    });

    if (isIncoming) {
        items = [...items].sort((a, b) => {
            const etaA = getDeliveryEtaInfo(a.budget_request?.expected_delivery_date);
            const etaB = getDeliveryEtaInfo(b.budget_request?.expected_delivery_date);
            if (etaA.isDue !== etaB.isDue) return etaA.isDue ? -1 : 1;
            const dA = a.budget_request?.expected_delivery_date || "9999-12-31";
            const dB = b.budget_request?.expected_delivery_date || "9999-12-31";
            return dA.localeCompare(dB);
        });
    }

    listEl.innerHTML = "";
    if (!items.length) {
        listEl.innerHTML = `
            <div class="text-center text-muted py-5">
                <i class="bi ${isIncoming ? "bi-truck" : "bi-bag-check"} fs-2 d-block mb-2 opacity-50"></i>
                <div class="small fw-semibold">${
                    term
                        ? "No orders match your search."
                        : isIncoming
                            ? "No incoming orders right now."
                            : "No budget-approved requests waiting to be ordered."
                }</div>
            </div>
        `;
        return;
    }

    items.forEach((req) => {
        const br = req.budget_request || {};
        const eta = isIncoming ? getDeliveryEtaInfo(br.expected_delivery_date) : null;

        const card = document.createElement("div");
        card.className = isIncoming && eta?.isDue
            ? "border border-warning rounded-3 p-3 bg-warning-subtle bg-opacity-10"
            : "border rounded-3 p-3 bg-white";
        card.style.cursor = "pointer";
        card.title = "Click to inspect full order and request details";
        card.addEventListener("click", () => openRequestDetailModal(req));

        const top = document.createElement("div");
        top.className = "d-flex flex-wrap align-items-center justify-content-between gap-2 mb-2";

        const left = document.createElement("div");
        left.className = "d-flex flex-wrap align-items-center gap-2";

        const codeSpan = document.createElement("strong");
        codeSpan.className = "text-primary";
        codeSpan.textContent = req.is_direct_request
            ? `${req.request_code} · Direct Stock`
            : `${req.request_code} · ${req.ticket_code}`;
        left.appendChild(codeSpan);

        const typeBadge = document.createElement("span");
        typeBadge.className = "badge rounded-pill text-bg-light border";
        typeBadge.textContent = req.request_type === "asset_replacement"
            ? (req.is_direct_request ? "Campus Asset" : "Asset Replacement")
            : "Spare Part";
        left.appendChild(typeBadge);

        if (isIncoming && eta) {
            const etaBadge = document.createElement("span");
            etaBadge.className = `badge rounded-pill ${eta.badgeCls}`;
            etaBadge.innerHTML = `<i class="bi ${eta.isDue ? "bi-bell-fill" : "bi-calendar-event"} me-1"></i>`;
            etaBadge.appendChild(document.createTextNode(eta.label));
            left.appendChild(etaBadge);
        } else {
            const readyBadge = document.createElement("span");
            readyBadge.className = "badge rounded-pill text-bg-primary";
            readyBadge.textContent = "Budget Approved — Ready to Order";
            left.appendChild(readyBadge);
        }

        top.appendChild(left);

        const body = document.createElement("div");
        body.className = "small text-dark";

        const itemLine = document.createElement("div");
        itemLine.className = "fw-semibold";
        itemLine.textContent = req.is_direct_request
            ? `${req.quantity}x ${req.item_name} — ${req.department_name || "Supply Office Stockroom"}`
            : `${req.quantity}x ${req.item_name} — ${req.ticket_asset} (${req.ticket_building} · ${req.ticket_room})`;
        body.appendChild(itemLine);

        if (br.budget_code || br.order_reference) {
            const metaLine = document.createElement("div");
            metaLine.className = "mt-2 p-2 bg-light rounded border small text-muted";
            const parts = [];
            if (br.budget_code) parts.push(br.budget_code);
            if (br.department_name) parts.push(br.department_name);
            if (br.approved_amount !== null && br.approved_amount !== undefined) {
                parts.push(`Approved: ${fmtCurrency(br.approved_amount)}`);
            } else if (br.estimated_cost !== null && br.estimated_cost !== undefined) {
                parts.push(`Est: ${fmtCurrency(br.estimated_cost)}`);
            }
            if (br.order_reference) parts.push(`PO / Ref: ${br.order_reference}`);
            if (br.expected_delivery_date) parts.push(`ETA: ${br.expected_delivery_date}`);
            metaLine.textContent = parts.join(" · ");
            body.appendChild(metaLine);
        }

        const footer = document.createElement("div");
        footer.className = "d-flex justify-content-end gap-2 mt-3 pt-2 border-top";
        if (isIncoming) {
            const btnArrive = document.createElement("button");
            btnArrive.type = "button";
            btnArrive.className = eta?.isDue ? "btn btn-sm btn-warning fw-semibold" : "btn btn-sm btn-primary fw-semibold";
            btnArrive.innerHTML = `<i class="bi bi-truck me-1"></i> Mark Arrived`;
            btnArrive.onclick = (e) => { e.stopPropagation(); openArriveModal(req); };
            footer.appendChild(btnArrive);
        } else {
            const btnOrder = document.createElement("button");
            btnOrder.type = "button";
            btnOrder.className = "btn btn-sm btn-primary fw-semibold";
            btnOrder.innerHTML = `<i class="bi bi-bag-check me-1"></i> Place Order`;
            btnOrder.onclick = (e) => { e.stopPropagation(); openPlaceOrderModal(req); };
            footer.appendChild(btnOrder);
        }

        card.append(top, body, footer);
        listEl.appendChild(card);
    });
}

async function loadOrders({ silent = false } = {}) {
    if (state.ordersInFlight && silent) return;
    state.ordersInFlight = true;
    const listEl = document.getElementById("ordersList");
    if (!silent && listEl && !state.readyOrders.length && !state.incomingOrders.length) {
        listEl.innerHTML = [1, 2, 3].map(() => `
            <div class="border rounded-3 p-3 bg-white placeholder-glow">
                <div class="d-flex justify-content-between align-items-center mb-2">
                    <span class="placeholder col-4 rounded"></span>
                    <span class="placeholder col-2 rounded"></span>
                </div>
                <span class="placeholder col-7 rounded d-block"></span>
            </div>
        `).join("");
    }
    try {
        const [readyRes, incRes] = await Promise.all([
            supplyService.getDashboard(state.session.accessToken, { status: "budget_approved" }),
            supplyService.getDashboard(state.session.accessToken, { status: "ordered" }),
        ]);
        state.stats = { ...state.stats, ...(incRes.stats || readyRes.stats || {}) };
        state.readyOrders = readyRes.requests || [];
        state.incomingOrders = incRes.requests || [];
        notifyDueDeliveries(state.incomingOrders);
        renderSupplyStats();
        renderOrders();
    } catch (err) {
        if (!silent) showToast(err.message || "Unable to load orders.", "error");
    } finally {
        state.ordersInFlight = false;
    }
}

function renderPartsTable(parts) {
    const tbody = document.getElementById("partsTableBody");
    if (!tbody) return;
    tbody.innerHTML = "";
    if (!parts.length) {
        tbody.innerHTML = `<tr><td colspan="6" class="text-center text-muted py-3">No spare parts found.</td></tr>`;
        return;
    }
    parts.forEach((p) => {
        const tr = document.createElement("tr");
        tr.innerHTML = `
            <td class="fw-semibold"></td>
            <td></td>
            <td></td>
            <td><span class="badge ${p.is_low_stock ? "text-bg-danger" : "text-bg-light border"}">${Number(p.quantity_on_hand) || 0} ${escapeHtml(p.unit || "pcs")}</span></td>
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

function renderTransactionsTable(txs) {
    const txBody = document.getElementById("transactionsTableBody");
    if (!txBody) return;
    txBody.innerHTML = "";
    if (!txs.length) {
        txBody.innerHTML = `<tr><td colspan="6" class="text-center text-muted py-3">No transactions recorded yet.</td></tr>`;
        return;
    }
    txs.slice(0, 20).forEach((t) => {
        const tr = document.createElement("tr");
        tr.innerHTML = `
            <td></td>
            <td><span class="badge text-bg-light border">${escapeHtml(t.transaction_type)}</span></td>
            <td class="${t.quantity_delta >= 0 ? "text-success fw-bold" : "text-danger fw-bold"}">${t.quantity_delta >= 0 ? `+${Number(t.quantity_delta)}` : Number(t.quantity_delta)}</td>
            <td>${Number(t.balance_after) || 0}</td>
            <td></td>
            <td class="text-muted">${t.created_at ? new Date(t.created_at).toLocaleString() : ""}</td>
        `;
        tr.children[0].textContent = `${t.spare_part_name} (${t.sku})`;
        tr.children[4].textContent = t.remarks || "—";
        txBody.appendChild(tr);
    });
}

async function loadInventory({ silent = false } = {}) {
    if (state.inventoryInFlight && silent) return;
    state.inventoryInFlight = true;
    if (!silent && !state.parts.length) {
        renderTableSkeleton("partsTableBody", 6, 5);
        renderTableSkeleton("transactionsTableBody", 6, 4);
    }
    try {
        const [parts, txs] = await Promise.all([
            supplyService.listParts(state.session.accessToken, {
                categoryId: state.partsCategory || null,
                search: state.partsSearch,
                lowStockOnly: state.lowStockOnly,
            }),
            supplyService.listTransactions(state.session.accessToken),
        ]);
        if (!state.partsSearch && !state.lowStockOnly && !state.partsCategory) {
            state.parts = parts || [];
            writeSupplyCache({ parts: state.parts });
        }
        state.transactions = txs || [];
        writeSupplyCache({ transactions: state.transactions.slice(0, 25) });
        renderPartsTable(parts || []);
        renderTransactionsTable(state.transactions);
    } catch (err) {
        if (!silent) showToast(err.message || "Unable to load inventory.", "error");
    } finally {
        state.inventoryInFlight = false;
    }
}

function buildAssetGroupKey(a) {
    return [
        String(a.name || "").trim().toLowerCase(),
        String(a.brand || "").trim().toLowerCase(),
        String(a.department_id ?? ""),
        String(a.building || "").trim().toLowerCase(),
        String(a.room || "").trim().toLowerCase(),
        String(a.supplier || "").trim().toLowerCase(),
        String(a.supplier_contact || "").trim().toLowerCase(),
        String(a.warranty_status || "none"),
        String(a.warranty_expires_at || ""),
        String(a.status || "active"),
    ].join("|");
}

function renderAssetsTable(assets) {
    const tbody = document.getElementById("assetsTableBody");
    if (!tbody) return;
    tbody.innerHTML = "";
    if (!assets.length) {
        tbody.innerHTML = `<tr><td colspan="7" class="text-center text-muted py-3">No assets found.</td></tr>`;
        return;
    }

    const groups = [];
    const groupMap = new Map();
    assets.forEach((a) => {
        const key = buildAssetGroupKey(a);
        let grp = groupMap.get(key);
        if (!grp) {
            grp = [];
            groupMap.set(key, grp);
            groups.push(grp);
        }
        grp.push(a);
    });

    groups.forEach((grp) => {
        grp.sort((x, y) => String(x.asset_tag || "").localeCompare(String(y.asset_tag || "")));
        const a = grp[0];
        const isCombined = grp.length > 1;
        const wm = WARRANTY_META[a.warranty_status] || WARRANTY_META.none;
        const tr = document.createElement("tr");
        tr.innerHTML = `
            <td class="fw-semibold asset-tag-cell"></td>
            <td><div class="fw-semibold asset-name-cell"></div><div class="text-muted asset-brand-cell" style="font-size:0.75rem;"></div></td>
            <td></td>
            <td></td>
            <td><div class="asset-seller-cell"></div><div class="text-muted asset-contact-cell" style="font-size:0.75rem;"></div></td>
            <td><span class="badge rounded-pill ${wm.cls}">${wm.label}</span><div class="text-muted" style="font-size:0.72rem;">${escapeHtml(a.warranty_expires_at || "")}</div></td>
            <td class="text-end asset-act-cell"></td>
        `;

        const tagCell = tr.querySelector(".asset-tag-cell");
        if (isCombined) {
            const firstTag = grp[0].asset_tag;
            const lastTag = grp[grp.length - 1].asset_tag;
            tagCell.innerHTML = `
                <div>${escapeHtml(firstTag)} – ${escapeHtml(lastTag)}</div>
                <span class="badge text-bg-primary-subtle text-primary-emphasis border mt-1">${grp.length} units</span>
            `;
        } else {
            tagCell.textContent = a.asset_tag;
        }

        tr.querySelector(".asset-name-cell").textContent = a.name;
        tr.querySelector(".asset-brand-cell").textContent = a.brand || "";
        tr.children[2].textContent = a.department_name || "Supply Office (Unassigned)";
        if (!a.department_id) {
            tr.children[2].className = "text-muted fst-italic";
        }
        const locParts = [a.building, a.room].filter(Boolean);
        tr.children[3].textContent = locParts.length ? locParts.join(" · ") : "Supply Office · Stockroom";
        if (!locParts.length) {
            tr.children[3].className = "text-muted fst-italic";
        }
        tr.querySelector(".asset-seller-cell").textContent = a.supplier || "—";
        tr.querySelector(".asset-contact-cell").textContent = a.supplier_contact || "";

        const actCell = tr.querySelector(".asset-act-cell");
        if (!isCombined) {
            const editBtn = document.createElement("button");
            editBtn.type = "button";
            editBtn.className = "btn btn-sm btn-outline-secondary act-edit";
            editBtn.textContent = "Edit";
            editBtn.onclick = () => openAssetModal(a);
            actCell.appendChild(editBtn);
            tbody.appendChild(tr);
            return;
        }

        const toggleBtn = document.createElement("button");
        toggleBtn.type = "button";
        toggleBtn.className = "btn btn-sm btn-outline-secondary";
        toggleBtn.textContent = `Units (${grp.length})`;
        actCell.appendChild(toggleBtn);
        tbody.appendChild(tr);

        const subRows = grp.map((unit) => {
            const subTr = document.createElement("tr");
            subTr.className = "table-light";
            subTr.hidden = true;
            subTr.innerHTML = `
                <td class="ps-4 small fw-semibold text-muted"></td>
                <td class="small"></td>
                <td class="small text-muted fst-italic"></td>
                <td class="small text-muted fst-italic"></td>
                <td class="small text-muted"></td>
                <td><span class="badge rounded-pill ${wm.cls}">${wm.label}</span></td>
                <td class="text-end"><button type="button" class="btn btn-sm btn-outline-secondary py-0 px-2 act-edit">Edit</button></td>
            `;
            subTr.children[0].textContent = unit.asset_tag;
            subTr.children[1].textContent = unit.brand ? `${unit.name} (${unit.brand})` : unit.name;
            subTr.children[2].textContent = unit.department_name || "Supply Office (Unassigned)";
            subTr.children[3].textContent = locParts.length ? locParts.join(" · ") : "Supply Office · Stockroom";
            subTr.children[4].textContent = unit.supplier || "—";
            subTr.querySelector(".act-edit").onclick = () => openAssetModal(unit);
            tbody.appendChild(subTr);
            return subTr;
        });

        let expanded = false;
        toggleBtn.addEventListener("click", () => {
            expanded = !expanded;
            subRows.forEach((r) => { r.hidden = !expanded; });
            toggleBtn.textContent = expanded ? "Hide" : `Units (${grp.length})`;
        });
    });
}

async function loadAssets({ silent = false } = {}) {
    if (state.assetsInFlight && silent) return;
    state.assetsInFlight = true;
    if (!silent && !state.assets.length) {
        renderTableSkeleton("assetsTableBody", 7, 5);
    }
    try {
        const assets = await supplyService.listAssets(state.session.accessToken, {
            warrantyStatus: state.assetWarranty || null,
            search: state.assetSearch,
        });
        if (!state.assetWarranty && !state.assetSearch) {
            state.assets = assets || [];
            writeSupplyCache({ assets: state.assets });
        }
        renderAssetsTable(assets || []);
    } catch (err) {
        if (!silent) showToast(err.message || "Unable to load assets.", "error");
    } finally {
        state.assetsInFlight = false;
    }
}

function openRequestDetailModal(req) {
    const st = REQ_STATUS_META[req.status] || { label: req.status, cls: "text-bg-secondary" };
    document.getElementById("rdReqCode").textContent = req.request_code;
    document.getElementById("rdTicketCode").textContent = req.is_direct_request
        ? "· Direct Supply Stock Request"
        : `· ${req.ticket_code}`;

    const stWrap = document.getElementById("rdStatusBadge");
    stWrap.className = `badge rounded-pill ${st.cls}`;
    stWrap.textContent = st.label;

    const tpWrap = document.getElementById("rdTypeBadge");
    tpWrap.className = "badge rounded-pill text-bg-light border";
    tpWrap.textContent = req.request_type === "asset_replacement"
        ? (req.is_direct_request ? "Campus Asset" : "Asset Replacement")
        : "Spare Part";

    const repLabel = req.is_direct_request
        ? "Supply Office (No Ticket)"
        : (req.reporter_name
            ? (req.reporter_school_id ? `${req.reporter_name} (${req.reporter_school_id})` : req.reporter_name)
            : "—");
    document.getElementById("rdReporter").textContent = repLabel;
    document.getElementById("rdReporterEmail").textContent = req.is_direct_request ? "" : (req.reporter_email || "");
    document.getElementById("rdLocation").textContent = `${req.ticket_building || "—"} · ${req.ticket_room || "—"}`;
    document.getElementById("rdTicketAsset").textContent = req.ticket_asset || "—";

    const filedDate = req.ticket_created_at
        ? new Date(req.ticket_created_at).toLocaleString("en-PH", { dateStyle: "medium", timeStyle: "short" })
        : "";
    document.getElementById("rdTicketMeta").textContent = [req.ticket_category_name, filedDate].filter(Boolean).join(" · ") || "—";
    document.getElementById("rdTicketDesc").textContent = req.is_direct_request
        ? "Initiated directly by Supply Office for inventory restocking or stockroom acquisition."
        : (req.ticket_description || "No description recorded.");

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
        if (!req.is_direct_request) {
            const b3 = document.createElement("button");
            b3.type = "button";
            b3.className = "btn btn-sm btn-outline-danger fw-semibold";
            b3.innerHTML = `<i class="bi bi-x-circle me-1"></i> Decline`;
            b3.onclick = () => runAfterClose(openDeclineModal);
            actionsWrap.appendChild(b3);
        }
    } else if (req.status === "budget_approved") {
        const b1 = document.createElement("button");
        b1.type = "button";
        b1.className = "btn btn-sm btn-primary fw-semibold";
        b1.innerHTML = `<i class="bi bi-bag-check me-1"></i> Place Order`;
        b1.onclick = () => runAfterClose(openPlaceOrderModal);
        actionsWrap.appendChild(b1);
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

function formatAssetDisplayLabel(asset) {
    return `${asset.asset_tag} · ${asset.name}`;
}

function getAvailableInventoryAssets() {
    return state.assets.filter((a) => a.status !== "retired");
}

function resolveTypedIssueAsset(rawValue) {
    const query = String(rawValue || "").trim().toLowerCase();
    if (!query) return null;
    const pool = getAvailableInventoryAssets();
    if (state.issueSelectedAssetId) {
        const selected = pool.find((a) => String(a.id) === String(state.issueSelectedAssetId));
        if (selected && formatAssetDisplayLabel(selected).toLowerCase() === query) {
            return selected;
        }
    }
    const exactMatches = pool.filter(
        (a) =>
            formatAssetDisplayLabel(a).toLowerCase() === query ||
            String(a.asset_tag || "").toLowerCase() === query ||
            String(a.name || "").toLowerCase() === query
    );
    return exactMatches.length === 1 ? exactMatches[0] : null;
}

function renderIssueAssetSuggestions(query = "") {
    const box = document.getElementById("issueAssetSuggestions");
    if (!box) return;
    const term = String(query || "").trim().toLowerCase();
    const matches = getAvailableInventoryAssets()
        .filter((a) => {
            if (!term) return true;
            return (
                String(a.asset_tag || "").toLowerCase().includes(term) ||
                String(a.name || "").toLowerCase().includes(term) ||
                String(a.brand || "").toLowerCase().includes(term) ||
                String(a.building || "").toLowerCase().includes(term) ||
                String(a.room || "").toLowerCase().includes(term) ||
                formatAssetDisplayLabel(a).toLowerCase().includes(term)
            );
        })
        .sort((a, b) => {
            const aInStockroom = !a.building && !a.room ? 0 : 1;
            const bInStockroom = !b.building && !b.room ? 0 : 1;
            if (aInStockroom !== bInStockroom) return aInStockroom - bInStockroom;
            return String(a.asset_tag || "").localeCompare(String(b.asset_tag || ""));
        });

    box.innerHTML = "";
    if (!matches.length) {
        box.innerHTML = `<div class="list-group-item small text-danger py-2 px-3">Asset does not exist in inventory.</div>`;
        box.hidden = false;
        return;
    }

    const exactTagTyped = matches.some((a) => String(a.asset_tag || "").toLowerCase() === term);
    const deduped = [];
    const seenStockKeys = new Map();
    matches.forEach((a) => {
        const isStockroom = !a.building && !a.room;
        if (!exactTagTyped && isStockroom) {
            const key = buildAssetGroupKey(a);
            const existing = seenStockKeys.get(key);
            if (existing) {
                existing.count += 1;
                return;
            }
            const entry = { asset: a, count: 1 };
            seenStockKeys.set(key, entry);
            deduped.push(entry);
        } else {
            deduped.push({ asset: a, count: 1 });
        }
    });

    deduped.slice(0, 3).forEach(({ asset: a, count }) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "list-group-item list-group-item-action py-2 px-3 small d-flex justify-content-between align-items-center gap-2";
        const isStockroom = !a.building && !a.room;
        const locLabel = isStockroom
            ? (count > 1 ? `Stockroom · ${count} avail` : "Stockroom")
            : [a.building, a.room].filter(Boolean).join(" · ");
        const locCls = isStockroom ? "text-bg-success-subtle text-success-emphasis border" : "text-bg-light border";
        btn.innerHTML = `
            <span class="text-truncate"><strong>${escapeHtml(a.asset_tag)}</strong> · ${escapeHtml(a.name)}</span>
            <span class="badge ${locCls} flex-shrink-0">${escapeHtml(locLabel)}</span>
        `;
        btn.addEventListener("mousedown", (ev) => {
            ev.preventDefault();
            state.issueSelectedAssetId = a.id;
            const inputEl = document.getElementById("issueAssetInput");
            if (inputEl) {
                inputEl.value = formatAssetDisplayLabel(a);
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
    const isAssetReplacement = req.request_type === "asset_replacement";

    const partWrap = document.getElementById("issuePartPickerWrap");
    const partLabel = document.getElementById("issuePartLabel");
    const partInput = document.getElementById("issuePartInput");
    partInput.classList.remove("is-invalid");
    if (partWrap) partWrap.hidden = isAssetReplacement;
    if (partLabel) {
        partLabel.textContent = "Spare Part from Inventory (Deducts Stock)";
    }
    const prelinked = !isAssetReplacement && req.spare_part_id
        ? state.parts.find((p) => String(p.id) === String(req.spare_part_id))
        : null;
    state.issueSelectedPartId = prelinked ? prelinked.id : null;
    partInput.value = prelinked ? formatPartDisplayLabel(prelinked) : "";
    const suggestionsBox = document.getElementById("issuePartSuggestions");
    if (suggestionsBox) suggestionsBox.hidden = true;

    const assetLabel = document.getElementById("issueAssetLabel");
    const assetInput = document.getElementById("issueAssetInput");
    assetInput?.classList.remove("is-invalid");
    if (assetLabel) {
        assetLabel.textContent = isAssetReplacement
            ? "Campus Asset from Inventory *"
            : "Link Campus Asset (Optional)";
    }
    if (assetInput) {
        assetInput.placeholder = isAssetReplacement
            ? "Type asset tag or asset name..."
            : "Type asset tag or asset name (optional)...";
    }
    const prelinkedAsset = req.asset_id
        ? getAvailableInventoryAssets().find((a) => String(a.id) === String(req.asset_id))
        : null;
    state.issueSelectedAssetId = prelinkedAsset ? prelinkedAsset.id : null;
    if (assetInput) assetInput.value = prelinkedAsset ? formatAssetDisplayLabel(prelinkedAsset) : "";
    const assetSuggestionsBox = document.getElementById("issueAssetSuggestions");
    if (assetSuggestionsBox) assetSuggestionsBox.hidden = true;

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

function openDeclineModal(req) {
    state.activeRequest = req;
    hideFeedback("declineFormFeedback");
    document.getElementById("declineSummaryText").textContent = `${req.request_code}: ${req.quantity}x ${req.item_name} (${req.ticket_code} · Requested by ${req.requester_name})`;
    document.getElementById("declineReasonInput").value = "";
    bootstrap.Modal.getOrCreateInstance(document.getElementById("declineRequestModal")).show();
}

function openPlaceOrderModal(req) {
    state.activeRequest = req;
    hideFeedback("placeOrderFeedback");
    const refInput = document.getElementById("placeOrderRefInput");
    refInput.classList.remove("is-invalid");
    refInput.value = "";
    document.getElementById("placeOrderEtaInput").value = "";
    document.getElementById("placeOrderRemarksInput").value = "";
    const approvedTxt = req.budget_request?.approved_amount !== null && req.budget_request?.approved_amount !== undefined
        ? ` · Approved: ${fmtCurrency(req.budget_request.approved_amount)}`
        : "";
    document.getElementById("placeOrderSummaryText").textContent = `${req.request_code}: ${req.quantity}x ${req.item_name} (${req.ticket_code}${approvedTxt})`;
    bootstrap.Modal.getOrCreateInstance(document.getElementById("placeOrderModal")).show();
}

function clearArriveFormErrors() {
    hideFeedback("arriveFormFeedback");
    ["arriveBrandInput", "arriveSellerInput", "arriveContactInput", "arriveWarrantyInput"].forEach((id) => {
        document.getElementById(id)?.classList.remove("is-invalid");
    });
}

function openArriveModal(req) {
    state.activeRequest = req;
    clearArriveFormErrors();
    const isDirect = Boolean(req.is_direct_request);
    const isDirectSpare = isDirect && req.request_type === "spare_part";

    document.getElementById("arriveSummaryText").textContent = `${req.request_code}: ${req.quantity}x ${req.item_name} (Ref: ${req.budget_request?.order_reference || "—"})`;
    document.getElementById("arriveSpareRestockHint").hidden = !isDirectSpare;
    document.getElementById("arriveAssetFieldsWrap").hidden = isDirectSpare;
    document.getElementById("arriveIssueNowWrap").hidden = isDirect;
    document.getElementById("arriveBrandInput").value = "";
    document.getElementById("arriveSellerInput").value = "";
    document.getElementById("arriveContactInput").value = "";
    document.getElementById("arriveWarrantyInput").value = "";
    document.getElementById("arriveRemarksInput").value = "";
    document.getElementById("arriveIssueNow").checked = !isDirect;
    bootstrap.Modal.getOrCreateInstance(document.getElementById("arriveModal")).show();
}

function syncDirectRequestFields() {
    const reqType = document.getElementById("drTypeSelect")?.value || "spare_part";
    const isSpare = reqType === "spare_part";
    const existingWrap = document.getElementById("drExistingPartWrap");
    const existingSel = document.getElementById("drExistingPartSelect");
    const catWrap = document.getElementById("drCatWrap");
    const catSel = document.getElementById("drCatSelect");
    const unitWrap = document.getElementById("drUnitWrap");
    const unitSel = document.getElementById("drUnitSelect");
    const nameInput = document.getElementById("drItemNameInput");

    if (existingWrap) existingWrap.hidden = !isSpare;
    if (unitWrap) unitWrap.hidden = !isSpare;
    if (catWrap) catWrap.className = isSpare ? "col-6" : "col-12";

    const selectedPartId = isSpare ? (existingSel?.value || "") : "";
    const part = selectedPartId
        ? state.parts.find((p) => String(p.id) === String(selectedPartId))
        : null;
    if (part) {
        if (nameInput) nameInput.value = part.name || "";
        if (catSel && part.category_id) catSel.value = String(part.category_id);
        if (catSel) catSel.disabled = true;
        if (unitSel && part.unit) {
            if (!Array.from(unitSel.options).some((o) => o.value === part.unit)) {
                const opt = document.createElement("option");
                opt.value = part.unit;
                opt.textContent = part.unit;
                unitSel.appendChild(opt);
            }
            unitSel.value = part.unit;
        }
        if (unitSel) unitSel.disabled = true;
    } else {
        if (catSel) catSel.disabled = false;
        if (unitSel) unitSel.disabled = false;
    }
}

function openDirectRequestModal() {
    hideFeedback("directReqFeedback");
    ["drItemNameInput", "drDeptSelect", "drCatSelect", "drQtyInput", "drCostInput", "drNotesInput"].forEach((id) => {
        document.getElementById(id)?.classList.remove("is-invalid");
    });

    const partSel = document.getElementById("drExistingPartSelect");
    if (partSel) {
        partSel.innerHTML = `<option value="">-- Request New Spare Part --</option>` +
            state.parts.map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.sku)} · ${escapeHtml(p.name)} (Stock: ${Number(p.quantity_on_hand) || 0} ${escapeHtml(p.unit || "pcs")})</option>`).join("");
        partSel.value = "";
    }

    document.getElementById("drTypeSelect").value = "spare_part";
    document.getElementById("drItemNameInput").value = "";
    document.getElementById("drQtyInput").value = "1";
    document.getElementById("drCostInput").value = "";
    document.getElementById("drNotesInput").value = "";
    document.getElementById("drUnitSelect").value = "pcs";
    syncDirectRequestFields();
    bootstrap.Modal.getOrCreateInstance(document.getElementById("directRequestModal")).show();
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
    document.getElementById("assetBrandInput").value = asset?.brand || "";
    if (asset?.category_id) document.getElementById("assetCatSelect").value = String(asset.category_id);
    populateAssetBuildingSelect(asset?.building || "");
    document.getElementById("assetRoomInput").value = asset?.room || "";
    document.getElementById("assetSerialInput").value = asset?.serial_number || "";
    document.getElementById("assetSupplierInput").value = asset?.supplier || "";
    document.getElementById("assetSupplierContactInput").value = asset?.supplier_contact || "";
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

    document.querySelectorAll(".orders-tab-pill").forEach((pill) => {
        pill.addEventListener("click", () => {
            state.ordersTab = pill.getAttribute("data-orders-tab") || "ready";
            document.querySelectorAll(".orders-tab-pill").forEach((p) => {
                p.classList.toggle("active", p === pill);
            });
            renderOrders();
        });
    });

    document.getElementById("btnViewDueOrders")?.addEventListener("click", () => {
        state.ordersTab = "incoming";
        document.querySelectorAll(".orders-tab-pill").forEach((p) => {
            p.classList.toggle("active", p.getAttribute("data-orders-tab") === "incoming");
        });
        renderOrders();
    });

    let tOrders;
    document.getElementById("ordersSearchInput")?.addEventListener("input", (e) => {
        clearTimeout(tOrders);
        tOrders = setTimeout(() => { state.ordersSearch = e.target.value; renderOrders(); }, 180);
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

    document.getElementById("btnNewDirectRequest")?.addEventListener("click", openDirectRequestModal);
    document.getElementById("drTypeSelect")?.addEventListener("change", () => {
        hideFeedback("directReqFeedback");
        syncDirectRequestFields();
    });
    document.getElementById("drExistingPartSelect")?.addEventListener("change", () => {
        hideFeedback("directReqFeedback");
        syncDirectRequestFields();
    });

    const directReqForm = document.getElementById("directRequestForm");
    directReqForm?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("directReqFeedback");
        ["drItemNameInput", "drDeptSelect", "drCatSelect", "drQtyInput", "drCostInput", "drNotesInput"].forEach((id) => {
            document.getElementById(id)?.classList.remove("is-invalid");
        });

        const showDirectErr = (inputId, msg) => {
            const el = document.getElementById(inputId);
            el?.classList.add("is-invalid");
            el?.focus();
            showFeedback("directReqFeedback", msg, "error");
        };

        const requestType = document.getElementById("drTypeSelect").value;
        const isSpare = requestType === "spare_part";
        const sparePartId = isSpare ? (document.getElementById("drExistingPartSelect").value || null) : null;
        const itemName = document.getElementById("drItemNameInput").value.trim();
        const deptId = Number(document.getElementById("drDeptSelect").value);
        const catId = Number(document.getElementById("drCatSelect").value);
        const unit = document.getElementById("drUnitSelect").value || "pcs";
        const qty = Number(document.getElementById("drQtyInput").value);
        const estCost = Number(document.getElementById("drCostInput").value);
        const notes = document.getElementById("drNotesInput").value.trim();

        if (!deptId) {
            showDirectErr("drDeptSelect", "Please select a department budget (configure departments in Budget Office first if empty).");
            return;
        }
        if (itemName.length < 2) {
            showDirectErr("drItemNameInput", "Item name must be at least 2 characters.");
            return;
        }
        if (!sparePartId && !catId) {
            showDirectErr("drCatSelect", "Please select a category.");
            return;
        }
        if (!Number.isInteger(qty) || qty < 1 || qty > 500) {
            showDirectErr("drQtyInput", "Quantity must be a whole number between 1 and 500.");
            return;
        }
        if (!Number.isFinite(estCost) || estCost <= 0) {
            showDirectErr("drCostInput", "Estimated cost must be greater than 0.");
            return;
        }
        if (notes.length < 5) {
            showDirectErr("drNotesInput", "Please enter quotation/purpose notes (at least 5 characters).");
            return;
        }

        const btn = document.getElementById("btnSubmitDirectRequest");
        setButtonLoading(btn, true, "Submit to Budget Office");
        try {
            const created = await supplyService.createDirectRequest(state.session.accessToken, {
                request_type: requestType,
                spare_part_id: sparePartId,
                item_name: itemName,
                category_id: sparePartId ? null : catId,
                unit: isSpare ? unit : "pcs",
                quantity: qty,
                department_id: deptId,
                estimated_cost: estCost,
                quotation_notes: notes,
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("directRequestModal")).hide();
            applyUpdatedPartsRequest(created, { isNew: true });
            showToast("Request submitted to Budget Office for approval.", "success");
            emitLiveSync("tickets");
        } catch (err) {
            showFeedback("directReqFeedback", err.message || "Unable to submit request.", "error");
        } finally {
            setButtonLoading(btn, false, "Submit to Budget Office");
        }
    });

    document.getElementById("btnAddPart")?.addEventListener("click", () => openPartModal(null));
    document.getElementById("partCatSelect")?.addEventListener("change", updateAutoSkuPreview);
    document.getElementById("btnAddAsset")?.addEventListener("click", () => openAssetModal(null));

    const issuePartInput = document.getElementById("issuePartInput");
    const issueSuggestionsBox = document.getElementById("issuePartSuggestions");
    const issueAssetInput = document.getElementById("issueAssetInput");
    const issueAssetSuggestionsBox = document.getElementById("issueAssetSuggestions");
    issuePartInput?.addEventListener("focus", () => {
        if (issueAssetSuggestionsBox) issueAssetSuggestionsBox.hidden = true;
        renderIssuePartSuggestions(issuePartInput.value);
    });
    issuePartInput?.addEventListener("input", () => {
        state.issueSelectedPartId = null;
        issuePartInput.classList.remove("is-invalid");
        hideFeedback("issueFormFeedback");
        renderIssuePartSuggestions(issuePartInput.value);
    });
    issueAssetInput?.addEventListener("focus", () => {
        if (issueSuggestionsBox) issueSuggestionsBox.hidden = true;
        renderIssueAssetSuggestions(issueAssetInput.value);
    });
    issueAssetInput?.addEventListener("input", () => {
        state.issueSelectedAssetId = null;
        issueAssetInput.classList.remove("is-invalid");
        hideFeedback("issueFormFeedback");
        renderIssueAssetSuggestions(issueAssetInput.value);
    });
    document.addEventListener("click", (e) => {
        const partWrap = document.getElementById("issuePartPickerWrap");
        if (issueSuggestionsBox && partWrap && !partWrap.contains(e.target)) {
            issueSuggestionsBox.hidden = true;
        }
        const assetWrap = document.getElementById("issueAssetPickerWrap");
        if (issueAssetSuggestionsBox && assetWrap && !assetWrap.contains(e.target)) {
            issueAssetSuggestionsBox.hidden = true;
        }
    });

    document.getElementById("issueForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.activeRequest) return;
        hideFeedback("issueFormFeedback");
        issuePartInput?.classList.remove("is-invalid");
        issueAssetInput?.classList.remove("is-invalid");

        const isAssetReplacement = state.activeRequest.request_type === "asset_replacement";
        const typedPart = isAssetReplacement ? "" : (issuePartInput?.value.trim() || "");
        const matchedPart = typedPart ? resolveTypedIssuePart(typedPart) : null;
        if (typedPart && !matchedPart) {
            issuePartInput?.classList.add("is-invalid");
            issuePartInput?.focus();
            showFeedback(
                "issueFormFeedback",
                "Part does not exist in inventory. Please select an existing part from the suggestions.",
                "error"
            );
            return;
        }

        const typedAsset = issueAssetInput?.value.trim() || "";
        const matchedAsset = resolveTypedIssueAsset(typedAsset);
        if (typedAsset && !matchedAsset) {
            issueAssetInput?.classList.add("is-invalid");
            issueAssetInput?.focus();
            showFeedback(
                "issueFormFeedback",
                isAssetReplacement
                    ? "Asset does not exist in inventory. Please select an existing campus asset from the suggestions."
                    : "Asset does not exist in inventory. Please select an existing asset from the suggestions or leave blank.",
                "error"
            );
            return;
        }

        if (state.activeRequest.status === "pending_supply") {
            if (isAssetReplacement && !matchedAsset) {
                issueAssetInput?.classList.add("is-invalid");
                issueAssetInput?.focus();
                showFeedback(
                    "issueFormFeedback",
                    "Please type and select an existing campus asset from inventory.",
                    "error"
                );
                return;
            }
            if (!isAssetReplacement && !matchedPart && !matchedAsset) {
                issuePartInput?.classList.add("is-invalid");
                issuePartInput?.focus();
                showFeedback(
                    "issueFormFeedback",
                    "Please select an existing spare part or campus asset from inventory.",
                    "error"
                );
                return;
            }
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
        const prevStatus = state.activeRequest.status;
        setButtonLoading(btn, true, "Issue to Maintenance");
        try {
            const selectedAssetId = matchedAsset ? matchedAsset.id : null;
            const updated = await supplyService.issueRequest(state.session.accessToken, state.activeRequest.id, {
                spare_part_id: matchedPart ? matchedPart.id : null,
                asset_id: selectedAssetId,
                supply_remarks: document.getElementById("issueRemarksInput").value.trim() || null,
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("issueModal")).hide();
            applyUpdatedPartsRequest(updated, { prevStatus });
            showToast("Parts approved and issued to Maintenance.", "success");
            emitLiveSync("tickets");
            if (selectedAssetId || state.activeRequest.asset_id) {
                const aid = selectedAssetId || state.activeRequest.asset_id;
                const aIdx = state.assets.findIndex((a) => String(a.id) === String(aid));
                if (aIdx >= 0 && updated) {
                    state.assets[aIdx] = {
                        ...state.assets[aIdx],
                        building: updated.ticket_building || state.assets[aIdx].building,
                        room: updated.ticket_room || state.assets[aIdx].room,
                        department_id: updated.department_id ?? state.assets[aIdx].department_id,
                        department_name: updated.department_name || state.assets[aIdx].department_name,
                    };
                    writeSupplyCache({ assets: state.assets });
                    if (state.activeView === "viewAssets") renderAssetsTable(getFilteredAssets());
                }
            }
        } catch (err) {
            showFeedback("issueFormFeedback", err.message || "Unable to issue parts.", "error");
        } finally {
            setButtonLoading(btn, false, "Issue to Maintenance");
        }
    });

    document.getElementById("declineRequestForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.activeRequest) return;
        hideFeedback("declineFormFeedback");
        const btn = document.getElementById("btnConfirmDeclineRequest");
        const prevStatus = state.activeRequest.status;
        setButtonLoading(btn, true, "Decline Request");
        try {
            const note = document.getElementById("declineReasonInput").value.trim() || null;
            const updated = await supplyService.declineRequest(state.session.accessToken, state.activeRequest.id, {
                supply_remarks: note,
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("declineRequestModal")).hide();
            applyUpdatedPartsRequest(updated, { prevStatus });
            showToast("Request declined. Maintenance personnel notified.", "info");
            emitLiveSync("tickets");
        } catch (err) {
            showFeedback("declineFormFeedback", err.message || "Unable to decline request.", "error");
        } finally {
            setButtonLoading(btn, false, "Decline Request");
        }
    });

    document.getElementById("escalateBudgetForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.activeRequest) return;
        const btn = document.getElementById("btnConfirmEscalate");
        const prevStatus = state.activeRequest.status;
        setButtonLoading(btn, true, "Submit to Budget Office");
        try {
            const updated = await supplyService.requestBudget(state.session.accessToken, state.activeRequest.id, {
                department_id: Number(document.getElementById("escDeptSelect").value),
                estimated_cost: Number(document.getElementById("escCostInput").value),
                quotation_notes: document.getElementById("escQuoteInput").value.trim(),
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("escalateBudgetModal")).hide();
            applyUpdatedPartsRequest(updated, { prevStatus });
            showToast("Budget request submitted to Budget Office.", "success");
            emitLiveSync("tickets");
        } catch (err) {
            showToast(err.message || "Unable to submit budget request.", "error");
        } finally {
            setButtonLoading(btn, false, "Submit to Budget Office");
        }
    });

    const placeOrderRefEl = document.getElementById("placeOrderRefInput");
    placeOrderRefEl?.addEventListener("input", () => {
        placeOrderRefEl.classList.remove("is-invalid");
        hideFeedback("placeOrderFeedback");
    });
    document.getElementById("placeOrderForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.activeRequest) return;
        hideFeedback("placeOrderFeedback");
        placeOrderRefEl?.classList.remove("is-invalid");
        const orderRef = placeOrderRefEl?.value.trim() || "";
        if (orderRef.length < 2) {
            placeOrderRefEl?.classList.add("is-invalid");
            placeOrderRefEl?.focus();
            showFeedback("placeOrderFeedback", "PO / Order reference must be at least 2 characters.", "error");
            return;
        }
        const btn = document.getElementById("btnConfirmPlaceOrder");
        const prevStatus = state.activeRequest.status;
        setButtonLoading(btn, true, "Place Order");
        try {
            const updated = await supplyService.placeOrder(state.session.accessToken, state.activeRequest.id, {
                order_reference: orderRef,
                expected_delivery_date: document.getElementById("placeOrderEtaInput").value || null,
                supply_remarks: document.getElementById("placeOrderRemarksInput").value.trim() || null,
            });
            bootstrap.Modal.getOrCreateInstance(document.getElementById("placeOrderModal")).hide();
            applyUpdatedPartsRequest(updated, { prevStatus });
            showToast("Order placed! Tracking delivery.", "success");
            emitLiveSync("tickets");
        } catch (err) {
            showFeedback("placeOrderFeedback", err.message || "Unable to place order.", "error");
        } finally {
            setButtonLoading(btn, false, "Place Order");
        }
    });

    const arriveFormEl = document.getElementById("arriveForm");
    arriveFormEl?.addEventListener("input", clearArriveFormErrors);
    arriveFormEl?.addEventListener("change", clearArriveFormErrors);
    arriveFormEl?.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.activeRequest) return;
        clearArriveFormErrors();

        const showArriveError = (inputId, message) => {
            const el = document.getElementById(inputId);
            el?.classList.add("is-invalid");
            el?.focus();
            showFeedback("arriveFormFeedback", message, "error");
        };

        const isDirect = Boolean(state.activeRequest.is_direct_request);
        const isDirectSpare = isDirect && state.activeRequest.request_type === "spare_part";
        const brand = document.getElementById("arriveBrandInput").value.trim();
        const warrantyDate = document.getElementById("arriveWarrantyInput").value.trim();
        const seller = document.getElementById("arriveSellerInput").value.trim();
        const contact = document.getElementById("arriveContactInput").value.trim();

        if (!isDirectSpare) {
            if (!brand) {
                showArriveError("arriveBrandInput", "Brand is required.");
                return;
            }
            if (seller.length < 2) {
                showArriveError("arriveSellerInput", "Seller / supplier name must be at least 2 characters.");
                return;
            }
            if (contact.length < 5) {
                showArriveError("arriveContactInput", "Contact number must be at least 5 characters.");
                return;
            }
        }

        const btn = document.getElementById("btnConfirmArrive");
        const prevStatus = state.activeRequest.status;
        setButtonLoading(btn, true, "Confirm Arrival");
        try {
            const arrivePayload = {
                supply_remarks: document.getElementById("arriveRemarksInput").value.trim() || null,
                issue_immediately: isDirect ? false : document.getElementById("arriveIssueNow").checked,
            };
            if (!isDirectSpare) {
                arrivePayload.brand = brand;
                arrivePayload.supplier = seller;
                arrivePayload.supplier_contact = contact;
                arrivePayload.warranty_expires_at = warrantyDate || null;
            }
            const updated = await supplyService.markArrived(state.session.accessToken, state.activeRequest.id, arrivePayload);
            bootstrap.Modal.getOrCreateInstance(document.getElementById("arriveModal")).hide();
            applyUpdatedPartsRequest(updated, { prevStatus });
            showToast(
                isDirectSpare
                    ? "Spare parts received and added to Spare Parts Inventory."
                    : "Item arrival recorded and added to Assets & Warranty.",
                "success"
            );
            emitLiveSync("tickets");
            // Keep off-screen catalog cache synced when a new spare part or asset was auto-registered
            if (isDirectSpare) {
                supplyService.listParts(state.session.accessToken).then((parts) => {
                    if (parts) {
                        state.parts = parts;
                        state.stats.low_stock_parts = parts.filter((p) => p.is_low_stock).length;
                        renderSupplyStats();
                        writeSupplyCache({ parts, stats: state.stats });
                    }
                }).catch(() => {});
            } else {
                supplyService.listAssets(state.session.accessToken).then((assets) => {
                    if (assets) {
                        state.assets = assets;
                        writeSupplyCache({ assets });
                    }
                }).catch(() => {});
            }
        } catch (err) {
            showFeedback("arriveFormFeedback", err.message || "Unable to record arrival.", "error");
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
            let saved;
            if (isEdit) {
                saved = await supplyService.updatePart(state.session.accessToken, state.editingPart.id, {
                    name: partName,
                    category_id: categoryId,
                    unit: document.getElementById("partUnitInput").value.trim() || "pcs",
                    quantity_on_hand: qty,
                    unit_cost: unitCost,
                });
            } else {
                saved = await supplyService.createPart(state.session.accessToken, {
                    name: partName,
                    category_id: categoryId,
                    unit: document.getElementById("partUnitInput").value.trim() || "pcs",
                    quantity_on_hand: qty,
                    unit_cost: unitCost,
                });
            }
            bootstrap.Modal.getOrCreateInstance(document.getElementById("partModal")).hide();
            applyUpdatedPart(saved);
            showToast("Spare part saved.", "success");
            // Silently refresh ledger table when visible
            supplyService.listTransactions(state.session.accessToken).then((txs) => {
                if (txs) {
                    state.transactions = txs;
                    renderTransactionsTable(txs);
                    writeSupplyCache({ transactions: txs.slice(0, 25) });
                }
            }).catch(() => {});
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
        const deletedId = state.deletingPart.id;
        setButtonLoading(btn, true, "Delete Spare Part");
        try {
            await supplyService.deletePart(state.session.accessToken, deletedId);
            bootstrap.Modal.getOrCreateInstance(document.getElementById("deletePartConfirmModal")).hide();
            state.deletingPart = null;
            removeDeletedPart(deletedId);
            showToast("Spare part deleted.", "success");
        } catch (err) {
            showFeedback("deletePartFeedback", err.message || "Unable to delete spare part.", "error");
        } finally {
            setButtonLoading(btn, false, "Delete Spare Part");
        }
    });

    document.getElementById("assetBuildingSelect")?.addEventListener("change", syncAssetRoomSuggestions);

    document.getElementById("assetForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const btn = document.getElementById("btnSaveAsset");
        setButtonLoading(btn, true, "Save Asset");
        try {
            const payload = {
                name: document.getElementById("assetNameInput").value.trim(),
                brand: document.getElementById("assetBrandInput").value.trim() || null,
                category_id: Number(document.getElementById("assetCatSelect").value),
                building: document.getElementById("assetBuildingSelect").value.trim() || null,
                room: document.getElementById("assetRoomInput").value.trim() || null,
                serial_number: document.getElementById("assetSerialInput").value.trim() || null,
                supplier: document.getElementById("assetSupplierInput").value.trim() || null,
                supplier_contact: document.getElementById("assetSupplierContactInput").value.trim() || null,
                purchase_date: document.getElementById("assetPurchaseDate").value || null,
                warranty_expires_at: document.getElementById("assetWarrantyDate").value || null,
            };
            let saved;
            if (state.editingAsset) {
                saved = await supplyService.updateAsset(state.session.accessToken, state.editingAsset.id, payload);
            } else {
                saved = await supplyService.createAsset(state.session.accessToken, {
                    ...payload,
                    asset_tag: document.getElementById("assetTagInput").value.trim(),
                });
            }
            bootstrap.Modal.getOrCreateInstance(document.getElementById("assetModal")).hide();
            applyUpdatedAsset(saved);
            showToast("Asset record saved.", "success");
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
        clearSupplyCaches();
        await authService.logout(state.session.accessToken, "supply_office");
        clearPortalSession("supply_office");
        broadcastPortalLogout("supply_office", "logout");
        window.location.href = "../users/login.html";
    };
    document.getElementById("navLogout")?.addEventListener("click", handleLogout);
    document.getElementById("mobileLogoutBtn")?.addEventListener("click", handleLogout);
}

document.addEventListener("DOMContentLoaded", async () => {
    const session = requirePortalSession("supply_office", "../users/login.html");
    if (!session) return;
    state.session = session;

    renderProfileUi(session.profile);
    initHandlers();

    // Stale-while-revalidate: paint cached data immediately or show Bootstrap skeletons
    const cached = readSupplyCache();
    if (cached && Array.isArray(cached.requests)) {
        state.stats = { ...state.stats, ...(cached.stats || {}) };
        state.requests = cached.requests;
        state.categories = cached.categories || [];
        state.departments = cached.departments || [];
        state.parts = cached.parts || [];
        state.assets = cached.assets || [];
        state.transactions = cached.transactions || [];
        populateCatalogSelects();
        syncOrderBucketsFromRequests(state.requests);
        renderSupplyStats();
        renderRequests();
    } else {
        renderSupplySkeletons();
    }

    // Skip redundant /auth/me waterfall when a valid token & profile are already present in session
    const bootTasks = [loadRequests({ silent: Boolean(cached) }), loadCatalogs()];
    if (!session.profile || isAccessTokenExpiringSoon(session)) {
        bootTasks.push(
            authService.getMe(session.accessToken).then((fresh) => {
                updatePortalProfile("supply_office", fresh);
                state.session.profile = fresh;
                renderProfileUi(fresh);
            }).catch((err) => {
                if (err?.code === "SESSION_EXPIRED") return;
                if (err?.status === 401 || err?.status === 403) {
                    expirePortalSession("supply_office", { broadcast: true, loginPath: "../users/login.html" });
                }
            })
        );
    }

    await Promise.all(bootTasks);

    const refresh = () => {
        if (document.visibilityState !== "visible") return;
        if (state.activeView === "viewRequests") loadRequests({ silent: true });
        else if (state.activeView === "viewOrders") loadOrders({ silent: true });
        else if (state.activeView === "viewInventory") loadInventory({ silent: true });
        else if (state.activeView === "viewAssets") loadAssets({ silent: true });
    };
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("focus", refresh);
    onLiveSync(() => {
        if (document.visibilityState !== "visible") return;
        refresh();
        supplyService.listDepartments(session.accessToken).then((depts) => {
            if (depts) {
                state.departments = depts;
                populateCatalogSelects();
                writeSupplyCache({ departments: depts });
            }
        }).catch(() => {});
    });
    setInterval(refresh, 15000);
});
