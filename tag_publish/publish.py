# Copyright (c) 2024-2026 Camptocamp.  All rights reserved.

"""The publishing functions."""

import datetime as dt
import json
import os
import re
import shutil
import subprocess  # nosec
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from pathlib import Path

import yaml

import tag_publish
import tag_publish.configuration


def uses_poetry_build(build_requires: Sequence[str]) -> bool:
    """
    Check if the package must be built with the Poetry CLI.

    The `poetry-dynamic-versioning` plugin is only loaded by the Poetry CLI, not by the
    poetry-core PEP 517 build backend used by `pip wheel`. If we build with `pip wheel`
    a package using this plugin, the version silently falls back to `0.0.0`.

    Arguments:
        build_requires: The `build-system.requires` from the pyproject.toml file

    """
    re_splitter = re.compile(r"[<>=]+")
    for requirement in build_requires:
        name = re_splitter.split(requirement)[0].split("[", 1)[0]
        if name in ("poetry", "poetry-core", "poetry-dynamic-versioning"):
            return True
    return False


def poetry_interpreter() -> str | None:
    """
    Get the Python interpreter that will be used by the `poetry` command.

    Poetry application plugins (like `poetry-plugin-tweak-dependencies-version`) are
    loaded from the entry points of the environment of the `poetry` executable, so the
    build requirements must be installed in that environment, and not in the one of the
    `pip` command found on the PATH, which can be a completely different Python.

    Returns
    -------
        The path of the interpreter of the `poetry` command, or None if it cannot be found
    """
    poetry_binary = shutil.which("poetry")
    if poetry_binary is None:
        return None
    try:
        with Path(poetry_binary).open(encoding="utf-8", errors="replace") as poetry_file:
            shebang = poetry_file.readline().strip()
    except OSError:
        return None
    if not shebang.startswith("#!"):
        return None
    shebang_args = shebang[2:].split()
    if not shebang_args:
        return None
    if shebang_args[0].endswith("/env"):
        # `#!/usr/bin/env python3`, resolve the interpreter the same way the OS will do
        return shutil.which(shebang_args[-1])
    return shebang_args[0]


def install_build_requires(interpreter: str | None, build_requires: Sequence[str]) -> None:
    """
    Install the build requirements in the environment used to build the package.

    Arguments:
        interpreter: The interpreter of the environment where the build will be done,
            `poetry` interpreter when the package is built with the Poetry CLI, None to use
            the `pip` command of the PATH (the historical behavior)
        build_requires: The `build-system.requires` from the pyproject.toml file
    """
    if interpreter is None:
        subprocess.run(["pip", "install", *build_requires], check=True)
        return

    if subprocess.run([interpreter, "-c", "import pip"], check=False).returncode == 0:
        subprocess.run([interpreter, "-m", "pip", "install", *build_requires], check=True)
        return

    # The venvs created by uv don't embed pip
    uv_binary = shutil.which("uv")
    if uv_binary is None:
        msg = f"No pip in the environment of {interpreter} and no uv on the PATH, cannot install the build requirements"
        raise RuntimeError(msg)
    subprocess.run([uv_binary, "pip", "install", "--python", interpreter, *build_requires], check=True)


def dist_versions(cwd: Path) -> list[str]:
    """
    Get the versions of the built distributions.

    Arguments:
        cwd: The folder containing the `dist` folder

    """
    versions = []
    for wheel in cwd.glob("dist/*.whl"):
        parts = wheel.name[: -len(".whl")].split("-")
        if len(parts) >= 2:
            versions.append(parts[1])
    for archive in cwd.glob("dist/*.tar.gz"):
        name_version = archive.name[: -len(".tar.gz")]
        if "-" in name_version:
            versions.append(name_version.rsplit("-", 1)[1])
    return versions


def check_tag_version(built_versions: Sequence[str], version: str) -> bool:
    """
    Check that all the built distributions have the version of the tag.

    Arguments:
        built_versions: The versions of the built distributions
        version: The version of the tag

    """
    return bool(built_versions) and all(built_version == version for built_version in built_versions)


