/**
 * CampusCare V1 — Expiring-Link Password Reset Page Controller
 * Handles Profile Change Password & Forgot Password resets across roles.
 */

import {
    bindPasswordStrength,
    bindPasswordToggles,
    clearFieldErrorsOnInput,
    hideFeedback,
    setButtonLoading,
    setFieldError,
    showFeedback,
} from "../core/ui.js?v=20261202n";
import { authService } from "../services/auth.service.js";

function showInvalidState(message) {
    document.getElementById("resetVerifying").style.display = "none";
    document.getElementById("resetFormWrap").style.display = "none";
    document.getElementById("resetErrorState").style.display = "block";
    document.getElementById("resetErrorDesc").textContent = message;
}

document.addEventListener("DOMContentLoaded", async () => {
    bindPasswordToggles();
    clearFieldErrorsOnInput(["newPasswordInput", "confirmNewPasswordInput"]);

    bindPasswordStrength(
        document.getElementById("newPasswordInput"),
        document.getElementById("resetStrengthBar"),
        document.getElementById("resetStrengthText"),
        8
    );

    const token = new URLSearchParams(window.location.search).get("token") || "";
    if (!token) {
        showInvalidState("Missing password reset token. Please request a new reset link.");
        return;
    }

    let redirectPath = "/users/login.html";
    try {
        const info = await authService.verifyResetToken(token);
        redirectPath = info.redirect_login_path || "/users/login.html";
        document.getElementById("resetSubheading").textContent = `Reset password for ${info.email}`;
        document.getElementById("resetVerifying").style.display = "none";
        document.getElementById("resetFormWrap").style.display = "block";
    } catch (err) {
        showInvalidState(err.message || "This reset link is invalid or has expired.");
        return;
    }

    const form = document.getElementById("resetPasswordForm");
    form?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("resetFeedback");

        const pwdEl = document.getElementById("newPasswordInput");
        const confirmEl = document.getElementById("confirmNewPasswordInput");
        const submitBtn = document.getElementById("resetSubmitBtn");

        let valid = true;
        if (!pwdEl.value || pwdEl.value.length < 8) {
            setFieldError(pwdEl, "newPasswordInputHint", "Password must be at least 8 characters.");
            valid = false;
        }
        if (pwdEl.value !== confirmEl.value) {
            setFieldError(confirmEl, "confirmNewPasswordInputHint", "Passwords do not match.");
            valid = false;
        }
        if (!valid) return;

        setButtonLoading(submitBtn, true, "Update Password");
        try {
            const res = await authService.confirmResetPassword(token, pwdEl.value);
            document.getElementById("resetFormWrap").style.display = "none";
            document.getElementById("resetSuccessState").style.display = "block";
            document.getElementById("resetSuccessBtn").setAttribute("href", res.redirect_login_path || redirectPath);
        } catch (err) {
            setButtonLoading(submitBtn, false, "Update Password");
            showFeedback("resetFeedback", err.message || "Could not update password.", "error");
        }
    });
});

