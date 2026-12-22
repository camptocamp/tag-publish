# Copyright (c) 2024-2026 Camptocamp.  All rights reserved.

"""Test the publishing functions."""

import email.message
import shutil
import subprocess
import sys
import urllib.error
from pathlib import Path
from typing import Self

import pytest

import tag_publish.publish
from tag_publish.publish import (
    check_tag_version,
    dist_versions,
    install_build_requires,
    node,
    pip,
    poetry_interpreter,
    pypi_package_name,
    pypi_version_exists,
    uses_poetry_build,
)


def test_uses_poetry_build_with_poetry_core() -> None:
    assert uses_poetry_build(["poetry-core>=1.0.0", "poetry-dynamic-versioning"])


def test_uses_poetry_build_with_poetry() -> None:
    assert uses_poetry_build(["poetry==2.1.3"])


def test_uses_poetry_build_with_poetry_dynamic_versioning() -> None:
    assert uses_poetry_build(["poetry-dynamic-versioning[plugin]==1.10.1"])


def test_uses_poetry_build_without_poetry() -> None:
    assert not uses_poetry_build(["setuptools>=70.0.0", "wheel"])


def test_uses_poetry_build_with_empty_requires() -> None:
    assert not uses_poetry_build([])


def test_dist_versions_wheel(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "c2c_template-0.0.0-py3-none-any.whl").touch()
    assert dist_versions(tmp_path) == ["0.0.0"]


def test_dist_versions_wheel_and_sdist(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "c2c_template-2.6.1-py3-none-any.whl").touch()
    (dist / "c2c_template-2.6.1.tar.gz").touch()
    assert sorted(dist_versions(tmp_path)) == ["2.6.1", "2.6.1"]


def test_dist_versions_dash_in_name(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "my_package-1.2.3-py3-none-any.whl").touch()
    (dist / "my-package-1.2.3.tar.gz").touch()
    assert sorted(dist_versions(tmp_path)) == ["1.2.3", "1.2.3"]


def test_dist_versions_empty(tmp_path: Path) -> None:
    (tmp_path / "dist").mkdir()
    assert dist_versions(tmp_path) == []


def test_check_tag_version_matching() -> None:
    assert check_tag_version(["2.6.1", "2.6.1"], "2.6.1")


def test_check_tag_version_fallback() -> None:
    assert not check_tag_version(["0.0.0"], "2.6.1")


def test_check_tag_version_no_distribution() -> None:
    assert not check_tag_version([], "2.6.1")


def test_check_tag_version_mixed() -> None:
    assert not check_tag_version(["1.0", "2.0"], "1.0")


def _create_executable(folder: Path, name: str, content: str) -> Path:
    path = folder / name
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)
    return path


