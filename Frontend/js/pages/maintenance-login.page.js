/**
 * CampusCare V1 — Maintenance Personnel Login Page Controller
 */

import {
    checkExistingSessionRedirect,
    initForgotPasswordModal,
    initStandardLoginForm,
} from "./login-shared.js";

document.addEventListener("DOMContentLoaded", () => {
    if (checkExistingSessionRedirect("maintenance", "dashboard.html")) {
        return;
    }

    initStandardLoginForm({
        formId: "maintLoginForm",
        emailId: "maintEmail",
        passwordId: "maintPassword",
        rememberId: "maintRememberMe",
        submitBtnId: "maintSubmitBtn",
        feedbackId: "maintFeedback",
        portalRole: "maintenance",
        dashboardPath: "dashboard.html",
    });

    initForgotPasswordModal({
        triggerId: "maintForgotLink",
        modalId: "ccForgotModal",
        formId: "forgotPasswordForm",
        emailId: "forgotEmailInput",
        submitBtnId: "forgotSubmitBtn",
        feedbackId: "forgotFeedback",
        portalRole: "maintenance",
    });
});

