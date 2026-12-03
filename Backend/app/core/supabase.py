"""Async Supabase REST (PostgREST + GoTrue Auth + Storage) gateway built on httpx."""

import asyncio
import hashlib
import logging
import time
from typing import Any
from urllib.parse import quote
import httpx

from app.core.config import Settings
from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
    ExternalServiceError,
    ValidationError,
)
from app.core.security import validate_jwt_token

_db_logger = logging.getLogger("campuscare.supabase")

# Per-event-loop persistent HTTP connection pools, short-TTL token cache, and single-flight coalescing
_HTTP_POOLS: dict[tuple[int, str], httpx.AsyncClient] = {}
_TOKEN_USER_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_TOKEN_INFLIGHT: dict[tuple[int, str, str], asyncio.Future[dict[str, Any]]] = {}
_TOKEN_CACHE_TTL_SECONDS = 30.0
_TOKEN_CACHE_MAX = 512


def _get_shared_client(base_url: str) -> httpx.AsyncClient:
    """Return a keep-alive httpx.AsyncClient bound to the current running event loop."""
    loop = asyncio.get_running_loop()
    key = (id(loop), base_url)
    client = _HTTP_POOLS.get(key)
    if client is None or client.is_closed:
        # Prune dead loop pools occasionally
        if len(_HTTP_POOLS) > 16:
            _HTTP_POOLS.clear()
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(12.0, connect=6.0),
            limits=httpx.Limits(
                max_keepalive_connections=30,
                max_connections=60,
                keepalive_expiry=60.0,
            ),
        )
        _HTTP_POOLS[key] = client
    return client


def warmup_shared_client(base_url: str) -> None:
    """Eagerly initialize the shared httpx.AsyncClient at app startup."""
    cleaned = (base_url or "").rstrip("/")
    if cleaned:
        _get_shared_client(cleaned)


async def close_shared_clients() -> None:
    """Close all shared httpx.AsyncClient pools for the current event loop on shutdown."""
    loop_id = id(asyncio.get_running_loop())
    keys = [k for k in list(_HTTP_POOLS.keys()) if k[0] == loop_id]
    for k in keys:
        client = _HTTP_POOLS.pop(k, None)
        if client is not None and not client.is_closed:
            await client.aclose()


