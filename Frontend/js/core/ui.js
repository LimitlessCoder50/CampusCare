/**
 * CampusCare V1 — Shared UI Helpers (Modals, Toasts, Validation, OTP, Password Strength)
 */

const _HTML_ESCAPE_MAP = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
    "`": "&#96;",
};

export function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"'`]/g, (ch) => _HTML_ESCAPE_MAP[ch]);
}

export function safeMediaUrl(url) {
    if (!url || typeof url !== "string") return "";
    const trimmed = url.trim();
    if (/^https?:\/\//i.test(trimmed) || trimmed.startsWith("/")) {
        return trimmed;
    }
    return "";
}

export function formatDisplayName(profile, fallback = "User") {
    if (!profile) return fallback;
    const parts = [profile.first_name, profile.middle_name, profile.last_name]
        .map((p) => (p || "").trim())
        .filter(Boolean);
    return parts.join(" ") || fallback;
}

export function getInitials(profile, fallback = "U") {
    if (!profile) return fallback;
    const first = (profile.first_name || "").trim()[0] || "";
    const last = (profile.last_name || "").trim()[0] || "";
    return (first + last).toUpperCase() || fallback;
}

export function togglePasswordVisibility(inputId, iconId) {
    const input = document.getElementById(inputId);
    const icon = document.getElementById(iconId);
    if (!input || !icon) return;

    const showing = input.type === "text";
    input.type = showing ? "password" : "text";
    icon.classList.toggle("bi-eye", showing);
    icon.classList.toggle("bi-eye-slash", !showing);
}

export function bindPasswordToggles(root = document) {
    root.querySelectorAll("[data-toggle-password]").forEach((btn) => {
        btn.addEventListener("click", () => {
            const targetId = btn.getAttribute("data-toggle-password");
            const iconId = btn.getAttribute("data-toggle-icon");
            togglePasswordVisibility(targetId, iconId);
        });
    });
}

export function showFeedback(boxId, message, type = "error") {
    const box = document.getElementById(boxId);
    if (!box) return;
    const icons = {
        error: "bi-exclamation-triangle-fill",
        success: "bi-check-circle-fill",
        info: "bi-info-circle-fill",
        warning: "bi-exclamation-circle-fill",
    };
    box.className = `feedback-box ${type}`;
    box.innerHTML = `<i class="bi ${icons[type] || icons.error} flex-shrink-0"></i><div></div>`;
    box.querySelector("div").textContent = message;
    box.style.display = "flex";
}

export function hideFeedback(boxId) {
    const box = document.getElementById(boxId);
    if (box) box.style.display = "none";
}

export function setFieldError(inputEl, hintId = null, message = "") {
    if (inputEl) {
        inputEl.classList.toggle("input-error", Boolean(message || message === null));
    }
    if (hintId) {
        const hintEl = document.getElementById(hintId);
        if (hintEl) {
            hintEl.textContent = message || "";
            hintEl.classList.toggle("visible", Boolean(message));
        }
    }
}

export function clearFieldErrorsOnInput(ids) {
    ids.forEach((id) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.addEventListener("input", () => {
            el.classList.remove("input-error");
            const hint = document.getElementById(`${id}Hint`);
            if (hint) {
                hint.textContent = "";
                hint.classList.remove("visible");
            }
        });
    });
}

export function showErrorModal(message, title = "Error") {
    const modalEl = document.getElementById("ccErrorModal");
    if (!modalEl || typeof bootstrap === "undefined") {
        alert(`${title}\n\n${message}`);
        return;
    }
    document.getElementById("ccErrorModalLabel").textContent = title;
    document.getElementById("ccErrorModalMessage").textContent = message;
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
}

const MAX_VISIBLE_TOASTS = 2;

