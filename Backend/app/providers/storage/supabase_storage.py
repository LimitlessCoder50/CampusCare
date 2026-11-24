"""Supabase Storage adapter with Pillow image validation & compression."""

import asyncio
import time
import uuid
from app.core.config import Settings
from app.core.supabase import SupabaseGateway
from app.providers.storage.image_processor import validate_and_compress_image

# In-memory signed URL cache (avoid re-signing the same object path every page load)
_SIGNED_URL_CACHE: dict[tuple[str, str, str], tuple[float, str]] = {}
_SIGNED_URL_CACHE_MAX = 1024


class SupabaseStorageProvider:
    """Stores compressed ticket photos in a private Supabase Storage bucket."""

    def __init__(self, settings: Settings, db: SupabaseGateway) -> None:
        self._bucket = settings.storage_bucket
        self._max_bytes = settings.max_upload_size_mb * 1024 * 1024
        self._signed_ttl = settings.signed_url_expiry_seconds
        self._db = db

    async def upload_image(
        self,
        *,
        folder: str,
        raw_bytes: bytes,
        original_filename: str | None = None,
    ) -> str:
        compressed, content_type, ext = await asyncio.to_thread(
            validate_and_compress_image,
            raw_bytes,
            max_bytes=self._max_bytes,
        )
        clean_folder = folder.strip("/")
        object_path = f"{clean_folder}/{uuid.uuid4().hex}{ext}" if clean_folder else f"{uuid.uuid4().hex}{ext}"
        return await self._db.storage_upload(
            self._bucket,
            object_path,
            compressed,
            content_type,
        )

    async def get_signed_url(self, object_path: str | None) -> str | None:
        if not object_path:
            return None
        if object_path.startswith("http://") or object_path.startswith("https://"):
            return object_path

        use_cache = type(self._db) is SupabaseGateway
        cache_key = (getattr(self._db, "_base_url", ""), self._bucket, object_path)
        now = time.monotonic()
        if use_cache:
            cached = _SIGNED_URL_CACHE.get(cache_key)
            if cached and cached[0] > now:
                return cached[1]

        signed_url = await self._db.storage_create_signed_url(
            self._bucket,
            object_path,
            expires_in=self._signed_ttl,
        )
        if use_cache and signed_url:
            if len(_SIGNED_URL_CACHE) >= _SIGNED_URL_CACHE_MAX:
                _SIGNED_URL_CACHE.clear()
            cache_ttl = max(60, self._signed_ttl - 600)
            _SIGNED_URL_CACHE[cache_key] = (now + cache_ttl, signed_url)
        return signed_url

