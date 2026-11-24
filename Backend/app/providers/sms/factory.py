"""Factory for selecting the configured SMSProvider adapter."""

from app.core.config import Settings
from app.providers.sms.base import SMSProvider
from app.providers.sms.iprog import IPRogSMSProvider
from app.providers.sms.mock import MockSMSProvider
from app.providers.sms.philsms import PhilSMSProvider
from app.providers.sms.semaphore import SemaphoreSMSProvider


def build_sms_provider(settings: Settings) -> SMSProvider:
    provider = settings.sms_provider.strip().lower()
    if provider == "semaphore":
        return SemaphoreSMSProvider(settings)
    if provider == "philsms":
        return PhilSMSProvider(settings)
    if provider == "iprog":
        return IPRogSMSProvider(settings)
    return MockSMSProvider()