def pypi_package_name(folder: Path) -> str | None:
    """
    Get the name of a PyPI package.

    The name is read from the pyproject.toml file, with a fallback on the distribution
    file names if the project metadata does not declare it.

    Arguments:
        folder: The folder of the package

    Returns
    -------
        The name of the package, or None if it cannot be determined
    """
    pyproject_file = folder / "pyproject.toml"
    if pyproject_file.exists():
        try:
            with pyproject_file.open("rb") as open_file:
                pyproject = tomllib.load(open_file)
        except tomllib.TOMLDecodeError:
            # An invalid pyproject.toml file would have broken the build before we get here,
            # we ignore it to fall back on the distribution file names.
            pyproject = {}
        name = pyproject.get("project", {}).get("name") or pyproject.get("tool", {}).get("poetry", {}).get(
            "name"
        )
        if isinstance(name, str) and name:
            return name
    for wheel in folder.glob("dist/*.whl"):
        return wheel.name.split("-", 1)[0]
    return None


def pypi_version_exists(name: str, version: str) -> bool:
    """
    Check that a version is already published on PyPI.

    Arguments:
        name: The name of the package
        version: The version to check

    Returns
    -------
        True if the version is already published on PyPI
    """
    url = f"https://pypi.org/pypi/{urllib.parse.quote(name, safe='')}/{urllib.parse.quote(version, safe='')}/json"
    try:
        with urllib.request.urlopen(url, timeout=30) as response:  # nosec  # only our https URL
            return bool(response.status == 200)
    except urllib.error.HTTPError as exception:
        # A 404 is the normal answer for a version that is not published, and any other
        # HTTP error is treated as not published to not block the publication on a PyPI incident.
        if exception.code != 404:
            print(f"Warning: PyPI answered {exception.code} on {url}, assuming the version is not published")
        return False
    except urllib.error.URLError as exception:
        # Do not block the publication on a network error, twine will fail if the upload is really not possible.
        print(f"Warning: cannot check whether {name} {version} is published on PyPI: {exception}")
        return False


def pip(
    package: tag_publish.configuration.PypiPackage,
    version: str,
    version_type: str,
    publish: bool,
    attestations: bool,
) -> bool:
    """
    Publish to pypi.

    Arguments:
        version: The version that will be published
        version_type: Describe the kind of release we do: rebuild (specified using --type), tag,
                    default_branch, stabilization_branch, feature_branch, pull_request (merge, number)
        publish: If False only check the package
        package: The package configuration
        attestations: Generate and upload the PEP 740 publish attestations, to have the provenance on pypi.org

    """
    folder = package.get("folder", tag_publish.configuration.PYPI_PACKAGE_FOLDER_DEFAULT)
    print(f"::group::{'Publishing' if publish else 'Checking'} '{folder}' to pypi")
    sys.stdout.flush()
    sys.stderr.flush()

    try:
        env = {}
        env["VERSION"] = version
        env["VERSION_TYPE"] = version_type

        cwd = Path(folder).resolve()

        dist = cwd / "dist"
        if not dist.exists():
            dist.mkdir()
        if (cwd / "setup.py").exists():
            cmd = ["python3", "./setup.py", "egg_info", "--no-date"]
            cmd += (
                ["--tag-build=dev" + dt.datetime.now(tz=dt.UTC).strftime("%Y%m%d%H%M%S")]
                if version_type in ("default_branch", "stabilization_branch", "rebuild")
                else []
            )
            cmd.append("bdist_wheel")
        else:
            if not dist.exists():
                dist.mkdir()
            cmd = ["pip", "wheel", "--no-deps", "--wheel-dir=dist", "."]
            if (cwd / "pyproject.toml").exists():
                use_poetry = False
                if "build_command" not in package:
                    with (cwd / "pyproject.toml").open("rb") as project_file:
                        pyproject = tomllib.load(project_file)
                    build_requires: list[str] = pyproject.get("build-system", {}).get("requires", [])
                    use_poetry = uses_poetry_build(build_requires)
                    install_build_requires(poetry_interpreter() if use_poetry else None, build_requires)
                if use_poetry:
                    env_bash = " ".join([f"{key}={value}" for key, value in env.items()])
                    print(f"Run in {cwd}: {env_bash} poetry build")
                    sys.stdout.flush()
                    sys.stderr.flush()
                    subprocess.run(["poetry", "build"], cwd=cwd, env={**os.environ, **env}, check=True)
                    cmd = []
        if cmd:
            cmd = package.get("build_command", cmd)
            subprocess.check_call(cmd, cwd=cwd, env=env)
        if version_type == "tag":
            built_versions = dist_versions(cwd)
            if not check_tag_version(built_versions, version):
                print(
                    f"Error: the versions of the built distributions "
                    f"({', '.join(built_versions) if built_versions else 'none'}) "
                    f"do not match the version of the tag ({version}), "
                    f"the version detection of the build is probably broken",
                )
                print("::endgroup::")
                print("::error::The version of the built package does not match the version of the tag")
                return False
        if publish and version_type != "tag":
            # The non-tag versions (dev versions of the branches, timestamped versions of the
            # rebuilds) can collide with already published files, especially when a new tag
            # resets the distance used to compute them, PyPI refuses then the upload with a
            # 400 File already exists, so we just consider the publication as done.
            # The uploaded files are the built distributions, and the version argument of the
            # publication of a branch is the branch name, so we check the versions of the
            # built distributions, not the version argument.
            name = pypi_package_name(cwd)
            built_versions = sorted(set(dist_versions(cwd)))
            if (
                name is not None
                and built_versions
                and all(pypi_version_exists(name, built_version) for built_version in built_versions)
            ):
                print(
                    f"::notice::The version {', '.join(built_versions)} of {name} is already published "
                    f"on PyPI, skipping the upload"
                )
                print("::endgroup::")
                return True
        dists = [*(str(f) for f in cwd.glob("dist/*.whl")), *(str(f) for f in cwd.glob("dist/*.tar.gz"))]
        twine_files = dists
        if publish and attestations:
            # Generate the PEP 740 publish attestations using the ambient OIDC identity,
            # the failures are fatal because we do not want to publish without provenance.
            subprocess.check_call([sys.executable, "-m", "pypi_attestations", "sign", *dists])
            # Twine does not look up the attestation files by itself, they must be given
            # along with the distributions to be uploaded with them.
            twine_files = [
                *dists,
                *(str(f) for f in cwd.glob("dist/*.publish.attestation")),
            ]
        cmd = [
            "twine",
            *(["upload", "--verbose", "--disable-progress-bar"] if publish else ["check"]),
            *(["--attestations"] if publish and attestations else []),
            *twine_files,
        ]
        subprocess.check_call(cmd)
        print("::endgroup::")
    except subprocess.CalledProcessError as exception:
        print(f"Error: {exception}")
        print("::endgroup::")
        print("::error::With error")
        return False
    return True


