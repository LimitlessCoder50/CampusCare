/**
 * CampusCare V1 — Isolated Per-Portal Session Storage, 90m Inactivity Guard & Cross-Tab Sync
 * Each role (user, maintenance, admin) stores its session under a distinct key
 * prefix so logging into one portal does not clash with another.
 */

import { API_BASE } from "./config.js";

const SESSION_KEY_PREFIX = "cc_session_";
const ACTIVITY_KEY_PREFIX = "cc_last_activity_";
const AUTH_SYNC_CHANNEL = "campuscare_auth_sync";
const AUTH_LOGOUT_STORAGE_KEY = "cc_auth_logout_evt";

export const INACTIVITY_TIMEOUT_MS = 90 * 60 * 1000; // 90 minutes
export const TOKEN_EXPIRY_SKEW_SECONDS = 60; // Proactively refresh within 60s of exp

const PORTAL_ROLES = ["user", "maintenance", "supply_office", "budget_office", "admin"];
const _liveSessionRefs = new Map();
const _lifecycleBoundRoles = new Set();
let _isRedirectingToLogin = false;

function storageKey(role) {
    return `${SESSION_KEY_PREFIX}${role}`;
}

function activityKey(role) {
    return `${ACTIVITY_KEY_PREFIX}${role}`;
}

export function portalLoginPath(role) {
    if (role === "admin") {
        if (typeof window !== "undefined" && (window.location.pathname || "").includes("/admin/")) {
            return "login.html";
        }
        return "../admin/login.html";
    }
    // Unified login page for Reporters, Maintenance, Supply, and Budget staff
    if (typeof window !== "undefined" && (window.location.pathname || "").includes("/users/")) {
        return "login.html";
    }
    return "../users/login.html";
}

export function portalDashboardPath(role) {
    const dirMap = {
        user: "users",
        maintenance: "maintenance",
        supply_office: "supply-office",
        budget_office: "budget-office",
        admin: "admin",
    };
    const dir = dirMap[role] || "users";
    if (typeof window !== "undefined" && (window.location.pathname || "").includes(`/${dir}/`)) {
        return "dashboard.html";
    }
    return `../${dir}/dashboard.html`;
}

export function decodeJwtExp(accessToken) {
    if (!accessToken || typeof accessToken !== "string") return null;
    const parts = accessToken.split(".");
    if (parts.length !== 3) return null;
    try {
        const b64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
        const padded = b64 + "=".repeat((4 - (b64.length % 4)) % 4);
        const decoded = JSON.parse(atob(padded));
        return typeof decoded?.exp === "number" ? decoded.exp : null;
    } catch (_) {
        return null;
    }
}

export function isAccessTokenExpiringSoon(tokenOrSession, skewSeconds = TOKEN_EXPIRY_SKEW_SECONDS) {
    const accessToken =
        typeof tokenOrSession === "string" ? tokenOrSession : tokenOrSession?.accessToken;
    const nowSec = Math.floor(Date.now() / 1000);
    const jwtExp = decodeJwtExp(accessToken);
    if (jwtExp !== null) {
        return jwtExp - nowSec <= skewSeconds;
    }

    const expiresAt = typeof tokenOrSession === "object" ? tokenOrSession?.expiresAt : null;
    if (typeof expiresAt === "number" && expiresAt > 0) {
        return expiresAt - Date.now() <= skewSeconds * 1000;
    }
    return false;
}

function _computeExpiresAt(accessToken, expiresIn = null) {
    const jwtExp = decodeJwtExp(accessToken);
    if (jwtExp !== null) {
        return jwtExp * 1000;
    }
    if (typeof expiresIn === "number" && expiresIn > 0) {
        return Date.now() + expiresIn * 1000;
    }
    return null;
}

function _syncLiveRef(role, sessionData) {
    if (!sessionData) {
        _liveSessionRefs.delete(role);
        return null;
    }
    const existingRef = _liveSessionRefs.get(role);
    if (existingRef) {
        Object.assign(existingRef, sessionData);
        return existingRef;
    }
    _liveSessionRefs.set(role, sessionData);
    return sessionData;
}

export function touchPortalActivity(role) {
    if (!role) return;
    const now = String(Date.now());
    try {
        localStorage.setItem(activityKey(role), now);
    } catch (_) {
        try {
            sessionStorage.setItem(activityKey(role), now);
        } catch (__) {
            /* ignore */
        }
    }
}

