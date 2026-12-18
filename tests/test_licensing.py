from unittest.mock import MagicMock, patch

from app.api.licensing import get_licensing_status
from app.core.version import APP_VERSION


def test_licensing_status_install_commands_and_capabilities():
    db = MagicMock()
    db.query.return_value.count.return_value = 3
    db.query.return_value.filter.return_value.count.return_value = 1

    admin = MagicMock()
    admin.role = "admin"

    with (
        patch("app.api.licensing.panel_settings.current_settings", return_value={"panel_hostname": "node1.example.com"}),
        patch("app.api.licensing.server_network.ipv4_addresses", return_value=["198.51.100.10"]),
        patch("app.api.licensing.server_network.ipv6_addresses", return_value=[]),
    ):
        payload = get_licensing_status(db=db, current_user=admin)

    assert "refs/heads/main/install.sh" in payload["install_command"]
    assert "1.0.7" not in payload["install_command"]
    assert f"refs/tags/v{APP_VERSION}/install.sh" in payload["install_command_pinned"]
    assert f"SPANEL_VERSION=v{APP_VERSION}" in payload["install_command_pinned"]
    assert payload["node_identity"]["panel_version"] == APP_VERSION

    keys = [c["key"] for c in payload["unlocked_capabilities"]]
    assert len(keys) == 8
    assert "ai_mcp_engine" not in keys
    assert "performance_terminal_stack" in keys
