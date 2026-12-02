/**
 * CampusCare V1 — Ticketing & Category Service Layer
 */

import { apiRequest } from "../core/http.js?v=20261202c";

export const ticketService = {
    async listCategories(token) {
        return apiRequest("/categories", { token });
    },

    async listLocations(token) {
        return apiRequest("/locations", { token });
    },

    async getDashboardFeed(token, limit = 5) {
        const qs = new URLSearchParams({ limit: String(limit) }).toString();
        return apiRequest(`/tickets/dashboard-feed?${qs}`, { token });
    },

    async checkOpenDuplicates(token, { building, room }) {
        const qs = new URLSearchParams({ building, room }).toString();
        return apiRequest(`/tickets/open-duplicates?${qs}`, { token });
    },

    async listMyTickets(token, { status = null, search = null } = {}) {
        const params = new URLSearchParams();
        if (status && status !== "all") params.set("status", status);
        if (search && search.trim()) params.set("search", search.trim());
        const suffix = params.toString() ? `?${params.toString()}` : "";
        return apiRequest(`/tickets/mine${suffix}`, { token });
    },

    async listAlerts(token, limit = 50) {
        const qs = new URLSearchParams({ limit: String(limit) }).toString();
        return apiRequest(`/tickets/alerts?${qs}`, { token });
    },

    async createTicket(token, formData) {
        return apiRequest("/tickets", {
            method: "POST",
            token,
            body: formData,
        });
    },

    async getTicketDetail(token, ticketId) {
        return apiRequest(`/tickets/${encodeURIComponent(ticketId)}`, { token });
    },

    async submitFeedback(token, ticketId, { rating, confirmClose = true, remarks = null }) {
        return apiRequest(`/tickets/${encodeURIComponent(ticketId)}/feedback`, {
            method: "POST",
            token,
            body: { rating, confirm_close: confirmClose, remarks },
        });
    },

    async reopenTicket(token, ticketId, reason) {
        return apiRequest(`/tickets/${encodeURIComponent(ticketId)}/reopen`, {
            method: "POST",
            token,
            body: { reason },
        });
    },

    async cancelTicket(token, ticketId, reason = null) {
        return apiRequest(`/tickets/${encodeURIComponent(ticketId)}/cancel`, {
            method: "POST",
            token,
            body: { reason },
        });
    },
};

