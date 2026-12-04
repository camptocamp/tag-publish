"""Test the publishing functions."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tag_publish.publish import (
    check_tag_version,
    dist_versions,
    install_build_requires,
    pip,
    poetry_interpreter,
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
