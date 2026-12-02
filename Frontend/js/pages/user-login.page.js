/**
 * CampusCare V1 — Student / Faculty Login & Registration Page Controller
 */

import { ApiError } from "../core/http.js?v=20261202c";
import {
    clearPortalSession,
    getPortalSession,
    portalDashboardPath,
    savePortalSession,
    updatePortalProfile,
} from "../core/session.js?v=20261202c";
import {
    clearFieldErrorsOnInput,
    hideFeedback,
    setButtonLoading,
    setFieldError,
    showErrorModal,
    showFeedback,
    showToast,
    setupOtpBoxes,
} from "../core/ui.js?v=20261202n";
import { authService } from "../services/auth.service.js?v=20261202c";
import {
    checkExistingSessionRedirect,
    initForgotPasswordModal,
    initStandardLoginForm,
} from "./login-shared.js?v=20261202c";

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

let pendingOtpEmail = "";
let resendTimerId = null;

function openSchoolIdModal(sessionObj) {
    const modalEl = document.getElementById("ccSchoolIdModal");
    if (!modalEl) return;
    const greetingEl = document.getElementById("schoolIdGreeting");
    if (greetingEl && sessionObj?.profile) {
        greetingEl.textContent = `Welcome, ${sessionObj.profile.first_name}!`;
    }
    hideFeedback("schoolIdFeedback");
    document.getElementById("schoolIdForm")?.reset();
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
    setTimeout(() => document.getElementById("googleSchoolIdInput")?.focus(), 250);
}

function initSchoolIdModal() {
    const modalEl = document.getElementById("ccSchoolIdModal");
    const form = document.getElementById("schoolIdForm");
    const input = document.getElementById("googleSchoolIdInput");
    const btn = document.getElementById("schoolIdSubmitBtn");
    const cancelBtn = document.getElementById("schoolIdCancelBtn");
    if (!form || !input) return;

    clearFieldErrorsOnInput(["googleSchoolIdInput"]);

    cancelBtn?.addEventListener("click", () => {
        const session = getPortalSession("user");
        clearPortalSession("user");
        if (session?.accessToken) {
            authService.logout(session.accessToken).catch(() => {});
        }
        hideFeedback("schoolIdFeedback");
        form.reset();
        setFieldError(input, "googleSchoolIdInputHint", "");
        if (modalEl) {
            bootstrap.Modal.getOrCreateInstance(modalEl).hide();
        }
    });

    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("schoolIdFeedback");

        const schoolId = input.value.trim();
        if (!schoolId) {
            setFieldError(input, "googleSchoolIdInputHint", "School ID number is required.");
            return;
        }

        const session = getPortalSession("user");
        if (!session?.accessToken) {
            showFeedback("schoolIdFeedback", "Your session expired. Please sign in with Google again.", "error");
            return;
        }

        setButtonLoading(btn, true, "Save & Continue");
        try {
            const updatedProfile = await authService.completeSchoolId(schoolId, session.accessToken);
            updatePortalProfile("user", updatedProfile);
            window.location.href = "dashboard.html";
        } catch (err) {
            setButtonLoading(btn, false, "Save & Continue");
            showFeedback("schoolIdFeedback", err.message || "Could not save School ID.", "error");
        }
    });
}