def node(
    package: tag_publish.configuration.NodePackage,
    version: str,
    version_type: str,
    repo_config: tag_publish.configuration.NodeRepository,
    publish: bool,
    args: list[str],
) -> bool:
    """
    Publish node package to npm.

    Arguments:
        version: The version that will be published
        version_type: Describe the kind of release we do: rebuild (specified using --type), tag,
                    default_branch, stabilization_branch, feature_branch, pull_request (merge, number)
        repo_config: The repository configuration
        publish: If False only check the package
        package: The package configuration
        github: The GitHub helper
        args: The additional arguments to pass to npm publish

    """
    folder = package.get("folder", tag_publish.configuration.PYPI_PACKAGE_FOLDER_DEFAULT)
    print(f"::group::{'Publishing' if publish else 'Checking'} '{folder}' to npm")
    sys.stdout.flush()
    sys.stderr.flush()

    try:
        if version_type == "tag":
            path = Path(folder) / "package.json"
            with path.open(encoding="utf-8") as open_file:
                package_json = json.load(open_file)
            package_json["version"] = version
            with path.open("w", encoding="utf-8") as open_file:
                open_file.write(json.dumps(package_json, indent=2) + "\n")

        cwd = Path(folder).resolve()

        is_github = repo_config["host"] == "npm.pkg.github.com"
        old_npmrc = None
        npmrc_filename = Path("~/.npmrc").expanduser()
        if is_github:
            old_npmrc = None
            if npmrc_filename.exists():
                with npmrc_filename.open(encoding="utf-8") as open_file:
                    old_npmrc = open_file.read()
            with npmrc_filename.open("w", encoding="utf-8") as open_file:
                open_file.write(f"//npm.pkg.github.com/:_authToken={os.environ['GITHUB_TOKEN']}\n")
                open_file.write("always-auth=true\n")

        subprocess.run(["npm", "set", "registry", f"https://{repo_config['host']}"], cwd=cwd, check=True)

        skip = False
        if publish and version_type != "tag":
            # Same as for PyPI, the non-tag versions can collide with versions already published
            # on the registry, npm refusing then the publish with a 403 Bad Request, so we just
            # consider the publication as done.
            # npm publishes the version declared in the package.json file, the computed version
            # being written into that file only for a publication on a tag.
            with (cwd / "package.json").open(encoding="utf-8") as open_file:
                package_json = json.load(open_file)
            package_name = package_json.get("name")
            package_version = package_json.get("version")
            if (
                isinstance(package_name, str)
                and package_name
                and isinstance(package_version, str)
                and package_version
            ):
                check = subprocess.run(
                    ["npm", "view", f"{package_name}@{package_version}", "version", "--silent"],
                    cwd=cwd,
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if check.returncode == 0:
                    print(
                        f"::notice::The version {package_version} of {package_name} is already published "
                        f"on the npm registry, skipping the publish"
                    )
                    skip = True

        # npm 11 checks the registry versions even in dry-run mode, which fails for the non-tag
        # versions that are never published, `--force` skips that check without publishing anything.
        if not skip:
            subprocess.run(
                ["npm", "publish", *([] if publish else ["--dry-run", "--force"]), *args],
                cwd=cwd,
                check=True,
            )

        if is_github:
            if old_npmrc is None:
                npmrc_filename.unlink()
            else:
                with npmrc_filename.open("w", encoding="utf-8") as open_file:
                    open_file.write(old_npmrc)
        print("::endgroup::")
    except subprocess.CalledProcessError as exception:
        print(f"Error: {exception}")
        print("::endgroup::")
        print("::error::With error")
        return False
    return True


def docker(
    config: tag_publish.configuration.DockerRepository,
    docker_config: tag_publish.configuration.Docker,
    name: str,
    image_config: tag_publish.configuration.DockerImage,
    tag_src: str,
    dst_tags: list[str],
    images_full: list[str],
    published: list[tag_publish.PublishedPayload] | None = None,
) -> bool:
    """
    Publish to a Docker registry.

    config is like:
        server: # The server fqdn

    image_config is like:
        name: # The image name

    Arguments:
        config: The publishing config
        docker_config: The Docker part of the publishing configuration
        name: The repository name, just used to print messages
        image_config: The image config
        tag_src: The source tag (usually latest)
        dst_tags: Publish using the provided tags
        images_full: The list of published images (with tag), used to build the dispatch event
        version_type: Describe the kind of release we do: rebuild (specified using --type), tag,
                    default_branch, stabilization_branch, feature_branch, pull_request (merge, number)
        published: The list of published artifacts to be filled

    """
    print(
        f"::group::Publishing {image_config['name']} to the {name} registry "
        f"using the tags {', '.join(dst_tags)}",
    )
    sys.stdout.flush()
    sys.stderr.flush()

    try:
        new_images_full = []
        pending: list[tag_publish.PublishedPayload | None] = []
        if "host" in config:
            for tag in dst_tags:
                subprocess.run(
                    [
                        "docker",
                        "tag",
                        f"{image_config['name']}:{tag_src}",
                        f"{config['host']}/{image_config['name']}:{tag}",
                    ],
                    check=True,
                )
                new_images_full.append(f"{config['host']}/{image_config['name']}:{tag}")
                pending.append(
                    {
                        "type": "docker",
                        "repository": config["host"],
                        "image": image_config["name"],
                        "tag": tag,
                    },
                )
        else:
            for tag in dst_tags:
                if tag_src != tag:
                    subprocess.run(
                        [
                            "docker",
                            "tag",
                            f"{image_config['name']}:{tag_src}",
                            f"{image_config['name']}:{tag}",
                        ],
                        check=True,
                    )
                    pending.append(
                        {
                            "type": "docker",
                            "repository": "docker.io",
                            "image": image_config["name"],
                            "tag": tag,
                        },
                    )
                else:
                    pending.append(None)
                new_images_full.append(f"{image_config['name']}:{tag}")

        images_by_digest = []
        for image, payload in zip(new_images_full, pending, strict=True):
            digest = _docker_push(image, docker_config)
            images_by_digest.append(f"{image.rsplit(':', 1)[0]}@{digest}")
            # The published artifacts are used for the repository dispatch event, then only the
            # images that are effectively pushed should be listed.
            if published is not None and payload is not None:
                published.append(payload)
        images_full += new_images_full

        if image_config.get("sbom", tag_publish.configuration.DOCKER_IMAGE_SBOM_DEFAULT):
            _publish_sbom(images_by_digest, f"{image_config['name']}:{tag_src}")

        print("::endgroup::")
    except subprocess.CalledProcessError as exception:
        print(f"Error: {exception}")
        print("::endgroup::")
        print("::error::With error")
        return False
    return True


def _docker_push(image: str, docker_config: tag_publish.configuration.Docker) -> str:
    """
    Push a Docker image and return the digest of the pushed manifest.

    The registries answer from time to time transient errors on `docker push`, for instance
    `unknown blob` on GHCR when many runners push to the same repository in parallel. The push
    is idempotent, so it is retried a few times with a backoff before being considered failed.

    Arguments:
        image: The image reference to push, host/name:tag
        docker_config: The Docker part of the publishing configuration

    """
    attempts = max(
        1, docker_config.get("push_attempts", tag_publish.configuration.DOCKER_PUSH_ATTEMPTS_DEFAULT)
    )
    backoff = docker_config.get(
        "push_retry_backoff_seconds",
        tag_publish.configuration.DOCKER_PUSH_RETRY_BACKOFF_DEFAULT,
    ) or [0]
    attempt = 0
    while True:
        attempt += 1
        result = subprocess.run(
            ["docker", "push", image],
            check=False,
            capture_output=True,
            text=True,
        )
        # The output is also written on failure, with check=True the raised exception would
        # prevent that and the error message of Docker would be lost
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
        if result.returncode == 0:
            return _extract_digest(result.stdout + result.stderr, f"docker push {image}", "digest")
        if attempt >= attempts:
            raise subprocess.CalledProcessError(
                result.returncode, ["docker", "push", image], result.stdout, result.stderr
            )
        # The index is clamped on the last delay so that no combination of a number of attempts
        # greater than the number of delays can raise an IndexError
        delay = backoff[min(attempt - 1, len(backoff) - 1)]
        print(f"docker push {image} failed on the attempt {attempt} on {attempts}, retrying in {delay} s")
        time.sleep(delay)


def _extract_digest(output: str, source: str, label: str) -> str:
    """
    Extract the first `sha256:...` digest announced by a push command.

    Arguments:
        output: The combined stdout and stderr of the command
        source: A description of the command, used in the error message
        label: The label preceding the digest in the output, `digest` or `Digest`

    """
    match = re.search(rf"{label}: (sha256:[a-f0-9]+)", output)
    if match is None:
        msg = f"Cannot find the pushed digest in the `{source}` output"
        raise RuntimeError(msg)
    return match.group(1)


def _publish_sbom(images: list[str], local_image: str) -> None:
    """
    Publish the SBOM of the pushed images as a keyless cosign attestation.

    The CycloneDX SBOM is generated with syft on the local image, exactly the same
    content as what has just been pushed but without downloading it again from the
    registry, and it is then attached to every published image, referenced by its
    digest, with `cosign attest`.

    Arguments:
        images: The published image references addressed by digest, host/name@sha256:...
        local_image: The source image reference in the local Docker daemon

    """
    tag_publish.download_application("anchore/syft", extra="docker")
    tag_publish.download_application("sigstore/cosign", extra="docker")

    with tempfile.TemporaryDirectory() as folder:
        sbom_filename = Path(folder) / "sbom.cdx.json"
        subprocess.run(
            ["syft", f"docker:{local_image}", f"--output=cyclonedx-json={sbom_filename}"],
            check=True,
        )
        for image in images:
            subprocess.run(
                [
                    "cosign",
                    "attest",
                    f"--predicate={sbom_filename}",
                    "--type=cyclonedx",
                    "--yes",
                    image,
                ],
                check=True,
            )


def helm(
    folder: str,
    version: str,
    owner: str,
    repo: str,
    commit_sha: str,
    token: str,
    oci_config: tag_publish.configuration.HelmOci | None = None,
    publish_types: Sequence[str] | None = None,
) -> bool:
    """
    Publish to pypi.

    Arguments:
        folder: The folder to be published
        version: The version that will be published
        owner: The GitHub repository owner
        repo: The GitHub repository name
        commit_sha: The sha of the current commit
        token: The GitHub token
        oci_config: The OCI registry configuration
        publish_types: The destinations, `cr` and `oci`

    """
    helm_types = publish_types or tag_publish.configuration.HELM_TYPES_DEFAULT
    publish_cr = "cr" in helm_types
    publish_oci = "oci" in helm_types
    print(f"::group::Publishing Helm chart from '{folder}'")
    sys.stdout.flush()
    sys.stderr.flush()

    chart_name = ""
    try:
        chart_path = Path(folder) / "Chart.yaml"
        with chart_path.open(encoding="utf-8") as open_file:
            chart = yaml.load(open_file, Loader=yaml.SafeLoader)
        chart_name = chart.get("name", "")
        chart["version"] = version
        with chart_path.open("w", encoding="utf-8") as open_file:
            yaml.dump(chart, open_file, sort_keys=False)
        for index, dependency in enumerate(chart.get("dependencies", [])):
            if dependency["repository"].startswith("https://"):
                subprocess.run(["helm", "repo", "add", str(index), dependency["repository"]], check=True)

        if subprocess.run(["git", "config", "user.email"], capture_output=True, check=False).returncode != 0:  # pylint: disable=subprocess-run-check
            subprocess.run(["git", "config", "--global", "user.email", "tag-publish@gituhb.com"], check=True)
        if subprocess.run(["git", "config", "user.name"], capture_output=True, check=False).returncode != 0:  # pylint: disable=subprocess-run-check
            subprocess.run(
                ["git", "config", "--global", "user.name", "tag-publish (GitHub Action)"],
                check=True,
            )
        subprocess.run(["cr", "package", folder], check=True)
        if publish_cr:
            subprocess.run(
                [
                    "cr",
                    "upload",
                    f"--owner={owner}",
                    f"--git-repo={repo}",
                    f"--commit={commit_sha}",
                    "--release-name-template={{ .Version }}",
                    "--skip-existing",
                    f"--token={token}",
                ],
                check=True,
            )
            if not Path(".cr-index").exists():
                Path(".cr-index").mkdir()
            subprocess.run(
                [
                    "cr",
                    "index",
                    f"--owner={owner}",
                    f"--git-repo={repo}",
                    f"--charts-repo=https://{owner}.github.io/{repo}",
                    "--push",
                    "--release-name-template={{ .Version }}",
                    f"--token={token}",
                ],
                check=True,
            )
        else:
            print("Skipping the GitHub Releases publishing, `cr` is not in the Helm types")
        print("::endgroup::")

        oci_config = oci_config or {}
        if not publish_oci:
            print("Skipping the OCI publishing, `oci` is not in the Helm types")
        elif oci_config.get("enabled", tag_publish.configuration.HELM_OCI_ENABLED_DEFAULT):
            registry = oci_config.get("registry", tag_publish.configuration.HELM_OCI_REGISTRY_DEFAULT)
            oci_repository = f"{registry}/{owner}/{repo}"
            print(f"::group::Publishing Helm chart '{folder}' to OCI registry {oci_repository}")

            subprocess.run(
                ["helm", "registry", "login", registry, f"--username={owner}", f"--password={token}"],
                check=True,
            )

            chart_archive = f".cr-release-packages/{chart_name}-{version}.tgz"
            if not Path(chart_archive).exists():
                print(f"Error: chart archive {chart_archive} not found")
                print("::endgroup::")
                print("::error::Chart archive not found")
                return False
            push_result = subprocess.run(
                ["helm", "push", chart_archive, f"oci://{oci_repository}"],
                check=False,
                capture_output=True,
                text=True,
            )
            sys.stdout.write(push_result.stdout)
            sys.stderr.write(push_result.stderr)
            # Written before the check so that the output of Helm is not lost when it fails
            push_result.check_returncode()

            if oci_config.get("sign", tag_publish.configuration.HELM_OCI_SIGN_DEFAULT):
                chart_digest = _extract_digest(
                    push_result.stdout + push_result.stderr,
                    "helm push",
                    "Digest",
                )
                chart_reference = f"{oci_repository}/{chart_name}@{chart_digest}"
                print(f"Signing chart with cosign at {chart_reference}")
                tag_publish.download_application("sigstore/cosign")
                subprocess.run(
                    ["cosign", "login", registry, f"--username={owner}", "--password-stdin"],
                    input=f"{token}\n".encode(),
                    check=True,
                )
                subprocess.run(
                    ["cosign", "sign", chart_reference, "--yes"],
                    check=True,
                )

            print("::endgroup::")

    except subprocess.CalledProcessError as exception:
        print(f"Error: {exception}")
        print("::endgroup::")
        print("::error::With error")
        return False
    return True
