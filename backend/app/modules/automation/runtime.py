from __future__ import annotations

from dataclasses import dataclass

from app.config import Settings
from app.modules.automation.configuration import AutomationConfigurationRequest


HOT_SETTINGS = {
    "AUTOMATION_ENABLED": ("automation_enabled", bool),
    "AUTOMATION_SCAN_SECONDS": ("automation_scan_seconds", float),
    "EMAIL_RETRY_BASE_SECONDS": ("email_retry_base_seconds", int),
    "SMTP_ENABLED": ("smtp_enabled", bool), "SMTP_HOST": ("smtp_host", str),
    "SMTP_PORT": ("smtp_port", int), "SMTP_USERNAME": ("smtp_username", str),
    "SMTP_PASSWORD": ("smtp_password", str), "SMTP_FROM_EMAIL": ("smtp_from_email", str),
    "SMTP_FROM_NAME": ("smtp_from_name", str), "SMTP_USE_TLS": ("smtp_use_tls", bool),
    "SMTP_USE_SSL": ("smtp_use_ssl", bool), "SMTP_TIMEOUT_SECONDS": ("smtp_timeout", float),
}


def validate_automation_settings(settings: Settings) -> None:
    AutomationConfigurationRequest.model_validate({
        ('smtp_timeout_seconds' if name == 'smtp_timeout' else name): getattr(settings, name)
        for name, _ in HOT_SETTINGS.values()
    })


@dataclass(frozen=True, slots=True)
class StaticAutomationSettings:
    """Explicit standalone service settings; no persistence, monitoring or reload."""
    settings: Settings

    def snapshot(self) -> tuple[Settings, int]:
        return self.settings, 0