async function handleGoogleOAuthCallbackIfPresent() {
    const hash = window.location.hash || "";
    if (!hash.includes("access_token=")) {
        return false;
    }

    const hashParams = new URLSearchParams(hash.replace(/^#/, ""));
    const accessToken = hashParams.get("access_token");
    const refreshToken = hashParams.get("refresh_token");

    // Clean sensitive OAuth tokens out of the browser URL bar immediately
    window.history.replaceState(null, "", window.location.pathname + window.location.search);

    if (!accessToken) return false;

    showFeedback("userFeedback", "Completing Google sign-in…", "info");
    try {
        const res = await authService.syncGoogleSession({ accessToken, refreshToken });
        const resolvedRole = res.role || "user";
        savePortalSession({
            role: resolvedRole,
            accessToken: res.access_token,
            refreshToken: res.refresh_token,
            expiresIn: res.expires_in,
            profile: res.profile,
            rememberMe: false,
        });
        hideFeedback("userFeedback");

        if (resolvedRole === "user" && res.requires_school_id) {
            openSchoolIdModal(res);
        } else {
            window.location.href = portalDashboardPath(resolvedRole);
        }
    } catch (err) {
        showFeedback("userFeedback", err.message || "Google sign-in could not be completed.", "error");
    }
    return true;
}

function initGoogleButton() {
    const btn = document.getElementById("googleSignInBtn");
    if (!btn) return;

    btn.addEventListener("click", async () => {
        hideFeedback("userFeedback");
        setButtonLoading(btn, true, "Continue with Google");
        try {
            const redirectUrl = `${window.location.origin}${window.location.pathname}`;
            await authService.startGoogleOAuth(redirectUrl);
        } catch (err) {
            setButtonLoading(btn, false, "Continue with Google");
            showToast(err.message || "Unable to start Google sign-in.", "error");
        }
    });
}

function initViewSwitcher() {
    const signInBox = document.getElementById("signInContainer");
    const signUpBox = document.getElementById("signUpContainer");
    document.getElementById("showSignUpLink")?.addEventListener("click", (e) => {
        e.preventDefault();
        hideFeedback("userFeedback");
        signInBox.style.display = "none";
        signUpBox.style.display = "block";
    });
    document.getElementById("showSignInLink")?.addEventListener("click", (e) => {
        e.preventDefault();
        hideFeedback("userFeedback");
        signUpBox.style.display = "none";
        signInBox.style.display = "block";
    });
}

function initRegistrationAndOtp() {
    const form = document.getElementById("userRegisterForm");
    if (!form) return;

    clearFieldErrorsOnInput([
        "regFirstName",
        "regLastName",
        "regSchoolId",
        "regEmail",
        "regPassword",
        "regConfirmPassword",
    ]);

    const otpErrorEl = document.getElementById("ccOtpError");
    const setOtpError = (msg = "", isSuccess = false) => {
        if (!otpErrorEl) return;
        otpErrorEl.textContent = msg;
        otpErrorEl.style.color = isSuccess ? "#16A34A" : "#DC2626";
        otpErrorEl.style.display = msg ? "block" : "none";
    };

    const otpBoxes = setupOtpBoxes("#ccOtpInputs", () => setOtpError(""));

    const startResendCooldown = (seconds) => {
        const resendBtn = document.getElementById("ccOtpResendBtn");
        const timerEl = document.getElementById("ccOtpResendTimer");
        resendBtn.disabled = true;
        clearInterval(resendTimerId);
        let remaining = seconds;
        timerEl.textContent = `(${remaining}s)`;

        resendTimerId = setInterval(() => {
            remaining -= 1;
            if (remaining <= 0) {
                clearInterval(resendTimerId);
                timerEl.textContent = "";
                resendBtn.disabled = false;
            } else {
                timerEl.textContent = `(${remaining}s)`;
            }
        }, 1000);
    };

    const openOtpModal = (email, cooldownSeconds = 30) => {
        pendingOtpEmail = email;
        document.getElementById("ccOtpEmailDisplay").textContent = email;
        otpBoxes?.clear();
        setOtpError("");
        startResendCooldown(cooldownSeconds);
        bootstrap.Modal.getOrCreateInstance(document.getElementById("ccOtpModal")).show();
        setTimeout(() => otpBoxes?.clear(), 250);
    };

    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideFeedback("userFeedback");

        const firstEl = document.getElementById("regFirstName");
        const midEl = document.getElementById("regMiddleName");
        const lastEl = document.getElementById("regLastName");
        const schoolIdEl = document.getElementById("regSchoolId");
        const emailEl = document.getElementById("regEmail");
        const passEl = document.getElementById("regPassword");
        const confirmEl = document.getElementById("regConfirmPassword");
        const submitBtn = document.getElementById("regSubmitBtn");

        let valid = true;
        [firstEl, lastEl, schoolIdEl, emailEl, passEl].forEach((el) => {
            if (!el.value.trim()) {
                setFieldError(el);
                valid = false;
            }
        });
        if (!EMAIL_RE.test(emailEl.value.trim())) {
            setFieldError(emailEl);
            valid = false;
        }
        if (passEl.value.length < 6) {
            setFieldError(passEl);
            valid = false;
        }
        if (!valid) return;

        if (passEl.value !== confirmEl.value) {
            setFieldError(confirmEl);
            showErrorModal("The passwords you entered do not match.", "Passwords Do Not Match");
            return;
        }

        setButtonLoading(submitBtn, true, "Sign Up");
        try {
            const res = await authService.initiateRegistration({
                first_name: firstEl.value.trim(),
                middle_name: midEl.value.trim() || null,
                last_name: lastEl.value.trim(),
                school_id: schoolIdEl.value.trim(),
                email: emailEl.value.trim(),
                password: passEl.value,
            });
            openOtpModal(res.email, res.cooldown_seconds || 30);
        } catch (err) {
            if (err instanceof ApiError && err.code === "NETWORK_ERROR") {
                showToast(err.message, "error");
            } else if (err instanceof ApiError && err.status === 409) {
                emailEl.classList.add("input-error");
                showErrorModal(err.message, "Registration Conflict");
            } else {
                showFeedback("userFeedback", err.message || "Could not start registration.", "error");
            }
        } finally {
            setButtonLoading(submitBtn, false, "Sign Up");
        }
    });

    document.getElementById("ccOtpVerifyBtn")?.addEventListener("click", async function () {
        const otp = otpBoxes?.getValue() || "";
        if (otp.length < 6) {
            setOtpError("Please enter all 6 digits of your verification code.");
            otpBoxes?.markError();
            return;
        }

        setButtonLoading(this, true, "Verify & Create Account");
        try {
            await authService.verifyRegistrationOtp(pendingOtpEmail, otp);
            clearInterval(resendTimerId);
            bootstrap.Modal.getOrCreateInstance(document.getElementById("ccOtpModal")).hide();

            document.getElementById("loginEmail").value = pendingOtpEmail;
            form.reset();
            document.getElementById("signUpContainer").style.display = "none";
            document.getElementById("signInContainer").style.display = "block";
            showFeedback("userFeedback", "Account verified and created! You may now sign in.", "success");
        } catch (err) {
            setOtpError(err.message || "Invalid verification code.");
            otpBoxes?.markError();
            otpBoxes?.clear();
        } finally {
            setButtonLoading(this, false, "Verify & Create Account");
        }
    });

    document.getElementById("ccOtpResendBtn")?.addEventListener("click", async function () {
        this.disabled = true;
        setOtpError("");
        try {
            const res = await authService.resendRegistrationOtp(pendingOtpEmail);
            startResendCooldown(res.cooldown_seconds || 30);
            otpBoxes?.clear();
            setOtpError("A new verification code has been sent to your email.", true);
        } catch (err) {
            setOtpError(err.message || "Failed to resend code.");
            this.disabled = false;
        }
    });
}

