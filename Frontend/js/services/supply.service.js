/**
 * CampusCare V1 — Supply Office Service Layer
 */

import { apiRequest } from "../core/http.js?v=20261202c";

function qs(paramsObj) {
    const p = new URLSearchParams();
    Object.entries(paramsObj).forEach(([k, v]) => {
        if (v !== null && v !== undefined && String(v).trim() !== "" && v !== "all") {
            p.set(k, String(v).trim());
        }
    });
    const out = p.toString();
    return out ? `?${out}` : "";
}

export const supplyService = {
    async getDashboard(token, { status = null, search = null } = {}) {
        return apiRequest(`/supply/dashboard${qs({ status, search })}`, { token });
    },

    async listCategories(token) {
        return apiRequest("/supply/categories", { token });
    },

    async listDepartments(token) {
        return apiRequest("/supply/departments", { token });
    },

    async listLocations(token) {
        return apiRequest("/locations", { token });
    },

    async listParts(token, { categoryId = null, search = null, lowStockOnly = false } = {}) {
        return apiRequest(
            `/supply/parts${qs({ category_id: categoryId, search, low_stock_only: lowStockOnly ? "true" : null })}`,
            { token }
        );
    },

    async createPart(token, body) {
        return apiRequest("/supply/parts", { method: "POST", token, body });
    },

    async updatePart(token, partId, body) {
        return apiRequest(`/supply/parts/${encodeURIComponent(partId)}`, { method: "PATCH", token, body });
    },

    async deletePart(token, partId) {
        return apiRequest(`/supply/parts/${encodeURIComponent(partId)}`, { method: "DELETE", token });
    },

    async listTransactions(token) {
        return apiRequest("/supply/transactions", { token });
    },

    async listAssets(token, { departmentId = null, warrantyStatus = null, search = null } = {}) {
        return apiRequest(
            `/supply/assets${qs({ department_id: departmentId, warranty_status: warrantyStatus, search })}`,
            { token }
        );
    },

    async createAsset(token, body) {
        return apiRequest("/supply/assets", { method: "POST", token, body });
    },

    async updateAsset(token, assetId, body) {
        return apiRequest(`/supply/assets/${encodeURIComponent(assetId)}`, { method: "PATCH", token, body });
    },

    async issueRequest(token, requestId, body) {
        return apiRequest(`/supply/requests/${encodeURIComponent(requestId)}/issue`, {
            method: "POST",
            token,
            body,
        });
    },

    async declineRequest(token, requestId, body = {}) {
        return apiRequest(`/supply/requests/${encodeURIComponent(requestId)}/decline`, {
            method: "POST",
            token,
            body,
        });
    },

    async createDirectRequest(token, body) {
        return apiRequest("/supply/requests", {
            method: "POST",
            token,
            body,
        });
    },

    async requestBudget(token, requestId, body) {
        return apiRequest(`/supply/requests/${encodeURIComponent(requestId)}/request-budget`, {
            method: "POST",
            token,
            body,
        });
    },

    async placeOrder(token, requestId, body) {
        return apiRequest(`/supply/requests/${encodeURIComponent(requestId)}/place-order`, {
            method: "POST",
            token,
            body,
        });
    },

    async markArrived(token, requestId, body) {
        return apiRequest(`/supply/requests/${encodeURIComponent(requestId)}/mark-arrived`, {
            method: "POST",
            token,
            body,
        });
    },

    async updateProfile(token, { firstName, middleName = null, lastName }) {
        return apiRequest("/supply/profile", {
            method: "PATCH",
            token,
            body: {
                first_name: firstName,
                middle_name: middleName || null,
                last_name: lastName,
            },
        });
    },
};
