/**
 * CampusCare V1 — Shared Office Portal Login Controller (Supply Office & Budget Office)
 */

import {
    checkExistingSessionRedirect,
    initForgotPasswordModal,
    initStandardLoginForm,
} from "./login-shared.js";

document.addEventListener("DOMContentLoaded", () => {
    const portalRole = document.body.dataset.portalRole;
    if (!portalRole) return;

    if (checkExistingSessionRedirect(portalRole, "dashboard.html")) {
        return;
    }

    initStandardLoginForm({
        formId: "officeLoginForm",
        emailId: "officeEmail",
        passwordId: "officePassword",
        rememberId: "officeRememberMe",
        submitBtnId: "officeSubmitBtn",
        feedbackId: "officeFeedback",
        portalRole,
        dashboardPath: "dashboard.html",
    });

    initForgotPasswordModal({
        triggerId: "officeForgotLink",
        modalId: "ccForgotModal",
        formId: "forgotPasswordForm",
        emailId: "forgotEmailInput",
        submitBtnId: "forgotSubmitBtn",
        feedbackId: "forgotFeedback",
        portalRole,
    });
});
