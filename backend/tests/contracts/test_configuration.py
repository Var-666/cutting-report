import pytest

from app.database.business_configuration import (
    BusinessConfigurationRepository,
    ConfigurationRevisionConflict,
)
from app.runtime.configuration import read_verified_snapshot
from app.runtime.configuration_runtime import ConfigurationRuntime
from tests.site import Site


def test_new_mail_settings_publish_together_without_changing_in_flight_delivery(site: Site) -> None:
    config = BusinessConfigurationRepository(site.db, deployment=site.deployment)
    initial = read_verified_snapshot(site.db, site.deployment)
    elapsed = 0
    runtime = ConfigurationRuntime.from_snapshot(site.db, site.deployment, initial, clock=lambda: elapsed)
    try:
        with runtime.operation() as sending:
            saved = config.update({"smtp_host": "relay.invalid", "smtp_port": 2525}, updated_by="admin")
            elapsed += 6
            assert runtime.inspect()[0].revision == initial.revision
            with runtime.operation(fresh=True) as following:
                assert following.revision == saved.revision
                settings = following.automation_settings
                assert (settings.smtp_host, settings.smtp_port) == ("relay.invalid", 2525)
            with runtime.operation() as nested:
                assert nested.revision == sending.revision == initial.revision
                assert nested.automation_settings.smtp_host == initial.settings.smtp_host
                assert nested.automation_settings.smtp_port == initial.settings.smtp_port
    finally:
        runtime.close()


def test_stale_editor_cannot_overwrite_a_newer_mail_configuration(site: Site) -> None:
    config = BusinessConfigurationRepository(site.db, deployment=site.deployment)
    original = config.read()
    saved = config.update({"smtp_host": "new.invalid"}, updated_by="first")
    with pytest.raises(ConfigurationRevisionConflict):
        config.mutate(
            lambda _: {"smtp_host": "old.invalid"}, updated_by="second", expected_revision=original.revision
        )
    current = config.read()
    assert (current.revision, current.configuration.smtp_host, current.updated_by) == (
        saved.revision,
        "new.invalid",
        "first",
    )
