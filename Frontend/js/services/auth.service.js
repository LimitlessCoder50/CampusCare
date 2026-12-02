/**
 * CampusCare V1 — Authentication Service Layer
 * Abstracts all auth, OTP, Google OAuth, invite activation, and password reset endpoints.
 */

import { getPublicConfig } from "../core/config.js";
import { apiRequest } from "../core/http.js?v=20261202c";

export const authService = {
    async login({ email, password, portalRole, rememberMe }) {
        return apiRequest("/auth/login", {
            method: "POST",
            body: {
                email,
                password,
                portal_role: portalRole,
                remember_me: Boolean(rememberMe),
            },
        });
    },

    async logout(token, portalRole = null) {
        const qs = portalRole ? `?portal_role=${encodeURIComponent(portalRole)}` : "";
        try {
            await apiRequest(`/auth/logout${qs}`, { method: "POST", token: token || null });
        } catch (_) {
            // Always clear client session even if token is already expired
        }
    },

    async getMe(token) {
        return apiRequest("/auth/me", { token });
    },

    // Manual User Registration + OTP
    async initiateRegistration(payload) {
        return apiRequest("/auth/register/initiate", { method: "POST", body: payload });
    },

    async verifyRegistrationOtp(email, otp) {
        return apiRequest("/auth/register/verify-otp", {
            method: "POST",
            body: { email, otp },
        });
    },

    async resendRegistrationOtp(email) {
        return apiRequest("/auth/register/resend-otp", {
            method: "POST",
            body: { email },
        });
    },

    // Google OAuth Sign-In + School ID Onboarding
    async startGoogleOAuth(redirectUrl) {
        const cfg = await getPublicConfig();
        if (!cfg.supabase_url) {
            throw new Error("Supabase URL is not configured on the backend.");
        }
        const params = new URLSearchParams({
            provider: "google",
            redirect_to: redirectUrl,
        });
        if (cfg.allowed_email_domain) {
            params.set("hd", cfg.allowed_email_domain);
        }
        window.location.href = `${cfg.supabase_url.replace(/\/+$/, "")}/auth/v1/authorize?${params.toString()}`;
    },

    async syncGoogleSession({ accessToken, refreshToken }) {
        return apiRequest("/auth/google/sync", {
            method: "POST",
            body: { access_token: accessToken, refresh_token: refreshToken || null },
        });
    },

    async completeSchoolId(schoolId, token) {
        return apiRequest("/auth/users/school-id", {
            method: "POST",
            token,
            body: { school_id: schoolId },
        });
    },

    async updateUserName(token, { firstName, middleName = null, lastName }) {
        return apiRequest("/auth/users/profile", {
            method: "PATCH",
            token,
            body: {
                first_name: firstName,
                middle_name: middleName || null,
                last_name: lastName,
            },
        });
    },

    // Forgot Password & Profile Change Password
    async forgotPassword(email, portalRole) {
        return apiRequest("/auth/forgot-password", {
            method: "POST",
            body: { email, portal_role: portalRole },
        });
    },

    async requestProfilePasswordReset(token) {
        return apiRequest("/auth/profile/request-password-reset", {
            method: "POST",
            token,
        });
    },

    async changePassword(token, currentPassword, newPassword) {
        return apiRequest("/auth/profile/change-password", {
            method: "POST",
            token,
            body: { current_password: currentPassword, new_password: newPassword },
        });
    },

    async verifyResetToken(token) {
        const qs = new URLSearchParams({ token }).toString();
        return apiRequest(`/auth/reset-password/verify?${qs}`);
    },

    async confirmResetPassword(token, newPassword) {
        return apiRequest("/auth/reset-password/confirm", {
            method: "POST",
            body: { token, new_password: newPassword },
        });
    },

    // Maintenance Email Invite Activation
    async verifyMaintenanceInvite(token) {
        const qs = new URLSearchParams({ token }).toString();
        return apiRequest(`/auth/maintenance/invitation/verify?${qs}`);
    },

    async activateMaintenanceAccount(payload) {
        return apiRequest("/auth/maintenance/invitation/activate", {
            method: "POST",
            body: payload,
        });
    },

    // Supply Office & Budget Office Email Invite Activation
    async verifyOfficeInvite(token) {
        const qs = new URLSearchParams({ token }).toString();
        return apiRequest(`/auth/office/invitation/verify?${qs}`);
    },

    async activateOfficeAccount(payload) {
        return apiRequest("/auth/office/invitation/activate", {
            method: "POST",
            body: payload,
        });
    },
};

