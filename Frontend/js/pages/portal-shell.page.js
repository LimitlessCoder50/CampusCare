/**
 * CampusCare V1 — Shared Authenticated Portal Shell Controller (Phase 1)
 * Provides route guarding, profile display (separate name parts), and Profile -> Change Password via Gmail link.
 */

import {
    clearPortalSession,
    requirePortalSession,
    updatePortalProfile,
} from "../core/session.js";
import {
    formatDisplayName,
    getInitials,
    hideFeedback,
    setButtonLoading,
    showFeedback,
    showToast,
} from "../core/ui.js";
import { authService } from "../services/auth.service.js";

function renderProfileUi(profile) {
    const displayName = formatDisplayName(profile);
    const initials = getInitials(profile);

    document.querySelectorAll(".user-display-name").forEach((el) => {
        el.textContent = displayName;
    });
    document.querySelectorAll(".user-greeting-name").forEach((el) => {
        el.textContent = profile.first_name || displayName;
    });
    document.querySelectorAll(".user-initials").forEach((el) => {
        el.textContent = initials;
    });
    document.querySelectorAll(".user-email-text").forEach((el) => {
        el.textContent = profile.email || "";
    });

    const firstEl = document.getElementById("profileFirstName");
    const midEl = document.getElementById("profileMiddleName");
    const lastEl = document.getElementById("profileLastName");
    const emailEl = document.getElementById("profileEmail");
    if (firstEl) firstEl.textContent = profile.first_name || "—";
    if (midEl) midEl.textContent = profile.middle_name || "—";
    if (lastEl) lastEl.textContent = profile.last_name || "—";
    if (emailEl) emailEl.textContent = profile.email || "—";

    const schoolIdEl = document.getElementById("profileSchoolId");
    if (schoolIdEl) schoolIdEl.textContent = profile.school_id || "—";

    const phoneEl = document.getElementById("profilePhone");
    if (phoneEl) {
        phoneEl.textContent = profile.phone_number
            ? `${profile.phone_number} (SMS Ready)`
            : "Not set (Gmail SMTP Fallback active)";
    }

    const specEl = document.getElementById("profileSpecialties");
    if (specEl) {
        const specs = profile.specialties || [];
        specEl.textContent = specs.length ? specs.map((s) => s.name).join(", ") : "None assigned";
    }
}

export function initPortalShell(portalRole) {
    const session = requirePortalSession(portalRole, "login.html");
    if (!session) return;

    renderProfileUi(session.profile);

    // Refresh profile from FastAPI so server-side changes reflect immediately
    authService
        .getMe(session.accessToken)
        .then((freshProfile) => {
            if (portalRole === "user" && (!freshProfile.profile_completed || !freshProfile.school_id)) {
                window.location.replace("login.html?needs_school_id=1");
                return;
            }
            updatePortalProfile(portalRole, freshProfile);
            renderProfileUi(freshProfile);
        })
        .catch(() => {
            clearPortalSession(portalRole);
            window.location.replace("login.html");
        });

    // Sidebar collapse/expand toggle
    const appEl = document.querySelector(".dashboard-app");
    const toggleBtn = document.getElementById("sidebarBrandToggle");
    toggleBtn?.addEventListener("click", () => {
        appEl?.classList.toggle("sidebar-expanded");
    });

    // View switching (Dashboard <-> Profile)
    const navItems = document.querySelectorAll("[data-view-target]");
    const views = document.querySelectorAll(".dash-view");
    navItems.forEach((link) => {
        link.addEventListener("click", (e) => {
            e.preventDefault();
            const targetId = link.getAttribute("data-view-target");
            navItems.forEach((n) => n.classList.remove("active"));
            link.classList.add("active");
            views.forEach((v) => {
                v.hidden = v.id !== targetId;
            });
        });
    });

    // Profile -> Change Password via expiring Gmail reset link (all 3 roles)
    const resetBtn = document.getElementById("btnRequestPasswordReset");
    resetBtn?.addEventListener("click", async () => {
        hideFeedback("profilePasswordFeedback");
        setButtonLoading(resetBtn, true, "Send Reset Link to Gmail");
        try {
            const res = await authService.requestProfilePasswordReset(session.accessToken);
            showFeedback("profilePasswordFeedback", res.message, "success");
            showToast(res.message, "success");
        } catch (err) {
            showFeedback(
                "profilePasswordFeedback",
                err.message || "Failed to send password reset link.",
                "error"
            );
        } finally {
            setButtonLoading(resetBtn, false, "Send Reset Link to Gmail");
        }
    });

    // Sign out
    const handleLogout = async (e) => {
        e.preventDefault();
        await authService.logout(session.accessToken);
        clearPortalSession(portalRole);
        window.location.href = "login.html";
    };
    document.getElementById("navLogout")?.addEventListener("click", handleLogout);
    document.getElementById("mobileLogoutBtn")?.addEventListener("click", handleLogout);
}

