/**
 * CampusCare V1 — Administrator Login Page Controller
 * (Strictly isolated: no public Forgot Password link on Admin login)
 */

import { checkExistingSessionRedirect, initStandardLoginForm } from "./login-shared.js?v=20261202c";

document.addEventListener("DOMContentLoaded", () => {
    if (checkExistingSessionRedirect("admin", "dashboard.html")) {
        return;
    }

    initStandardLoginForm({
        formId: "adminLoginForm",
        emailId: "adminEmail",
        passwordId: "adminPassword",
        rememberId: "adminRememberMe",
        submitBtnId: "adminSubmitBtn",
        feedbackId: "adminFeedback",
        portalRole: "admin",
        dashboardPath: "dashboard.html",
    });
});

