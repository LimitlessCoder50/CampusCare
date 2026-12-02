/**
 * CampusCare V1 — Maintenance Invitation Activation Controller
 * Enforces read-only Admin-assigned specialization and optional phone number (Gmail fallback).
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

function renderReadOnlySpecialties(categories) {
    const container = document.getElementById("setupSpecialtiesList");
    if (!container) return;
    container.innerHTML = "";

    categories.forEach((cat) => {
        const badge = document.createElement("span");
        badge.className = "specialty-pill";
        badge.innerHTML = `<i class="bi bi-wrench-adjustable-circle-fill"></i> <span></span>`;
        badge.querySelector("span").textContent = cat.name;
        container.appendChild(badge);
    });
}

document.addEventListener("DOMContentLoaded", async () => {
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
        const info = await authService.verifyMaintenanceInvite(token);
        document.getElementById("setupEmail").value = info.email;
        document.getElementById("setupSubheading").textContent = `Welcome, ${info.email}`;
        if (info.department) {
            document.getElementById("setupDepartment").value = info.department;
        }
        renderReadOnlySpecialties(info.assigned_categories || []);

        document.getElementById("stateVerifying").style.display = "none";
        document.getElementById("stateForm").style.display = "block";
    } catch (err) {
        showErrorState("Invitation Invalid or Expired", err.message);
        return;
    }

    const form = document.getElementById("setupPasswordForm");
    form?.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("setupFeedback");

        const firstEl = document.getElementById("setupFirstName");
        const midEl = document.getElementById("setupMiddleName");
        const lastEl = document.getElementById("setupLastName");
        const phoneEl = document.getElementById("setupPhone");
        const deptEl = document.getElementById("setupDepartment");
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
                "Enter a valid mobile number (09123456789 or +639123456789), or leave blank for Gmail alerts."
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
            await authService.activateMaintenanceAccount({
                token,
                first_name: firstEl.value.trim(),
                middle_name: midEl.value.trim() || null,
                last_name: lastEl.value.trim(),
                phone_number: rawPhone || null,
                department: deptEl.value.trim() || null,
                password: pwdEl.value,
            });
            showFeedback(
                "setupFeedback",
                "Account activated successfully! Redirecting you to the Maintenance login page…",
                "success"
            );
            setTimeout(() => {
                window.location.href = "../users/login.html";
            }, 1800);
        } catch (err) {
            setButtonLoading(submitBtn, false, "Activate Account");
            showFeedback("setupFeedback", err.message || "Could not activate account.", "error");
        }
    });
});

