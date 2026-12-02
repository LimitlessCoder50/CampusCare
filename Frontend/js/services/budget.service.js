/**
 * CampusCare V1 — Budget Office Service Layer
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

export const budgetService = {
    async getDashboard(token, { fiscalYear = null, status = null, search = null } = {}) {
        return apiRequest(`/budget/dashboard${qs({ fiscal_year: fiscalYear, status, search })}`, { token });
    },

    async listDepartments(token) {
        return apiRequest("/budget/departments", { token });
    },

    async upsertAllocation(token, body) {
        return apiRequest("/budget/allocations", { method: "PUT", token, body });
    },

    async approveRequest(token, budgetRequestId, body) {
        return apiRequest(`/budget/requests/${encodeURIComponent(budgetRequestId)}/approve`, {
            method: "POST",
            token,
            body,
        });
    },

    async rejectRequest(token, budgetRequestId, body) {
        return apiRequest(`/budget/requests/${encodeURIComponent(budgetRequestId)}/reject`, {
            method: "POST",
            token,
            body,
        });
    },

    async updateProfile(token, { phoneNumber = null }) {
        return apiRequest("/budget/profile", {
            method: "PATCH",
            token,
            body: { phone_number: phoneNumber || null },
        });
    },
};
