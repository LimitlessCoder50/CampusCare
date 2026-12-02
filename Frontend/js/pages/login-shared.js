/**
 * CampusCare V1 — Shared Portal Login & Forgot-Password Controller
 */

import { ApiError } from "../core/http.js?v=20261202c";
import { getPortalSession, portalDashboardPath, savePortalSession } from "../core/session.js?v=20261202c";
import {
    bindPasswordToggles,
    clearFieldErrorsOnInput,
    hideFeedback,
    setButtonLoading,
    setFieldError,
    showFeedback,
    showToast,
} from "../core/ui.js?v=20261202n";
import { authService } from "../services/auth.service.js?v=20261202c";

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function checkExistingSessionRedirect(portalRole, dashboardPath = "dashboard.html") {
    const params = new URLSearchParams(window.location.search);
    if (params.get("reason") === "expired") {
        return false;
    }
    if (portalRole === "user") {
        // Unified login page: redirect if any active non-admin portal session exists
        const nonAdminRoles = ["user", "maintenance", "supply_office", "budget_office"];
        const activeSessions = nonAdminRoles
            .map((r) => ({ role: r, session: getPortalSession(r) }))
            .filter(({ role, session }) => {
                if (!session) return false;
                if (role === "user" && (!session.profile?.profile_completed || !session.profile?.school_id)) {
                    return false;
                }
                return true;
            })
            .sort((a, b) => Number(b.session.savedAt || 0) - Number(a.session.savedAt || 0));

        if (!activeSessions.length) return false;
        window.location.replace(portalDashboardPath(activeSessions[0].role));
        return true;
    }

    const existing = getPortalSession(portalRole);
    if (!existing) return false;
    window.location.replace(dashboardPath);
    return true;
}

export function initStandardLoginForm({
    formId,
    emailId,
    passwordId,
    rememberId,
    submitBtnId,
    feedbackId,
    portalRole,
    dashboardPath = "dashboard.html",
    onSchoolIdRequired = null,
}) {
    bindPasswordToggles();
    clearFieldErrorsOnInput([emailId, passwordId]);

    // Show clean notice when redirected after session expiry / 90m inactivity
    const params = new URLSearchParams(window.location.search);
    if (params.get("reason") === "expired" && feedbackId) {
        showFeedback(
            feedbackId,
            "Your session expired due to inactivity. Please sign in again.",
            "info"
        );
        params.delete("reason");
        const cleanQuery = params.toString();
        const nextUrl = `${window.location.pathname}${cleanQuery ? `?${cleanQuery}` : ""}${window.location.hash || ""}`;
        window.history.replaceState(null, "", nextUrl);
    }

    const form = document.getElementById(formId);
    if (!form) return;

    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback(feedbackId);

        const emailEl = document.getElementById(emailId);
        const passwordEl = document.getElementById(passwordId);
        const rememberEl = document.getElementById(rememberId);
        const submitBtn = document.getElementById(submitBtnId);

        const email = emailEl.value.trim();
        const password = passwordEl.value;
        let valid = true;

        if (!email) {
            setFieldError(emailEl, `${emailId}Hint`, "Email is required.");
            valid = false;
        } else if (!EMAIL_RE.test(email)) {
            setFieldError(emailEl, `${emailId}Hint`, "Please enter a valid email address.");
            valid = false;
        }

        if (!password) {
            setFieldError(passwordEl);
            valid = false;
        }

        if (!valid) return;

        const rememberMe = Boolean(rememberEl?.checked);
        setButtonLoading(submitBtn, true, "Sign In");

        try {
            const res = await authService.login({
                email,
                password,
                portalRole,
                rememberMe,
            });

            const resolvedRole = res.role || portalRole;
            savePortalSession({
                role: resolvedRole,
                accessToken: res.access_token,
                refreshToken: res.refresh_token,
                expiresIn: res.expires_in,
                profile: res.profile,
                rememberMe,
            });

            if (resolvedRole === "user" && res.requires_school_id && typeof onSchoolIdRequired === "function") {
                setButtonLoading(submitBtn, false, "Sign In");
                onSchoolIdRequired(res);
                return;
            }

            window.location.href =
                resolvedRole === portalRole ? dashboardPath : portalDashboardPath(resolvedRole);
        } catch (err) {
            setButtonLoading(submitBtn, false, "Sign In");
            if (err instanceof ApiError && err.code === "NETWORK_ERROR") {
                showToast(err.message, "error");
                return;
            }
            if (err instanceof ApiError && err.status === 401) {
                passwordEl.classList.add("input-error");
            }
            showFeedback(feedbackId, err.message || "Sign in failed. Please try again.", "error");
        }
    });
}

export function initForgotPasswordModal({
    triggerId,
    modalId,
    formId,
    emailId,
    submitBtnId,
    feedbackId,
    portalRole,
}) {
    const trigger = document.getElementById(triggerId);
    const modalEl = document.getElementById(modalId);
    const form = document.getElementById(formId);
    if (!trigger || !modalEl || !form) return;

    clearFieldErrorsOnInput([emailId]);

    trigger.addEventListener("click", (e) => {
        e.preventDefault();
        hideFeedback(feedbackId);
        form.reset();
        bootstrap.Modal.getOrCreateInstance(modalEl).show();
    });

    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback(feedbackId);

        const emailEl = document.getElementById(emailId);
        const submitBtn = document.getElementById(submitBtnId);
        const email = emailEl.value.trim();

        if (!email || !EMAIL_RE.test(email)) {
            setFieldError(emailEl, `${emailId}Hint`, "Please enter a valid email address.");
            return;
        }

        setButtonLoading(submitBtn, true, "Send Reset Link");
        try {
            const res = await authService.forgotPassword(email, portalRole);
            showFeedback(feedbackId, res.message, "success");
            form.reset();
        } catch (err) {
            showFeedback(feedbackId, err.message || "Unable to send reset link.", "error");
        } finally {
            setButtonLoading(submitBtn, false, "Send Reset Link");
        }
    });
}