def test_poetry_interpreter_direct_shebang(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _create_executable(tmp_path, "poetry", "#!/opt/venv/bin/python3\nimport sys\n")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert poetry_interpreter() == "/opt/venv/bin/python3"


def test_poetry_interpreter_env_shebang(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    python = _create_executable(tmp_path, "python3", "")
    _create_executable(tmp_path, "poetry", "#!/usr/bin/env python3\nimport sys\n")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert poetry_interpreter() == str(python)


def test_poetry_interpreter_without_poetry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert poetry_interpreter() is None


def test_poetry_interpreter_without_shebang(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _create_executable(tmp_path, "poetry", "not a Python script")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert poetry_interpreter() is None


def test_install_build_requires_with_pip(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def fake_run(cmd, *args, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    install_build_requires("/venv/bin/python", ["poetry-core>=1.0.0"])
    assert calls == [
        ["/venv/bin/python", "-c", "import pip"],
        ["/venv/bin/python", "-m", "pip", "install", "poetry-core>=1.0.0"],
    ]


def test_install_build_requires_with_uv(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def fake_run(cmd, *args, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 1 if cmd[-1] == "import pip" else 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/uv" if name == "uv" else None)
    install_build_requires("/venv/bin/python", ["poetry-plugin-tweak-dependencies-version"])
    assert calls == [
        ["/venv/bin/python", "-c", "import pip"],
        [
            "/usr/bin/uv",
            "pip",
            "install",
            "--python",
            "/venv/bin/python",
            "poetry-plugin-tweak-dependencies-version",
        ],
    ]


def test_install_build_requires_without_pip_nor_uv(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(cmd, *args, **kwargs):
        return subprocess.CompletedProcess(cmd, 1 if cmd[-1] == "import pip" else 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError):
        install_build_requires("/venv/bin/python", ["poetry-core>=1.0.0"])


def test_install_build_requires_without_interpreter(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def fake_run(cmd, *args, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    install_build_requires(None, ["setuptools"])
    assert calls == [["pip", "install", "setuptools"]]


def test_pip_passes_attestations_to_twine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "pkg-1.0.0-py3-none-any.whl").touch()
    (dist / "pkg-1.0.0.tar.gz").touch()

    calls: list[list[str]] = []

    def fake_check_call(cmd, *args, **kwargs):
        calls.append([str(arg) for arg in cmd])
        if [str(arg) for arg in cmd[:4]] == [sys.executable, "-m", "pypi_attestations", "sign"]:
            for file_name in cmd[4:]:
                Path(f"{file_name}.publish.attestation").write_text("{}", encoding="utf-8")
        return 0

    monkeypatch.setattr(subprocess, "check_call", fake_check_call)
    monkeypatch.setattr(tag_publish.publish, "pypi_version_exists", lambda name, version: False)

    assert pip(
        {"folder": str(tmp_path), "build_command": ["/bin/true"]}, "1.0.0", "default_branch", True, True
    )

    twine_call = next(cmd for cmd in calls if cmd[0] == "twine")
    assert "--attestations" in twine_call
    uploaded = twine_call[twine_call.index("--disable-progress-bar") + 2 :]
    assert sorted(Path(file).name for file in uploaded) == [
        "pkg-1.0.0-py3-none-any.whl",
        "pkg-1.0.0-py3-none-any.whl.publish.attestation",
        "pkg-1.0.0.tar.gz",
        "pkg-1.0.0.tar.gz.publish.attestation",
    ]


def test_pip_without_attestations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "pkg-1.0.0-py3-none-any.whl").touch()
    (dist / "pkg-1.0.0.tar.gz").touch()

    calls: list[list[str]] = []

    def fake_check_call(cmd, *args, **kwargs):
        calls.append([str(arg) for arg in cmd])
        return 0

    monkeypatch.setattr(subprocess, "check_call", fake_check_call)
    monkeypatch.setattr(tag_publish.publish, "pypi_version_exists", lambda name, version: False)

    assert pip(
        {"folder": str(tmp_path), "build_command": ["/bin/true"]}, "1.0.0", "default_branch", True, False
    )

    assert not any("pypi_attestations" in cmd for cmd in calls)
    twine_call = next(cmd for cmd in calls if cmd[0] == "twine")
    assert "--attestations" not in twine_call
    assert sorted(
        Path(file).name for file in twine_call[twine_call.index("--disable-progress-bar") + 1 :]
    ) == [
        "pkg-1.0.0-py3-none-any.whl",
        "pkg-1.0.0.tar.gz",
    ]


def test_pypi_package_name_from_pyproject(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "my-package"\n', encoding="utf-8")
    assert pypi_package_name(tmp_path) == "my-package"


def test_pypi_package_name_from_poetry_pyproject(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[tool.poetry]\nname = "my_package"\n', encoding="utf-8")
    assert pypi_package_name(tmp_path) == "my_package"


def test_pypi_package_name_from_wheel(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "pkg-1.0.0-py3-none-any.whl").touch()
    assert pypi_package_name(tmp_path) == "pkg"


def test_pypi_package_name_unknown(tmp_path: Path) -> None:
    assert pypi_package_name(tmp_path) is None


class _FakeResponse:
    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_pypi_version_exists_found(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        tag_publish.publish.urllib.request,
        "urlopen",
        lambda url, timeout: _FakeResponse(200),
    )
    assert pypi_version_exists("pkg", "1.0.0")


def test_pypi_version_exists_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(url: str, timeout: float) -> _FakeResponse:
        raise urllib.error.HTTPError(url, 404, "Not Found", email.message.Message(), None)

    monkeypatch.setattr(tag_publish.publish.urllib.request, "urlopen", fake_urlopen)
    assert not pypi_version_exists("pkg", "1.0.0")


def test_pypi_version_exists_network_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(url: str, timeout: float) -> _FakeResponse:
        raise urllib.error.URLError("boom")

    monkeypatch.setattr(tag_publish.publish.urllib.request, "urlopen", fake_urlopen)
    assert not pypi_version_exists("pkg", "1.0.0")


def test_pip_skips_upload_when_version_already_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "pkg-1.0.0.dev2-py3-none-any.whl").touch()
    (dist / "pkg-1.0.0.dev2.tar.gz").touch()

    calls: list[list[str]] = []

    def fake_check_call(cmd, *args, **kwargs):
        calls.append([str(arg) for arg in cmd])
        return 0

    monkeypatch.setattr(subprocess, "check_call", fake_check_call)

    checked: list[tuple[str, str]] = []

    def fake_version_exists(name: str, version: str) -> bool:
        checked.append((name, version))
        return True

    monkeypatch.setattr(tag_publish.publish, "pypi_version_exists", fake_version_exists)

    # The version argument of a branch publication is the branch name, the uploaded files are
    # the built distributions, so the check must be done with the version of the distributions.
    assert pip(
        {"folder": str(tmp_path), "build_command": ["/bin/true"]},
        "master",
        "default_branch",
        True,
        True,
    )
    assert checked == [("pkg", "1.0.0.dev2")]
    assert not any(cmd[0] == "twine" for cmd in calls)
    assert not any("pypi_attestations" in cmd for cmd in calls)


def test_pip_uploads_when_version_not_already_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "pkg-1.0.0.dev2-py3-none-any.whl").touch()
    (dist / "pkg-1.0.0.dev2.tar.gz").touch()

    calls: list[list[str]] = []

    def fake_check_call(cmd, *args, **kwargs):
        calls.append([str(arg) for arg in cmd])
        return 0

    monkeypatch.setattr(subprocess, "check_call", fake_check_call)

    checked: list[tuple[str, str]] = []

    def fake_version_exists(name: str, version: str) -> bool:
        checked.append((name, version))
        return False

    monkeypatch.setattr(tag_publish.publish, "pypi_version_exists", fake_version_exists)

    assert pip(
        {"folder": str(tmp_path), "build_command": ["/bin/true"]},
        "master",
        "default_branch",
        True,
        False,
    )
    assert checked == [("pkg", "1.0.0.dev2")]
    assert any(cmd[0] == "twine" for cmd in calls)


def test_pip_without_built_version_does_not_check_pypi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "dist").mkdir()

    calls: list[list[str]] = []

    def fake_check_call(cmd, *args, **kwargs):
        calls.append([str(arg) for arg in cmd])
        return 0

    monkeypatch.setattr(subprocess, "check_call", fake_check_call)

    def forbidden(name: str, version: str) -> bool:
        raise AssertionError("no version can be checked without built distributions")

    monkeypatch.setattr(tag_publish.publish, "pypi_version_exists", forbidden)

    assert pip(
        {"folder": str(tmp_path), "build_command": ["/bin/true"]}, "master", "default_branch", True, False
    )
    assert any(cmd[0] == "twine" for cmd in calls)


def test_pip_tag_type_never_checks_pypi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "pkg-1.0.0-py3-none-any.whl").touch()
    (dist / "pkg-1.0.0.tar.gz").touch()

    calls: list[list[str]] = []

    def fake_check_call(cmd, *args, **kwargs):
        calls.append([str(arg) for arg in cmd])
        return 0

    monkeypatch.setattr(subprocess, "check_call", fake_check_call)

    def forbidden(name: str, version: str) -> bool:
        raise AssertionError("the check must not be done for a tag")

    monkeypatch.setattr(tag_publish.publish, "pypi_version_exists", forbidden)

    assert pip({"folder": str(tmp_path), "build_command": ["/bin/true"]}, "1.0.0", "tag", True, False)
    assert any(cmd[0] == "twine" for cmd in calls)


def _node_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, view_returncode: int) -> list[list[str]]:
    (tmp_path / "package.json").write_text('{"name": "pkg", "version": "1.0.0"}', encoding="utf-8")
    calls: list[list[str]] = []

    def fake_run(cmd, *args, **kwargs):
        calls.append([str(arg) for arg in cmd])
        if cmd[:2] == ["npm", "view"]:
            return subprocess.CompletedProcess(cmd, view_returncode)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    return calls


def test_node_skips_publish_when_version_already_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _node_calls(tmp_path, monkeypatch, 0)
    assert node(
        {"folder": str(tmp_path)},
        "1.0.0.dev2",
        "default_branch",
        {"host": "registry.npmjs.org"},
        True,
        [],
    )
    # the package.json version is the one published by npm, not the computed one
    assert any(cmd[:3] == ["npm", "view", "pkg@1.0.0"] for cmd in calls)
    assert not any(cmd[:2] == ["npm", "publish"] for cmd in calls)


def test_node_publishes_when_version_not_published(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _node_calls(tmp_path, monkeypatch, 1)
    assert node(
        {"folder": str(tmp_path)},
        "1.0.0.dev2",
        "default_branch",
        {"host": "registry.npmjs.org"},
        True,
        [],
    )
    assert any(cmd[:3] == ["npm", "view", "pkg@1.0.0"] for cmd in calls)
    assert any(cmd[:2] == ["npm", "publish"] for cmd in calls)


def test_node_tag_type_never_checks_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _node_calls(tmp_path, monkeypatch, 0)
    assert node(
        {"folder": str(tmp_path)},
        "1.0.0",
        "tag",
        {"host": "registry.npmjs.org"},
        True,
        [],
    )
    assert not any(cmd[:2] == ["npm", "view"] for cmd in calls)
    assert any(cmd[:2] == ["npm", "publish"] for cmd in calls)