export function getLastPortalActivity(role) {
    if (!role) return null;
    try {
        const raw = localStorage.getItem(activityKey(role)) || sessionStorage.getItem(activityKey(role));
        if (raw) {
            const parsed = Number(raw);
            if (Number.isFinite(parsed) && parsed > 0) return parsed;
        }
    } catch (_) {
        /* ignore */
    }
    const sess = _readRawSession(role);
    return sess?.savedAt || null;
}

export function isPortalInactive(role, timeoutMs = INACTIVITY_TIMEOUT_MS) {
    const last = getLastPortalActivity(role);
    if (!last) return false;
    return Date.now() - last >= timeoutMs;
}

function _readRawSession(role) {
    const key = storageKey(role);
    let raw = null;
    try {
        raw = sessionStorage.getItem(key) || localStorage.getItem(key);
    } catch (_) {
        return null;
    }
    if (!raw) return null;
    try {
        const parsed = JSON.parse(raw);
        if (
            !parsed?.accessToken
            || parsed?.role !== role
            || (parsed.profile?.role && parsed.profile.role !== role)
        ) {
            try {
                sessionStorage.removeItem(key);
                localStorage.removeItem(key);
            } catch (_) {
                /* ignore */
            }
            return null;
        }
        return parsed;
    } catch (_) {
        return null;
    }
}

export function resolveActivePortalRole(tokenHint = null) {
    if (typeof window !== "undefined") {
        const path = window.location.pathname || "";
        if (path.includes("/admin/")) return "admin";
        if (path.includes("/maintenance/")) return "maintenance";
        if (path.includes("/supply-office/")) return "supply_office";
        if (path.includes("/budget-office/")) return "budget_office";
        if (path.includes("/users/")) return "user";
    }
    if (tokenHint) {
        for (const role of PORTAL_ROLES) {
            const live = _liveSessionRefs.get(role);
            if (live?.accessToken === tokenHint) return role;
            const stored = _readRawSession(role);
            if (stored?.accessToken === tokenHint) return role;
        }
    }
    for (const role of PORTAL_ROLES) {
        if (_readRawSession(role)) return role;
    }
    return "user";
}

export function savePortalSession({
    role,
    accessToken,
    refreshToken = null,
    expiresIn = null,
    profile,
    rememberMe = false,
}) {
    _isRedirectingToLogin = false;
    const sessionData = {
        role,
        accessToken,
        refreshToken: refreshToken || null,
        expiresAt: _computeExpiresAt(accessToken, expiresIn),
        profile,
        rememberMe: Boolean(rememberMe),
        savedAt: Date.now(),
    };

    const key = storageKey(role);
    sessionStorage.removeItem(key);
    localStorage.removeItem(key);

    const store = rememberMe ? localStorage : sessionStorage;
    store.setItem(key, JSON.stringify(sessionData));
    touchPortalActivity(role);
    return _syncLiveRef(role, sessionData);
}

export function updatePortalTokens(role, { accessToken, refreshToken = null, expiresIn = null, profile = null }) {
    const key = storageKey(role);
    const inLocal = Boolean(localStorage.getItem(key));
    const targetStore = inLocal ? localStorage : sessionStorage;
    const existing = _readRawSession(role) || _liveSessionRefs.get(role) || { role };

    const updated = {
        ...existing,
        role,
        accessToken,
        refreshToken: refreshToken || existing.refreshToken || null,
        expiresAt: _computeExpiresAt(accessToken, expiresIn),
        profile: profile || existing.profile || null,
        savedAt: Date.now(),
    };

    targetStore.setItem(key, JSON.stringify(updated));
    return _syncLiveRef(role, updated);
}

export function updatePortalProfile(role, profile) {
    const key = storageKey(role);
    const inLocal = localStorage.getItem(key);
    const targetStore = inLocal ? localStorage : sessionStorage;
    const raw = targetStore.getItem(key);
    if (!raw) return;

    try {
        const parsed = JSON.parse(raw);
        parsed.profile = profile;
        targetStore.setItem(key, JSON.stringify(parsed));
        _syncLiveRef(role, parsed);
    } catch (_) {
        clearPortalSession(role);
    }
}

export function getPortalSession(role) {
    const parsed = _readRawSession(role);
    if (!parsed) {
        _liveSessionRefs.delete(role);
        return null;
    }
    return _syncLiveRef(role, parsed);
}

export function clearPortalSession(role) {
    const key = storageKey(role);
    sessionStorage.removeItem(key);
    localStorage.removeItem(key);
    try {
        localStorage.removeItem(activityKey(role));
        sessionStorage.removeItem(activityKey(role));
    } catch (_) {
        /* ignore */
    }
    _liveSessionRefs.delete(role);
}

