"""Factory for building the active StorageProvider."""

from app.core.config import Settings
from app.core.supabase import SupabaseGateway
from app.providers.storage.base import StorageProvider
from app.providers.storage.supabase_storage import SupabaseStorageProvider


def build_storage_provider(settings: Settings, db: SupabaseGateway) -> StorageProvider:
    return SupabaseStorageProvider(settings, db)