export function showToast(message, type = "info", duration = 5500, title = null) {
    let container = document.getElementById("cc-toast-container");
    if (!container) {
        container = document.createElement("div");
        container.id = "cc-toast-container";
        document.body.appendChild(container);
    }

    const meta = {
        error: { icon: "bi-wifi-off", title: "Connection Error" },
        warning: { icon: "bi-exclamation-triangle-fill", title: "Warning" },
        success: { icon: "bi-check-circle-fill", title: "Success" },
        info: { icon: "bi-info-circle-fill", title: "Notice" },
    }[type] || { icon: "bi-info-circle-fill", title: "Notice" };

    const toast = document.createElement("div");
    toast.className = `cc-toast cc-toast-${type}`;
    toast.innerHTML = `
        <i class="bi ${meta.icon} cc-toast-icon"></i>
        <div class="cc-toast-body">
            <div class="cc-toast-title"></div>
            <div class="cc-toast-message"></div>
        </div>
        <button type="button" class="cc-toast-close" aria-label="Dismiss">&times;</button>
    `;
    toast.querySelector(".cc-toast-title").textContent = title || meta.title;
    toast.querySelector(".cc-toast-message").textContent = message;

    let timerId = null;
    let dismissed = false;
    const dismiss = () => {
        if (dismissed) return;
        dismissed = true;
        if (timerId !== null) {
            clearTimeout(timerId);
            timerId = null;
        }
        toast.classList.add("cc-toast-out");
        const removeNow = () => toast.remove();
        toast.addEventListener("animationend", removeNow, { once: true });
        setTimeout(removeNow, 280);
    };
    toast._dismiss = dismiss;
    toast.querySelector(".cc-toast-close").addEventListener("click", dismiss);
    if (duration > 0) timerId = setTimeout(dismiss, duration);

    // Enforce max 2 active notifications: smoothly dismiss oldest excess toast(s)
    const activeToasts = Array.from(container.querySelectorAll(".cc-toast:not(.cc-toast-out)"));
    while (activeToasts.length >= MAX_VISIBLE_TOASTS) {
        const oldest = activeToasts.shift();
        if (typeof oldest._dismiss === "function") oldest._dismiss();
        else oldest.remove();
    }

    container.appendChild(toast);
}

export function setButtonLoading(btn, isLoading, defaultText = "Submit") {
    if (!btn) return;
    if (isLoading) {
        btn.disabled = true;
        btn.dataset.originalHtml = btn.innerHTML;
        btn.innerHTML = `<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span> Processing...`;
    } else {
        btn.disabled = false;
        if (btn.dataset.originalHtml) {
            btn.innerHTML = btn.dataset.originalHtml;
        } else {
            btn.textContent = defaultText;
        }
    }
}

export function setupOtpBoxes(containerSelector = "#ccOtpInputs", onChange = null) {
    const container = document.querySelector(containerSelector);
    if (!container) return null;
    const boxes = Array.from(container.querySelectorAll(".cc-otp-box"));

    boxes.forEach((box, idx) => {
        box.addEventListener("input", () => {
            boxes.forEach((b) => b.classList.remove("cc-otp-box-error"));
            const digits = box.value.replace(/\D/g, "");
            box.value = digits ? digits[0] : "";
            if (digits && idx < boxes.length - 1) {
                boxes[idx + 1].focus();
            }
            if (onChange) onChange();
        });

        box.addEventListener("keydown", (e) => {
            if (e.key === "Backspace" && !box.value && idx > 0) {
                boxes[idx - 1].focus();
            }
        });

        box.addEventListener("paste", (e) => {
            if (idx !== 0) return;
            e.preventDefault();
            const pasted = (e.clipboardData || window.clipboardData)
                .getData("text")
                .replace(/\D/g, "")
                .slice(0, boxes.length);
            boxes.forEach((b, i) => {
                b.value = pasted[i] || "";
            });
            const focusIdx = Math.min(pasted.length, boxes.length - 1);
            boxes[focusIdx].focus();
            if (onChange) onChange();
        });
    });

    return {
        getValue: () => boxes.map((b) => b.value).join(""),
        clear: () => {
            boxes.forEach((b) => {
                b.value = "";
                b.classList.remove("cc-otp-box-error");
            });
            boxes[0]?.focus();
        },
        markError: () => boxes.forEach((b) => b.classList.add("cc-otp-box-error")),
    };
}

