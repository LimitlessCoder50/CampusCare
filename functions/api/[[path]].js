/**
 * Cloudflare Pages Function — Same-Origin /api/* Reverse Proxy to Render Backend.
 *
 * Keeps CampusCare's Frontend and FastAPI Backend on the same HTTPS origin so
 * HttpOnly, Secure, SameSite=lax refresh cookies work natively in all browsers.
 *
 * Required Cloudflare Pages environment variable:
 *   BACKEND_ORIGIN = https://<your-render-service>.onrender.com
 */

export async function onRequest(context) {
    const { request, env } = context;
    const rawOrigin = String(env.BACKEND_ORIGIN || "").trim().replace(/\/+$/, "");

    if (!rawOrigin) {
        return new Response(
            JSON.stringify({
                detail: "BACKEND_ORIGIN is not configured in Cloudflare Pages environment variables.",
                error: {
                    code: "PROXY_MISCONFIGURED",
                    message: "BACKEND_ORIGIN is not configured.",
                },
            }),
            {
                status: 503,
                headers: { "Content-Type": "application/json" },
            }
        );
    }

    const incomingUrl = new URL(request.url);
    const targetUrl = `${rawOrigin}${incomingUrl.pathname}${incomingUrl.search}`;

    const headers = new Headers(request.headers);
    headers.delete("host");
    headers.set("x-forwarded-proto", "https");
    headers.set("x-forwarded-host", incomingUrl.host);
    const clientIp = request.headers.get("cf-connecting-ip");
    if (clientIp) {
        headers.set("x-forwarded-for", clientIp);
    }

    const hasBody = request.method !== "GET" && request.method !== "HEAD";
    const upstreamResp = await fetch(targetUrl, {
        method: request.method,
        headers,
        body: hasBody ? request.body : undefined,
        redirect: "manual",
    });

    return new Response(upstreamResp.body, {
        status: upstreamResp.status,
        statusText: upstreamResp.statusText,
        headers: upstreamResp.headers,
    });
}
