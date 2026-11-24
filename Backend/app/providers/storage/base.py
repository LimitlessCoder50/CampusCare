"""Abstract protocol for object storage providers."""

from typing import Protocol


class StorageProvider(Protocol):
    """Contract implemented by storage adapters (Supabase Storage, S3, local disk)."""

    async def upload_image(
        self,
        *,
        folder: str,
        raw_bytes: bytes,
        original_filename: str | None = None,
    ) -> str:
        """Validate, compress, store image bytes, and return the stored object path."""
        ...

    async def get_signed_url(self, object_path: str | None) -> str | None:
        """Return a time-limited URL for a stored object path, or None if absent."""
        ...

