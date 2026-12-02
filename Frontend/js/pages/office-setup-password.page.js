/**
 * CampusCare V1 — Shared Supply Office & Budget Office Invitation Activation Controller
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

const PH_PHONE_RE = /^(?:\+639|639|09)\d{9}$/;

function showErrorState(title, desc) {
    document.getElementById("stateVerifying").style.display = "none";
    document.getElementById("stateForm").style.display = "none";
    document.getElementById("stateError").style.display = "block";
    document.getElementById("errorTitle").textContent = title;
    document.getElementById("errorDesc").textContent = desc;
}

document.addEventListener("DOMContentLoaded", async () => {
    const expectedRole = document.body.dataset.portalRole || "";
    bindPasswordToggles();
    clearFieldErrorsOnInput([
        "setupFirstName",
        "setupLastName",
        "setupPhone",
        "setupPassword",
        "setupConfirmPassword",
    ]);

    bindPasswordStrength(
        document.getElementById("setupPassword"),
        document.getElementById("strengthBar"),
        document.getElementById("strengthText"),
        8
    );

    const token = new URLSearchParams(window.location.search).get("token") || "";
    if (!token) {
        showErrorState(
            "Missing Invitation Link",
            "No invitation token was found in the URL. Please open the activation link directly from your email."
        );
        return;
    }

    try {
        const info = await authService.verifyOfficeInvite(token);
        if (expectedRole && info.role !== expectedRole) {
            showErrorState(
                "Wrong Portal Link",
                "This invitation belongs to a different office portal. Please use the exact link sent to your email."
            );
            return;
        }
        document.getElementById("setupEmail").value = info.email;
        document.getElementById("setupSubheading").textContent = `Welcome, ${info.email}`;
        document.getElementById("stateVerifying").style.display = "none";
        document.getElementById("stateForm").style.display = "block";
    } catch (err) {
        showErrorState("Invitation Invalid or Expired", err.message);
        return;
    }

    document.getElementById("setupPasswordForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("setupFeedback");

        const firstEl = document.getElementById("setupFirstName");
        const midEl = document.getElementById("setupMiddleName");
        const lastEl = document.getElementById("setupLastName");
        const phoneEl = document.getElementById("setupPhone");
        const pwdEl = document.getElementById("setupPassword");
        const confirmEl = document.getElementById("setupConfirmPassword");
        const submitBtn = document.getElementById("setupSubmitBtn");

        let valid = true;
        if (!firstEl.value.trim()) {
            setFieldError(firstEl, "setupFirstNameHint", "First name is required.");
            valid = false;
        }
        if (!lastEl.value.trim()) {
            setFieldError(lastEl, "setupLastNameHint", "Last name is required.");
            valid = false;
        }

        const rawPhone = phoneEl.value.trim().replace(/[\s\-()]/g, "");
        if (rawPhone && !PH_PHONE_RE.test(rawPhone)) {
            setFieldError(
                phoneEl,
                "setupPhoneHint",
                "Enter a valid PH mobile number (09123456789 or +639123456789), or leave blank."
            );
            valid = false;
        }

        if (!pwdEl.value || pwdEl.value.length < 8) {
            setFieldError(pwdEl, "setupPasswordHint", "Password must be at least 8 characters.");
            valid = false;
        }
        if (pwdEl.value !== confirmEl.value) {
            setFieldError(confirmEl, "setupConfirmPasswordHint", "Passwords do not match.");
            valid = false;
        }
        if (!valid) return;

        setButtonLoading(submitBtn, true, "Activate Account");
        try {
            await authService.activateOfficeAccount({
                token,
                first_name: firstEl.value.trim(),
                middle_name: midEl.value.trim() || null,
                last_name: lastEl.value.trim(),
                phone_number: rawPhone || null,
                password: pwdEl.value,
            });
            showFeedback("setupFeedback", "Account activated! Redirecting to Sign In…", "success");
            setTimeout(() => {
                window.location.replace("../users/login.html");
            }, 1200);
        } catch (err) {
            setButtonLoading(submitBtn, false, "Activate Account");
            showFeedback("setupFeedback", err.message || "Activation failed.", "error");
        }
    });
});
