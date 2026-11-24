/**
 * CampusCare V1 — Administrator Service Layer (Analytics, Invites, Workforce, Tickets & Logs)
 */

import { apiRequest } from "../core/http.js";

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

export const adminService = {
    async getAnalytics(token) {
        return apiRequest("/admin/analytics", { token });
    },

    async listTickets(token, { status = null, categoryId = null, search = null } = {}) {
        return apiRequest(
            `/admin/tickets${qs({ status, category_id: categoryId, search })}`,
            { token }
        );
    },

    async getTicketDetail(token, ticketId) {
        return apiRequest(`/admin/tickets/${encodeURIComponent(ticketId)}`, { token });
    },

    async listMaintenance(token, { search = null } = {}) {
        return apiRequest(`/admin/maintenance${qs({ search })}`, { token });
    },

    async updateMaintenance(token, personnelId, body) {
        return apiRequest(`/admin/maintenance/${encodeURIComponent(personnelId)}`, {
            method: "PATCH",
            token,
            body,
        });
    },

    async listInvitations(token) {
        return apiRequest("/admin/maintenance/invitations", { token });
    },

    async inviteMaintenance(token, { email, categoryIds, department = null }) {
        return apiRequest("/admin/maintenance/invite", {
            method: "POST",
            token,
            body: {
                email,
                category_ids: categoryIds,
                department: department || null,
            },
        });
    },

    async resendInvitation(token, invitationId) {
        return apiRequest(`/admin/maintenance/invitations/${encodeURIComponent(invitationId)}/resend`, {
            method: "POST",
            token,
        });
    },

    async revokeInvitation(token, invitationId) {
        return apiRequest(`/admin/maintenance/invitations/${encodeURIComponent(invitationId)}/revoke`, {
            method: "POST",
            token,
        });
    },

    async listUsers(token, { search = null } = {}) {
        return apiRequest(`/admin/users${qs({ search })}`, { token });
    },

    async toggleUserStatus(token, userId, isActive) {
        return apiRequest(`/admin/users/${encodeURIComponent(userId)}/status`, {
            method: "PATCH",
            token,
            body: { is_active: Boolean(isActive) },
        });
    },

    async listCategories(token) {
        return apiRequest("/admin/categories", { token });
    },

    async createCategory(token, { name, description = null }) {
        return apiRequest("/admin/categories", {
            method: "POST",
            token,
            body: { name, description: description || null },
        });
    },

    async updateCategory(token, categoryId, body) {
        return apiRequest(`/admin/categories/${encodeURIComponent(categoryId)}`, {
            method: "PATCH",
            token,
            body,
        });
    },

    async listNotificationLogs(token, { channel = null, status = null, limit = 100 } = {}) {
        return apiRequest(
            `/logs/notifications${qs({ channel, status, limit })}`,
            { token }
        );
    },

    async resendNotification(token, logId) {
        return apiRequest(`/logs/notifications/${encodeURIComponent(logId)}/resend`, {
            method: "POST",
            token,
        });
    },

    async listAuditLogs(token, { actorRole = null, entityType = null, action = null, limit = 100 } = {}) {
        return apiRequest(
            `/logs/audit${qs({ actor_role: actorRole, entity_type: entityType, action, limit })}`,
            { token }
        );
    },
};