class SupabaseGateway:
    """Thin, swappable adapter over Supabase PostgREST, GoTrue Auth, and Storage."""

    def __init__(self, settings: Settings) -> None:
        self._base_url = settings.supabase_url.rstrip("/")
        self._anon_key = settings.supabase_anon_key
        self._service_key = settings.supabase_service_role_key
        self._jwt_secret = getattr(settings, "supabase_jwt_secret", "")

    def _ensure_configured(self) -> None:
        if not self._base_url or not self._service_key or not self._anon_key:
            raise ExternalServiceError(
                "Supabase credentials are not configured. Set SUPABASE_URL, SUPABASE_ANON_KEY, "
                "and SUPABASE_SERVICE_ROLE_KEY in Backend/.env."
            )

    def _service_headers(self, *, prefer: str | None = None) -> dict[str, str]:
        headers = {
            "apikey": self._service_key,
            "Authorization": f"Bearer {self._service_key}",
            "Content-Type": "application/json",
        }
        if prefer:
            headers["Prefer"] = prefer
        return headers

    def _anon_headers(self, access_token: str | None = None) -> dict[str, str]:
        headers = {
            "apikey": self._anon_key,
            "Content-Type": "application/json",
        }
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str],
        params: dict[str, str] | None = None,
        json_body: Any = None,
    ) -> httpx.Response:
        self._ensure_configured()
        url = f"{self._base_url}{path}"
        client = _get_shared_client(self._base_url)
        can_retry_transport = (
            method.upper() == "GET"
            or path.startswith("/storage/v1/object/sign/")
        )
        for attempt in range(2):
            try:
                return await client.request(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    json=json_body,
                )
            except httpx.HTTPError as exc:
                should_retry = attempt == 0 and (
                    can_retry_transport
                    or isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))
                )
                if should_retry:
                    await asyncio.sleep(0.15)
                    continue
                detail = str(exc).strip() or type(exc).__name__
                raise ExternalServiceError(f"Cannot reach Supabase service: {detail}") from exc

    @staticmethod
    def _extract_error_message(resp: httpx.Response) -> str:
        try:
            data = resp.json()
            if isinstance(data, dict):
                return (
                    data.get("msg")
                    or data.get("message")
                    or data.get("error_description")
                    or data.get("error")
                    or resp.text
                )
        except ValueError:
            pass
        return resp.text or f"HTTP {resp.status_code}"

    # ── PostgREST Database Helpers ──────────────────────────────────────────

    async def select(
        self,
        table: str,
        *,
        columns: str = "*",
        filters: dict[str, str] | None = None,
        order: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {"select": columns}
        if filters:
            params.update(filters)
        if order:
            params["order"] = order
        if limit is not None:
            params["limit"] = str(limit)

        resp = await self._request(
            "GET",
            f"/rest/v1/{table}",
            headers=self._service_headers(),
            params=params,
        )
        if resp.status_code >= 400:
            msg = self._extract_error_message(resp)
            if "invalid input syntax for type uuid" in msg.lower() or "22p02" in msg.lower():
                return []
            _db_logger.error("PostgREST select failed on %s (%d): %s", table, resp.status_code, msg)
            raise ExternalServiceError("Database query could not be completed.")
        return resp.json()

    async def select_one(
        self,
        table: str,
        *,
        columns: str = "*",
        filters: dict[str, str] | None = None,
    ) -> dict[str, Any] | None:
        rows = await self.select(table, columns=columns, filters=filters, limit=1)
        return rows[0] if rows else None

    async def insert(self, table: str, payload: dict[str, Any]) -> dict[str, Any]:
        resp = await self._request(
            "POST",
            f"/rest/v1/{table}",
            headers=self._service_headers(prefer="return=representation"),
            json_body=payload,
        )
        if resp.status_code == 409:
            raise ConflictError(self._extract_error_message(resp))
        if resp.status_code >= 400:
            msg = self._extract_error_message(resp)
            if "duplicate key" in msg.lower() or "23505" in msg:
                raise ConflictError(msg)
            if "foreign key" in msg.lower() or "23503" in msg:
                raise ValidationError(
                    "Referenced record does not exist or is invalid.",
                    code="INVALID_REFERENCE",
                )
            raise ExternalServiceError(f"Database insert failed on {table}: {msg}")
        rows = resp.json()
        return rows[0] if isinstance(rows, list) and rows else rows

    async def insert_many(self, table: str, payloads: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not payloads:
            return []
        resp = await self._request(
            "POST",
            f"/rest/v1/{table}",
            headers=self._service_headers(prefer="return=representation"),
            json_body=payloads,
        )
        if resp.status_code >= 400:
            raise ExternalServiceError(
                f"Database bulk insert failed on {table}: {self._extract_error_message(resp)}"
            )
        return resp.json()

    async def upsert(
        self,
        table: str,
        payload: dict[str, Any],
        *,
        on_conflict: str,
    ) -> dict[str, Any]:
        resp = await self._request(
            "POST",
            f"/rest/v1/{table}",
            headers=self._service_headers(
                prefer="resolution=merge-duplicates,return=representation"
            ),
            params={"on_conflict": on_conflict},
            json_body=payload,
        )
        if resp.status_code >= 400:
            raise ExternalServiceError(
                f"Database upsert failed on {table}: {self._extract_error_message(resp)}"
            )
        rows = resp.json()
        return rows[0] if isinstance(rows, list) and rows else rows

    async def update(
        self,
        table: str,
        *,
        filters: dict[str, str],
        payload: dict[str, Any],
    ) -> list[dict[str, Any]]:
        resp = await self._request(
            "PATCH",
            f"/rest/v1/{table}",
            headers=self._service_headers(prefer="return=representation"),
            params=filters,
            json_body=payload,
        )
        if resp.status_code == 409:
            raise ConflictError(self._extract_error_message(resp))
        if resp.status_code >= 400:
            msg = self._extract_error_message(resp)
            if "duplicate key" in msg.lower() or "23505" in msg:
                raise ConflictError(msg)
            if "foreign key" in msg.lower() or "23503" in msg:
                raise ValidationError(
                    "Referenced record does not exist or is invalid.",
                    code="INVALID_REFERENCE",
                )
            raise ExternalServiceError(f"Database update failed on {table}: {msg}")
        return resp.json()

    async def delete(self, table: str, *, filters: dict[str, str]) -> None:
        resp = await self._request(
            "DELETE",
            f"/rest/v1/{table}",
            headers=self._service_headers(),
            params=filters,
        )
        if resp.status_code >= 400:
            raise ExternalServiceError(
                f"Database delete failed on {table}: {self._extract_error_message(resp)}"
            )

    # ── GoTrue Auth Helpers ─────────────────────────────────────────────────

    async def sign_in_with_password(self, email: str, password: str) -> dict[str, Any]:
        resp = await self._request(
            "POST",
            "/auth/v1/token",
            headers=self._anon_headers(),
            params={"grant_type": "password"},
            json_body={"email": email, "password": password},
        )
        if resp.status_code in (400, 401):
            raise AuthenticationError("Incorrect email or password.")
        if resp.status_code == 429:
            raise AuthenticationError("Too many login attempts. Please wait a moment.", status_code=429)
        if resp.status_code >= 400:
            raise ExternalServiceError(
                f"Auth sign-in failed: {self._extract_error_message(resp)}"
            )
        return resp.json()

    async def refresh_session(self, refresh_token: str) -> dict[str, Any]:
        resp = await self._request(
            "POST",
            "/auth/v1/token",
            headers=self._anon_headers(),
            params={"grant_type": "refresh_token"},
            json_body={"refresh_token": refresh_token},
        )
        if resp.status_code >= 400:
            raise AuthenticationError("Session expired. Please sign in again.")
        return resp.json()

    async def get_user_from_token(self, access_token: str) -> dict[str, Any]:
        jwt_exp = validate_jwt_token(
            access_token,
            jwt_secret=self._jwt_secret,
            require_jwt_shape=True,
        )
        token_hash = hashlib.sha256(access_token.encode("utf-8")).hexdigest()
        cache_key = (self._base_url, token_hash)
        now = time.monotonic()
        cached = _TOKEN_USER_CACHE.get(cache_key)
        if cached and cached[0] > now:
            return dict(cached[1])

        loop = asyncio.get_running_loop()
        inflight_key = (id(loop), self._base_url, token_hash)
        existing_fut = _TOKEN_INFLIGHT.get(inflight_key)
        if existing_fut is not None:
            return dict(await existing_fut)

        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        _TOKEN_INFLIGHT[inflight_key] = fut
        try:
            resp = await self._request(
                "GET",
                "/auth/v1/user",
                headers=self._anon_headers(access_token=access_token),
            )
            if resp.status_code in (401, 403):
                _TOKEN_USER_CACHE.pop(cache_key, None)
                raise AuthenticationError("Session expired or invalid token.")
            if resp.status_code >= 400:
                raise ExternalServiceError(
                    f"Token verification failed: {self._extract_error_message(resp)}"
                )
            user_data = resp.json()
            if len(_TOKEN_USER_CACHE) >= _TOKEN_CACHE_MAX:
                _TOKEN_USER_CACHE.clear()
            ttl = _TOKEN_CACHE_TTL_SECONDS
            if jwt_exp is not None:
                ttl = min(ttl, max(0.0, jwt_exp - time.time()))
            _TOKEN_USER_CACHE[cache_key] = (time.monotonic() + ttl, user_data)
            if not fut.done():
                fut.set_result(user_data)
            return dict(user_data)
        except BaseException as exc:
            if not fut.done():
                fut.set_exception(exc)
            raise
        finally:
            _TOKEN_INFLIGHT.pop(inflight_key, None)

    async def admin_create_user(
        self,
        *,
        email: str,
        password: str,
        user_metadata: dict[str, Any] | None = None,
        email_confirm: bool = True,
    ) -> dict[str, Any]:
        resp = await self._request(
            "POST",
            "/auth/v1/admin/users",
            headers=self._service_headers(),
            json_body={
                "email": email,
                "password": password,
                "email_confirm": email_confirm,
                "user_metadata": user_metadata or {},
            },
        )
        if resp.status_code == 422 or "already" in resp.text.lower():
            raise ConflictError("A user with this email address is already registered.")
        if resp.status_code >= 400:
            raise ExternalServiceError(
                f"Failed to create auth account: {self._extract_error_message(resp)}"
            )
        return resp.json()

    async def admin_update_password(self, user_id: str, new_password: str) -> dict[str, Any]:
        resp = await self._request(
            "PUT",
            f"/auth/v1/admin/users/{quote(user_id, safe='')}",
            headers=self._service_headers(),
            json_body={"password": new_password},
        )
        if resp.status_code >= 400:
            raise ExternalServiceError(
                f"Failed to update password: {self._extract_error_message(resp)}"
            )
        return resp.json()

    async def admin_delete_user(self, user_id: str) -> None:
        resp = await self._request(
            "DELETE",
            f"/auth/v1/admin/users/{quote(user_id, safe='')}",
            headers=self._service_headers(),
        )
        if resp.status_code >= 400:
            raise ExternalServiceError(
                f"Failed to rollback auth account: {self._extract_error_message(resp)}"
            )

    async def sign_out(self, access_token: str) -> None:
        token_hash = hashlib.sha256(access_token.encode("utf-8")).hexdigest()
        _TOKEN_USER_CACHE.pop((self._base_url, token_hash), None)
        await self._request(
            "POST",
            "/auth/v1/logout",
            headers=self._anon_headers(access_token=access_token),
        )

    # ── Storage REST Helpers ────────────────────────────────────────────────

    async def storage_upload(
        self,
        bucket: str,
        object_path: str,
        content: bytes,
        content_type: str,
    ) -> str:
        self._ensure_configured()
        safe_bucket = quote(bucket, safe="")
        safe_path = quote(object_path.lstrip("/"), safe="/")
        url = f"{self._base_url}/storage/v1/object/{safe_bucket}/{safe_path}"
        headers = {
            "apikey": self._service_key,
            "Authorization": f"Bearer {self._service_key}",
            "Content-Type": content_type,
            "x-upsert": "true",
        }
        client = _get_shared_client(self._base_url)
        try:
            resp = await client.post(url, headers=headers, content=content, timeout=20.0)
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"Cannot upload file to Supabase Storage: {exc}") from exc

        if resp.status_code >= 400:
            raise ExternalServiceError(
                f"Storage upload failed: {self._extract_error_message(resp)}"
            )
        return object_path

    async def storage_create_signed_url(
        self,
        bucket: str,
        object_path: str,
        expires_in: int = 3600,
    ) -> str:
        self._ensure_configured()
        safe_bucket = quote(bucket, safe="")
        safe_path = quote(object_path.lstrip("/"), safe="/")
        resp = await self._request(
            "POST",
            f"/storage/v1/object/sign/{safe_bucket}/{safe_path}",
            headers=self._service_headers(),
            json_body={"expiresIn": int(expires_in)},
        )
        if resp.status_code >= 400:
            raise ExternalServiceError(
                f"Failed to generate signed media URL: {self._extract_error_message(resp)}"
            )
        data = resp.json()
        signed_path = str(data.get("signedURL") or data.get("signedUrl") or "").strip()
        if not signed_path:
            raise ExternalServiceError("Storage signed URL response was empty.")
        if signed_path.startswith("http"):
            return signed_path
        if signed_path.startswith("/storage/v1"):
            return f"{self._base_url}{signed_path}"
        if not signed_path.startswith("/"):
            signed_path = f"/{signed_path}"
        return f"{self._base_url}/storage/v1{signed_path}"