export function bindPasswordStrength(inputEl, barEl, textEl, minLength = 8) {
    if (!inputEl || !barEl || !textEl) return;
    inputEl.addEventListener("input", () => {
        const val = inputEl.value;
        barEl.className = "strength-bar";
        barEl.style.width = "";

        if (val.length < minLength) {
            textEl.textContent = `Too short (min ${minLength} chars)`;
            barEl.style.width = val.length ? "18%" : "0%";
            if (val.length) barEl.classList.add("weak");
            return;
        }

        let score = 1;
        if (/[0-9]/.test(val)) score++;
        if (/[A-Z]/.test(val) || /[^A-Za-z0-9]/.test(val)) score++;

        if (score === 1) {
            textEl.textContent = "Weak";
            barEl.classList.add("weak");
        } else if (score === 2) {
            textEl.textContent = "Medium";
            barEl.classList.add("medium");
        } else {
            textEl.textContent = "Strong";
            barEl.classList.add("strong");
        }
    });
}

const LIVE_SYNC_CHANNEL = "campuscare_live_sync";
const LIVE_SYNC_STORAGE_KEY = "campuscare_live_sync_evt";

export function emitLiveSync(topic = "all") {
    const payload = { topic, ts: Date.now(), nonce: Math.random().toString(36).slice(2) };
    try {
        if (typeof BroadcastChannel !== "undefined") {
            const ch = new BroadcastChannel(LIVE_SYNC_CHANNEL);
            ch.postMessage(payload);
            ch.close();
        }
    } catch (_) {
        /* ignore */
    }
    try {
        localStorage.setItem(LIVE_SYNC_STORAGE_KEY, JSON.stringify(payload));
    } catch (_) {
        /* ignore */
    }
}

export function onLiveSync(handler) {
    if (typeof handler !== "function") return () => {};
    let ch = null;
    try {
        if (typeof BroadcastChannel !== "undefined") {
            ch = new BroadcastChannel(LIVE_SYNC_CHANNEL);
            ch.addEventListener("message", (ev) => {
                if (ev?.data) handler(ev.data);
            });
        }
    } catch (_) {
        ch = null;
    }

    const onStorage = (ev) => {
        if (ev.key !== LIVE_SYNC_STORAGE_KEY || !ev.newValue) return;
        try {
            handler(JSON.parse(ev.newValue));
        } catch (_) {
            /* ignore */
        }
    };
    window.addEventListener("storage", onStorage);

    return () => {
        try { ch?.close(); } catch (_) { /* ignore */ }
        window.removeEventListener("storage", onStorage);
    };
}

export async function compressImageFile(file, maxDimension = 1280, quality = 0.82) {
    if (!file || file.size <= 280 * 1024) return file;
    try {
        const objUrl = URL.createObjectURL(file);
        try {
            const img = await new Promise((resolve, reject) => {
                const el = new Image();
                el.onload = () => resolve(el);
                el.onerror = reject;
                el.src = objUrl;
            });
            const srcW = img.naturalWidth || img.width;
            const srcH = img.naturalHeight || img.height;
            if (!srcW || !srcH) return file;

            const scale = Math.min(1, maxDimension / Math.max(srcW, srcH));
            const targetW = Math.max(1, Math.round(srcW * scale));
            const targetH = Math.max(1, Math.round(srcH * scale));

            const canvas = document.createElement("canvas");
            canvas.width = targetW;
            canvas.height = targetH;
            const ctx = canvas.getContext("2d");
            if (!ctx) return file;
            ctx.drawImage(img, 0, 0, targetW, targetH);

            const blob = await new Promise((resolve) =>
                canvas.toBlob((b) => resolve(b), "image/webp", quality)
            );
            if (!blob || blob.size >= file.size) return file;
            const baseName = (file.name || "photo").replace(/\.[^.]+$/, "");
            return new File([blob], `${baseName}.webp`, { type: "image/webp" });
        } finally {
            URL.revokeObjectURL(objUrl);
        }
    } catch (_) {
        return file;
    }
}