export function broadcastPortalLogout(role, reason = "logout") {
    const payload = {
        type: "PORTAL_LOGOUT",
        role,
        reason,
        ts: Date.now(),
        nonce: Math.random().toString(36).slice(2),
    };
    try {
        if (typeof BroadcastChannel !== "undefined") {
            const ch = new BroadcastChannel(AUTH_SYNC_CHANNEL);
            ch.postMessage(payload);
            ch.close();
        }
    } catch (_) {
        /* ignore */
    }
    try {
        localStorage.setItem(AUTH_LOGOUT_STORAGE_KEY, JSON.stringify(payload));
    } catch (_) {
        /* ignore */
    }
}

export function onPortalLogout(role, handler) {
    if (typeof handler !== "function") return () => {};
    let ch = null;
    try {
        if (typeof BroadcastChannel !== "undefined") {
            ch = new BroadcastChannel(AUTH_SYNC_CHANNEL);
            ch.addEventListener("message", (ev) => {
                if (ev?.data?.type === "PORTAL_LOGOUT" && ev.data.role === role) {
                    handler(ev.data);
                }
            });
        }
    } catch (_) {
        ch = null;
    }

    const onStorage = (ev) => {
        if (ev.key === AUTH_LOGOUT_STORAGE_KEY && ev.newValue) {
            try {
                const parsed = JSON.parse(ev.newValue);
                if (parsed?.type === "PORTAL_LOGOUT" && parsed.role === role) {
                    handler(parsed);
                }
            } catch (_) {
                /* ignore */
            }
        }
    };
    window.addEventListener("storage", onStorage);

    return () => {
        try {
            ch?.close();
        } catch (_) {
            /* ignore */
        }
        window.removeEventListener("storage", onStorage);
    };
}

export function expirePortalSession(role, { broadcast = true, loginPath = null } = {}) {
    clearPortalSession(role);
    if (broadcast) {
        broadcastPortalLogout(role, "expired");
        // Best-effort clear of HttpOnly refresh cookie on backend
        try {
            fetch(`${API_BASE}/auth/logout?portal_role=${encodeURIComponent(role)}`, {
                method: "POST",
                credentials: "include",
                keepalive: true,
            }).catch(() => {});
        } catch (_) {
            /* ignore */
        }
    }

    if (typeof window !== "undefined" && !_isRedirectingToLogin) {
        _isRedirectingToLogin = true;
        const target = loginPath || portalLoginPath(role);
        const sep = target.includes("?") ? "&" : "?";
        window.location.replace(`${target}${sep}reason=expired`);
    }
}

function _bindPortalLifecycleOnce(role, loginPath) {
    if (typeof window === "undefined" || _lifecycleBoundRoles.has(role)) return;
    _lifecycleBoundRoles.add(role);

    let lastWrite = 0;
    const recordActivity = () => {
        const now = Date.now();
        if (now - lastWrite < 15000) return;
        lastWrite = now;
        if (_readRawSession(role)) {
            touchPortalActivity(role);
        }
    };

    ["mousedown", "keydown", "touchstart", "scroll", "click"].forEach((evtName) => {
        window.addEventListener(evtName, recordActivity, { passive: true });
    });

    onPortalLogout(role, (evt) => {
        clearPortalSession(role);
        if (_isRedirectingToLogin) return;
        _isRedirectingToLogin = true;
        const target = loginPath || portalLoginPath(role);
        if (evt?.reason === "expired") {
            const sep = target.includes("?") ? "&" : "?";
            window.location.replace(`${target}${sep}reason=expired`);
        } else {
            window.location.replace(target);
        }
    });

    setInterval(() => {
        if (!_readRawSession(role)) return;
        if (isPortalInactive(role)) {
            expirePortalSession(role, { broadcast: true, loginPath });
        }
    }, 30000);
}

export function requirePortalSession(expectedRole, loginPath = null) {
    const targetLogin = loginPath || portalLoginPath(expectedRole);
    const session = getPortalSession(expectedRole);
    if (!session) {
        clearPortalSession(expectedRole);
        window.location.replace(targetLogin);
        return null;
    }

    if (isPortalInactive(expectedRole)) {
        expirePortalSession(expectedRole, { broadcast: true, loginPath: targetLogin });
        return null;
    }

    if (
        expectedRole === "user" &&
        (!session.profile?.profile_completed || !session.profile?.school_id)
    ) {
        window.location.replace(`${targetLogin}?needs_school_id=1`);
        return null;
    }

    touchPortalActivity(expectedRole);
    _bindPortalLifecycleOnce(expectedRole, targetLogin);
    return session;
}
