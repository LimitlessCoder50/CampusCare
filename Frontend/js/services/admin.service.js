/**
 * CampusCare V1 — Administrator Service Layer (Analytics, Invites, Workforce, Tickets & Logs)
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

    async listOffices(token, { role = null, search = null } = {}) {
        return apiRequest(`/admin/offices/personnel${qs({ role, search })}`, { token });
    },

    async updateOfficeStaff(token, role, staffId, payload) {
        return apiRequest(`/admin/offices/personnel/${role}/${staffId}`, {
            method: "PATCH",
            token,
            body: payload,
        });
    },

    async listOfficeInvitations(token, { role = null } = {}) {
        return apiRequest(`/admin/offices/invitations${qs({ role })}`, { token });
    },

    async inviteOfficeStaff(token, { email, role }) {
        return apiRequest("/admin/offices/invite", {
            method: "POST",
            token,
            body: { email, role },
        });
    },

    async resendOfficeInvite(token, invitationId) {
        return apiRequest(`/admin/offices/invitations/${invitationId}/resend`, {
            method: "POST",
            token,
        });
    },

    async revokeOfficeInvite(token, invitationId) {
        return apiRequest(`/admin/offices/invitations/${invitationId}/revoke`, {
            method: "POST",
            token,
        });
    },

    async listDepartments(token) {
        return apiRequest("/admin/departments", { token });
    },

    async createDepartment(token, { code, name }) {
        return apiRequest("/admin/departments", {
            method: "POST",
            token,
            body: { code, name },
        });
    },

    async updateDepartment(token, deptId, payload) {
        return apiRequest(`/admin/departments/${deptId}`, {
            method: "PATCH",
            token,
            body: payload,
        });
    },

    async listBuildings(token) {
        return apiRequest("/admin/buildings", { token });
    },

    async createBuilding(token, { name, code = null }) {
        return apiRequest("/admin/buildings", {
            method: "POST",
            token,
            body: { name, code: code || null },
        });
    },

    async updateBuilding(token, buildingId, payload) {
        return apiRequest(`/admin/buildings/${buildingId}`, {
            method: "PATCH",
            token,
            body: payload,
        });
    },

    async deleteBuilding(token, buildingId) {
        return apiRequest(`/admin/buildings/${buildingId}`, {
            method: "DELETE",
            token,
        });
    },

    async createRoom(token, { building_id, name }) {
        return apiRequest("/admin/rooms", {
            method: "POST",
            token,
            body: { building_id, name },
        });
    },

    async createRoomsBulk(token, { building_id, names }) {
        return apiRequest("/admin/rooms/bulk", {
            method: "POST",
            token,
            body: { building_id, names },
        });
    },

    async updateRoom(token, roomId, payload) {
        return apiRequest(`/admin/rooms/${roomId}`, {
            method: "PATCH",
            token,
            body: payload,
        });
    },

    async deleteRoom(token, roomId) {
        return apiRequest(`/admin/rooms/${roomId}`, {
            method: "DELETE",
            token,
        });
    },

    async sendTestSms(token, { phone_number, message = null }) {
        return apiRequest("/admin/sms/test", {
            method: "POST",
            token,
            body: {
                phone_number,
                message: message || null,
            },
        });
    },
};
