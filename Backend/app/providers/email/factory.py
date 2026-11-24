"""Factory for selecting the configured EmailProvider adapter."""

from app.core.config import Settings
from app.providers.email.base import EmailProvider
from app.providers.email.console import ConsoleEmailProvider
from app.providers.email.gmail_smtp import GmailSMTPProvider


def build_email_provider(settings: Settings) -> EmailProvider:
    provider = settings.email_provider.strip().lower()
    if provider == "gmail_smtp":
        return GmailSMTPProvider(settings)
    return ConsoleEmailProvider()

