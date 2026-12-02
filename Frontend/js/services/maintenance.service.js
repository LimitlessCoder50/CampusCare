/**
 * CampusCare V1 — Maintenance Portal Service Layer
 */

import { apiRequest } from "../core/http.js?v=20261202c";

export const maintenanceService = {
    async getQueue(token, { scope = "all", status = null, search = null } = {}) {
        const params = new URLSearchParams();
        if (scope) params.set("scope", scope);
        if (status && status !== "all") params.set("status", status);
        if (search && search.trim()) params.set("search", search.trim());
        const suffix = params.toString() ? `?${params.toString()}` : "";
        return apiRequest(`/maintenance/queue${suffix}`, { token });
    },

    async listAlerts(token, limit = 50) {
        return apiRequest(`/maintenance/alerts?limit=${encodeURIComponent(limit)}`, { token });
    },

    async getTicketDetail(token, ticketId) {
        return apiRequest(`/maintenance/tickets/${encodeURIComponent(ticketId)}`, { token });
    },

    async claimTicket(token, ticketId) {
        return apiRequest(`/maintenance/tickets/${encodeURIComponent(ticketId)}/claim`, {
            method: "POST",
            token,
        });
    },

    async updateTicketStatus(token, ticketId, formData) {
        return apiRequest(`/maintenance/tickets/${encodeURIComponent(ticketId)}/status`, {
            method: "POST",
            token,
            body: formData,
        });
    },

    async toggleAvailability(token, isAvailable) {
        return apiRequest("/maintenance/availability", {
            method: "PATCH",
            token,
            body: { is_available: Boolean(isAvailable) },
        });
    },

    async updateProfile(token, { phoneNumber = null, department = null }) {
        return apiRequest("/maintenance/profile", {
            method: "PATCH",
            token,
            body: {
                phone_number: phoneNumber || null,
                department: department || null,
            },
        });
    },

    async getSupplyCatalog(token) {
        return apiRequest("/maintenance/supply-catalog", { token });
    },

    async createPartsRequest(token, ticketId, payload) {
        return apiRequest(`/maintenance/tickets/${ticketId}/parts-requests`, {
            method: "POST",
            token,
            body: payload,
        });
    },

    async createPartsRequestsBatch(token, ticketId, payload) {
        return apiRequest(`/maintenance/tickets/${ticketId}/parts-requests/batch`, {
            method: "POST",
            token,
            body: payload,
        });
    },

    async confirmPartsClaim(token, requestId) {
        return apiRequest(`/maintenance/parts-requests/${encodeURIComponent(requestId)}/confirm-claim`, {
            method: "POST",
            token,
        });
    },
};