document.addEventListener("DOMContentLoaded", async () => {
    initViewSwitcher();
    initGoogleButton();
    initSchoolIdModal();
    initRegistrationAndOtp();

    initStandardLoginForm({
        formId: "userLoginForm",
        emailId: "loginEmail",
        passwordId: "loginPassword",
        rememberId: "rememberMe",
        submitBtnId: "loginSubmitBtn",
        feedbackId: "userFeedback",
        portalRole: "user",
        dashboardPath: "dashboard.html",
        onSchoolIdRequired: openSchoolIdModal,
    });

    initForgotPasswordModal({
        triggerId: "forgotPasswordLink",
        modalId: "ccForgotModal",
        formId: "forgotPasswordForm",
        emailId: "forgotEmailInput",
        submitBtnId: "forgotSubmitBtn",
        feedbackId: "forgotFeedback",
        portalRole: "user",
    });

    const handledOAuth = await handleGoogleOAuthCallbackIfPresent();
    if (handledOAuth) return;

    const existing = getPortalSession("user");
    if (
        existing
        && existing.profile?.role === "user"
        && (!existing.profile?.profile_completed || !existing.profile?.school_id)
    ) {
        openSchoolIdModal(existing);
        return;
    }

    // Clear stale ?needs_school_id=1 query param if no incomplete reporter session exists
    const urlParams = new URLSearchParams(window.location.search);
    if (urlParams.has("needs_school_id")) {
        urlParams.delete("needs_school_id");
        const cleanQs = urlParams.toString();
        window.history.replaceState(
            null,
            "",
            `${window.location.pathname}${cleanQs ? `?${cleanQs}` : ""}${window.location.hash || ""}`
        );
    }

    checkExistingSessionRedirect("user", "dashboard.html");
});

