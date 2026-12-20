# Copyright (c) 2024-2026 Camptocamp.  All rights reserved.

"""Test the ambient OIDC identity requirements."""

from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

import tag_publish
import tag_publish.publish
from tag_publish.cli import _handle_pypi_publish, _oidc_required_features
from tag_publish.lib import oidc

if TYPE_CHECKING:
    from tag_publish.configuration import Configuration


def test_pypi_login_without_the_permission(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", raising=False)

    assert not oidc.pypi_login()
    assert "id-token: write" in capsys.readouterr().out


def test_pypi_login_with_an_existing_pypirc(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", raising=False)
    (tmp_path / ".pypirc").write_text("[pypi]\n", encoding="utf-8")

    assert oidc.pypi_login()


def test_pypi_login_on_token_exchange_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "ambient-token")

    def failing_get_token(_hostname: str) -> str:
        msg = "invalid-publisher"
        raise oidc._OidcError(msg)

    monkeypatch.setattr(oidc, "_get_token", failing_get_token)

    assert not oidc.pypi_login()
    assert not (tmp_path / ".pypirc").exists()


def test_require_oidc_identity(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", raising=False)

    assert tag_publish.require_oidc_identity([])
    assert not tag_publish.require_oidc_identity(["The Docker image SBOM attestation"])
    assert "id-token: write" in capsys.readouterr().out

    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "ambient-token")
    assert tag_publish.require_oidc_identity(["The Docker image SBOM attestation"])


def test_oidc_required_features_docker_sbom() -> None:
    config = cast("Configuration", {"docker": {"images": [{"name": "camptocamp/example"}]}})
    assert _oidc_required_features(config, "default", "tag") == ["The Docker image SBOM attestation"]
    assert _oidc_required_features(config, "other", "tag") == []

    config = cast("Configuration", {"docker": {"images": [{"name": "camptocamp/example", "sbom": False}]}})
    assert _oidc_required_features(config, "default", "tag") == []


def test_oidc_required_features_helm_sign() -> None:
    config = cast("Configuration", {"helm": {"packages": [{"folder": "chart"}]}})
    assert _oidc_required_features(config, "default", "tag") == ["The Helm chart keyless signature"]
    assert _oidc_required_features(config, "default", "default_branch") == []

    config = cast("Configuration", {"helm": {"packages": [{"folder": "chart"}], "oci": {"sign": False}}})
    assert _oidc_required_features(config, "default", "tag") == []


def test_pypi_publish_refused_without_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    def failing_login() -> bool:
        return False

    monkeypatch.setattr(oidc, "pypi_login", failing_login)
    monkeypatch.delenv("TWINE_PASSWORD", raising=False)

    calls: list[str] = []
    monkeypatch.setattr(tag_publish.publish, "pip", lambda *_args: calls.append("pip") or True)

    published: list[tag_publish.PublishedPayload] = []
    config = cast("Configuration", {"pypi": {"packages": [{}], "versions_type": ["tag"]}})
    assert not _handle_pypi_publish("default", False, config, "1.2.3", "tag", published)
    assert calls == []
    assert published == []


def test_pypi_publish_allowed_with_a_supplied_password(monkeypatch: pytest.MonkeyPatch) -> None:
    def failing_login() -> bool:
        return False

    monkeypatch.setattr(oidc, "pypi_login", failing_login)
    monkeypatch.setenv("TWINE_PASSWORD", "pypi-token")

    calls: list[str] = []
    monkeypatch.setattr(tag_publish.publish, "pip", lambda *_args: calls.append("pip") or True)

    config = cast("Configuration", {"pypi": {"packages": [{}], "versions_type": ["tag"]}})
    assert _handle_pypi_publish("default", False, config, "1.2.3", "tag", [])
    assert calls == ["pip"]
