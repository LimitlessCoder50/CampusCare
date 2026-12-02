/**
 * CampusCare V1 — Centralized HTTP Fetch Client with Shared Token Refresh Lock
 */

import { API_BASE } from "./config.js";
import {
    expirePortalSession,
    getPortalSession,
    isAccessTokenExpiringSoon,
    isPortalInactive,
    resolveActivePortalRole,
    updatePortalTokens,
} from "./session.js?v=20261202c";

export class ApiError extends Error {
    constructor(message, { status = 0, code = "REQUEST_ERROR", details = null } = {}) {
        super(message);
        this.name = "ApiError";
        this.status = status;
        this.code = code;
        this.details = details;
    }
}

const NON_REFRESHABLE_PREFIXES = [
    "/auth/login",
    "/auth/refresh",
    "/auth/logout",
    "/auth/register",
    "/auth/google/sync",
    "/auth/forgot-password",
    "/auth/reset-password",
    "/auth/maintenance/invitation",
    "/config/public",
    "/health",
];

function _isRefreshablePath(path) {
    return !NON_REFRESHABLE_PREFIXES.some((prefix) => path.startsWith(prefix));
}

// Single shared refresh lock & promise per portal so concurrent 401s fire ONLY ONE /auth/refresh
let isRefreshing = false;
const _refreshPromises = new Map();

export function isSessionRefreshing(role = null) {
    if (role) return _refreshPromises.has(role);
    return isRefreshing;
}

export async function refreshPortalAccessToken(role) {
    if (isPortalInactive(role)) {
        expirePortalSession(role);
        throw new ApiError("Your session expired due to inactivity. Please sign in again.", {
            status: 401,
            code: "SESSION_EXPIRED",
        });
    }

    if (_refreshPromises.has(role)) {
        return _refreshPromises.get(role);
    }

    isRefreshing = true;
    const promise = (async () => {
        const currentSession = getPortalSession(role);
        const bodyPayload = { portal_role: role };
        if (currentSession?.refreshToken) {
            bodyPayload.refresh_token = currentSession.refreshToken;
        }

        let resp;
        try {
            resp = await fetch(`${API_BASE}/auth/refresh?portal_role=${encodeURIComponent(role)}`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(bodyPayload),
                credentials: "include",
                cache: "no-store",
            });
        } catch (_) {
            throw new ApiError("Can't reach the server. Please check your connection and try again.", {
                status: 0,
                code: "NETWORK_ERROR",
            });
        }

        let data = null;
        const ct = resp.headers.get("content-type") || "";
        if (ct.includes("application/json")) {
            try {
                data = await resp.json();
            } catch (_) {
                data = null;
            }
        }

        if (!resp.ok || !data?.access_token) {
            expirePortalSession(role);
            throw new ApiError("Your session has expired. Please sign in again.", {
                status: 401,
                code: "SESSION_EXPIRED",
            });
        }

        const updated = updatePortalTokens(role, {
            accessToken: data.access_token,
            refreshToken: data.refresh_token || null,
            expiresIn: data.expires_in || null,
            profile: data.profile || null,
        });
        return updated.access_token || updated.accessToken;
    })().finally(() => {
        _refreshPromises.delete(role);
        isRefreshing = _refreshPromises.size > 0;
    });

    _refreshPromises.set(role, promise);
    return promise;
}

export async function apiRequest(
    path,
    { method = "GET", body = null, token = null, headers = {}, _retried = false } = {}
) {
    const canAutoRefresh = Boolean(token) && _isRefreshablePath(path);
    const role = canAutoRefresh ? resolveActivePortalRole(token) : null;

    let effectiveToken = token;
    if (canAutoRefresh && role) {
        if (isPortalInactive(role)) {
            expirePortalSession(role);
            throw new ApiError("Your session expired due to inactivity. Please sign in again.", {
                status: 401,
                code: "SESSION_EXPIRED",
            });
        }

        const latestSession = getPortalSession(role);
        if (latestSession?.accessToken) {
            effectiveToken = latestSession.accessToken;
        }

        // 1. Proactive refresh when JWT exp is within 60 seconds (or already past 1-hour TTL)
        if (!_retried && isAccessTokenExpiringSoon(latestSession || effectiveToken)) {
            effectiveToken = await refreshPortalAccessToken(role);
        }
    }

    const reqHeaders = { ...headers };
    let reqBody = body;

    if (body !== null && !(body instanceof FormData)) {
        reqHeaders["Content-Type"] = "application/json";
        reqBody = JSON.stringify(body);
    }

    if (effectiveToken) {
        reqHeaders["Authorization"] = `Bearer ${effectiveToken}`;
    }

    let response;
    try {
        response = await fetch(`${API_BASE}${path}`, {
            method,
            headers: reqHeaders,
            body: reqBody,
            credentials: "include",
            cache: "no-store",
        });
    } catch (_) {
        throw new ApiError("Can't reach the server. Please check your connection and try again.", {
            status: 0,
            code: "NETWORK_ERROR",
        });
    }

    // 2. Reactive 401 retry: refresh once via shared lock, then replay original request once
    if (response.status === 401 && canAutoRefresh && role) {
        if (!_retried) {
            const refreshedToken = await refreshPortalAccessToken(role);
            return apiRequest(path, {
                method,
                body,
                token: refreshedToken,
                headers,
                _retried: true,
            });
        }
        expirePortalSession(role);
        throw new ApiError("Your session has expired. Please sign in again.", {
            status: 401,
            code: "SESSION_EXPIRED",
        });
    }

    let data = null;
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
        data = await response.json();
    }

    if (!response.ok) {
        const message =
            data?.error?.message ||
            data?.detail ||
            `Request failed with status ${response.status}.`;
        const code = data?.error?.code || "API_ERROR";
        throw new ApiError(message, {
            status: response.status,
            code,
            details: data?.error?.details || null,
        });
    }

    return data;
}
