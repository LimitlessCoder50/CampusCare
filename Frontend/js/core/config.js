/**
 * CampusCare V1 — Core Environment & API Configuration
 */

export const API_BASE = (() => {
    if (typeof window !== "undefined" && window.location.protocol.startsWith("http") && window.location.hostname) {
        const devFrontendPorts = ["5500", "3000", "5173", "8080"];
        if (devFrontendPorts.includes(window.location.port)) {
            return `${window.location.protocol}//${window.location.hostname}:8000/api/v1`;
        }
        return `${window.location.origin}/api/v1`;
    }
    return "http://127.0.0.1:8000/api/v1";
})();

let _publicConfigCache = null;

export async function getPublicConfig() {
    if (_publicConfigCache) return _publicConfigCache;
    const response = await fetch(`${API_BASE}/config/public`);
    if (!response.ok) {
        throw new Error("Unable to load system configuration from server.");
    }
    _publicConfigCache = await response.json();
    return _publicConfigCache;
}