/**
 * Render animated skeleton placeholders into a div-based list container.
 * variant: "row" (ticket/queue rows), "alert" (notification cards), "card" (request/budget cards)
 */
export function renderListSkeleton(container, { rows = 4, variant = "row" } = {}) {
    if (!container) return;
    const items = [];
    for (let i = 0; i < rows; i += 1) {
        if (variant === "alert") {
            items.push(
                `<div class="cc-skeleton-alert" aria-hidden="true">`
                + `<span class="cc-skeleton cc-skeleton-circle" style="width:38px;height:38px;"></span>`
                + `<div class="flex-grow-1 d-flex flex-column gap-2">`
                + `<div class="d-flex justify-content-between gap-2">`
                + `<span class="cc-skeleton" style="width:42%;height:14px;"></span>`
                + `<span class="cc-skeleton" style="width:18%;height:12px;"></span>`
                + `</div>`
                + `<span class="cc-skeleton" style="width:62%;height:12px;"></span>`
                + `<span class="cc-skeleton" style="width:84%;height:11px;"></span>`
                + `</div></div>`
            );
        } else if (variant === "card") {
            items.push(
                `<div class="cc-skeleton-card" aria-hidden="true">`
                + `<div class="d-flex justify-content-between align-items-center gap-2 mb-2">`
                + `<span class="cc-skeleton" style="width:32%;height:15px;"></span>`
                + `<span class="cc-skeleton cc-skeleton-pill" style="width:92px;height:22px;"></span>`
                + `</div>`
                + `<span class="cc-skeleton d-block mb-2" style="width:58%;height:13px;"></span>`
                + `<span class="cc-skeleton d-block" style="width:76%;height:11px;"></span>`
                + `</div>`
            );
        } else {
            items.push(
                `<div class="cc-skeleton-row" aria-hidden="true">`
                + `<span class="cc-skeleton" style="width:110px;height:14px;"></span>`
                + `<div class="flex-grow-1 d-flex flex-column gap-2">`
                + `<span class="cc-skeleton" style="width:48%;height:14px;"></span>`
                + `<span class="cc-skeleton" style="width:32%;height:11px;"></span>`
                + `</div>`
                + `<span class="cc-skeleton cc-skeleton-pill" style="width:84px;height:22px;"></span>`
                + `<span class="cc-skeleton d-none d-md-inline-block" style="width:76px;height:12px;"></span>`
                + `</div>`
            );
        }
    }
    container.innerHTML = items.join("");
}

/**
 * Render animated skeleton rows into a <tbody> element.
 */
export function renderTableSkeleton(tbody, { rows = 5, cols = 6 } = {}) {
    if (!tbody) return;
    const widths = ["72%", "85%", "64%", "55%", "70%", "48%", "60%"];
    const html = [];
    for (let r = 0; r < rows; r += 1) {
        const tds = [];
        for (let c = 0; c < cols; c += 1) {
            const w = widths[(r + c) % widths.length];
            tds.push(`<td><span class="cc-skeleton" style="width:${w};height:13px;"></span></td>`);
        }
        html.push(`<tr aria-hidden="true">${tds.join("")}</tr>`);
    }
    tbody.innerHTML = html.join("");
}

/**
 * Display inline shimmer pills inside KPI stat elements before initial fetch completes.
 */
export function renderStatSkeletons(elementIds = []) {
    elementIds.forEach((id) => {
        const el = document.getElementById(id);
        if (el) {
            el.innerHTML = `<span class="cc-skeleton cc-skeleton-stat" aria-hidden="true"></span>`;
        }
    });
}

