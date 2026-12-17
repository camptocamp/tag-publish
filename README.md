# Tag Publish

## Publishing

The main goals of Tag Publish offer the commands to publish the project,
Using a tag, a stabilization branch, a feature branch or a pull request.

When possible it can do a secret-less publishing (privileged in defaults), if it's not possible the login should be done before the publishing.

See the [documentation](https://github.com/camptocamp/c2cciutils/wiki/Publishing).

## Startup

Set the permissions:

```yaml
permissions:
  # To publish Docker images on GHCR, npm packages and Helm charts on OCI registry
  packages: write
  # To publish Python packages using OIDC and for cosign keyless signing
  id-token: write
  # To publish Helm charts (chart-releaser) and send repository dispatch notifications
  contents: write
```

The publishing that relies on the ambient OIDC identity (the PyPI trusted publishing, the PyPI
publish attestations, the Docker image SBOM attestations and the Helm chart keyless signature)
requires the `id-token: write` permission, the missing permission is detected before publishing
anything then the run fails.

### Permissions check

Before publishing anything, Tag Publish verifies the permissions of the job by effectively using
them, then a missing permission is reported on the pull request checks instead of on the failing
publication after the merge:

- `id-token: write`: an ambient OIDC token is requested, when a publication needs the identity
  (Docker SBOM, PyPI, Helm keyless signature, npm provenance).
- `packages: write`: the permissions endpoint of ghcr.io (`/v2/<package>/permissions`) is queried
  with the exchanged registry token, for every Docker image and Helm chart OCI path.
- `contents: write`: a repository dispatch request with a deliberately invalid payload is sent,
  GitHub checks the permission before the parameters, so the request answers 403 without the
  permission and 422 with it, and nothing is ever delivered or enqueued, when a repository dispatch
  or the Helm chart-releaser publishing is configured.

A conclusively missing permission fails the run with a `::error::` annotation, an inconclusive one
(the registry is unreachable, the package is not created yet, the pull request comes from a fork
where GitHub downgrades the token to read-only) is a `::warning::` or `::notice::` that doesn't
block the run. On success a `::notice::` confirms the verification.

Known limits of the dynamic verification: the first publication to a not yet created GHCR package
and the npm packages published on `npm.pkg.github.com` cannot be probed, they will fail at the
publish if the permission is missing.

Install the package in the worklow, with only the extras you need (see
[Extras](#extras) below), to reduce the attack surface during the publishing:

```yaml
- name: Install tag-publish
  run: pip install 'tag-publish[docker,helm]'
```

Do the publishing:

```yaml
- name: Publish
  run: tag-publish
  env:
    GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

## Extras

To reduce the attack surface, the dependencies are split into optional extras, one
per kind of publishing. Only install the extras you actually use: a plain
`pip install tag-publish` installs the core only (`PyYAML`, `security-md`,
`githubkit`) and will fail with an explicit message if you try a publishing whose
extra is missing.

| Extra        | Kind of publishing                | Dependencies                                                                          |
| ------------ | --------------------------------- | ------------------------------------------------------------------------------------- |
| `pypi`       | Python packages to PyPI           | `requests`, `twine`, `id` (OIDC trusted publishing), `pypi-attestations` (provenance) |
| `docker`     | Docker images (dpkg audit, SBOM)  | `debian-inspector`, `applications-download` (syft, cosign)                            |
| `helm`       | Helm charts (GitHub/OCI)          | `applications-download` (chart-releaser, cosign)                                      |
| `new`        | `tag-publish-new` command         | `multi-repo-automation`, `ruamel-yaml`                                                |
| `validation` | `.github/publish.yaml` validation | `jsonschema-validator-new`                                                            |

Notes:

- The Node (npm) publishing needs no extra, it only uses the `npm` CLI.
- The `validation` extra is optional: without it the schema validation of
  `.github/publish.yaml` is skipped with a warning.
- Install several extras at once, e.g. `pip install 'tag-publish[pypi,docker,helm]'`.

## New version

To create a new version you should create a Git tag with the version number.

## New stabilization branch

To create a new minor version you just should run `tag-publish-new --version=<version>`.

This will create the stabilization branch and will create a new pull request to update
the `SECURITY.md` file and the Renovate configuration.

This will also create the tags for the backport.

You are welcome to run `tag-publish-new --help` to see what's it's done.

Note that it didn't create a tag, you should do it manually.

To create a patch version you should just create tag.

## Kind of publishing

This tool can publish on different kind of versions:

- `tag`: Related to a Git tag.
- `default_branch`: Related to the default branch.
- `stabilization_branch`: Related to a stabilization branch (including the default branch).
- `feature_branch`: Related to a feature branch or a pull request.

We can also publish on different kind of versions like `rebuild` by using the `--type` argument.

## SECURITY.md

The `SECURITY.md` file should contain the security policy of the repository, especially the end of
support dates.

For compatibility with [`security.md`](https://github.com/sbrunner/security.md/) it should contain an array
with at least the columns `Version` and `Supported Until`. The `Version` column will contain the concerned
version.
The `Supported Until` will contain the date of end of support `dd/mm/yyyy`.
It can also contain the following sentences:

- `Unsupported`: no longer supported => no audit, no rebuild.
- `Best effort`: the support is ended, it is still rebuilt and audited, but this can be stopped without any notice.
- `To be defined`: not yet released or the date will be set related of another project release date (like for GeoMapFish).

See also [GitHub Documentation](https://docs.github.com/en/github/managing-security-vulnerabilities/adding-a-security-policy-to-your-repository)

## Configuration

The configuration file is `.github/publish.yaml`, the schema is `https://raw.githubusercontent.com/camptocamp/tag-publish/<version>/tag_publish/schema.json`.

### Dry run

Dry run publish: `GITHUB_REF=... tag-publish --dry-run ...`

### Python package to pypi repository

Minimum configuration:

```yaml
pypi:
  packages:
    - {}
```

If the file `~/.pypirc` didn't exists we will do a login using OpenId Connect (OIDC), see:
https://docs.github.com/en/actions/security-for-github-actions/security-hardening-your-deployments/configuring-openid-connect-in-pypi.

By default the package will be published only on tag, if you want to publish on stabilization branch you should add
a `versions` key with the list of versions you want to publish, that can be:
`rebuild` (specified with --type), `tag`, `default_branch`, `stabilization_branch`, `feature_branch`, `pull_request` (for pull request merge: number)

It we have a `setup.py` file, we will be in legacy mode:
When publishing, the version computed from arguments or `GITHUB_REF` is put in environment variable `VERSION`, thus you should use it in `setup.py`, example:

```python
VERSION = os.environ.get("VERSION", "1.0.0")
```

Also we consider that we use `poetry` with [poetry-dynamic-versioning](https://pypi.org/project/poetry-dynamic-versioning/) to manage the version, and [poetry-plugin-tweak-dependencies-version](https://pypi.org/project/poetry-plugin-tweak-dependencies-version/) to manage the dependencies versions.

Example of configuration:

```toml
[tool.poetry-dynamic-versioning]
enable = true
vcs = "git"
pattern = "^(?P<base>\\d+(\\.\\d+)*)"
format-jinja = """
{%- if env.get("VERSION_TYPE") == "default_branch" -%}
{{serialize_pep440(bump_version(base, 1), dev=distance)}}
{%- elif env.get("VERSION_TYPE") == "stabilization_branch" -%}
{{serialize_pep440(bump_version(base, 2), dev=distance)}}
{%- elif distance == 0 -%}
{{serialize_pep440(base)}}
{%- else -%}
{{serialize_pep440(bump_version(base), dev=distance)}}
{%- endif -%}
"""

```

Note that we can access to the environment variables `VERSION`,`VERSION_TYPE`.

Then by default:

- Tag with `1.2.3` => release `1.2.3`
- Commit on feature branch just do a validation
- Commit on `master` branch after the tag 1.3.0 => release `1.4.0.dev1`
- Commit on `1.3` branch after the tag 1.3.0 => release `1.3.1.dev1`

#### Authentication

If the file `~/.pypirc` exists we consider that we ar already logged in also
we will do the login with the `pypi` server with OpenID Connect (OIDC).

The OIDC login is recommended because it didn't needs any additional secrets,
but it need some configuration on pypi in the package,
see the [GitHub Documentation](https://docs.github.com/en/actions/security-for-github-actions/security-hardening-your-deployments/configuring-openid-connect-in-pypi#adding-the-identity-provider-to-pypi).

The required permissions is `id-token: write`.

Without an existing `~/.pypirc` and without a usable OIDC identity the PyPI publishing fails, to not
upload a package with a missing or broken identity. It still works if the credentials are given by
another mean, for example with the `TWINE_PASSWORD` environment variable.

#### Provenance

By default we generate [PEP 740](https://peps.python.org/pep-0740/) publish attestations with
[pypi-attestations](https://pypi.org/project/pypi-attestations/) and upload them with
`twine upload --attestations`, then pypi displays the provenance on the package release page.

The attestations are signed with the ambient OIDC identity of the publishing job, then the
required permission is `id-token: write` and the identity should be the one of the configured
trusted publisher. If the generation fails the publish fails, to not publish without provenance.

This can be disabled with:

```yaml
pypi:
  attestations: false
```

#### Already published versions

The non-tag versions (dev versions of the branches, timestamped versions of the rebuilds)
can collide with files already published on PyPI, especially when a new tag resets the
distance used to compute them, then pypi refuses the upload with a 400 File already exists.
Before uploading, tag-publish checks on PyPI if the versions of the built distributions are
already published (the version of the publication is the branch name for a publication of a
branch, not the version of the built distributions), and if they are, the upload is skipped
and the publication is considered as successful.
This never applies to the publications on a tag, for which the version must be unique.

#### Integration if the package directly in a Docker image

To make it working in the `Dockerfile` you should have in the `poetry` stage:

```Dockerfile
ENV POETRY_DYNAMIC_VERSIONING_BYPASS=dev
RUN poetry export --extras=checks --extras=publish --output=requirements.txt \
    && poetry export --with=dev --output=requirements-dev.txt
```

And in the `run` stage

```Dockerfile
ARG VERSION=dev
RUN --mount=type=cache,target=/root/.cache \
    POETRY_DYNAMIC_VERSIONING_BYPASS=${VERSION} python3 -m pip install --disable-pip-version-check --no-deps --editable=.
```

And in the `Makefile`:

```Makefile
VERSION = $(strip $(shell poetry version --short))

.PHONY: build
build: ## Build the Docker images
    docker build --build-arg=VERSION=$(VERSION) --tag=$(GITHUB_REPOSITORY) .
```

### Docker image to registry

The minimal config is like this:

```yaml
docker:
  images:
    - name: camptocamp/tag-publish
```

If you want to use the GitHub token to be logged in on ghcr you should set `auto_login` to `True`, the
requires the permissions are `packages: write`.

With that the image initially named `camptocamp/tag-publish:latest` will be published on GitHub GHCR and on Docker hub.

The full config is like this:

```yaml
docker:
  github_oidc_login: True
  latest: True
  images:
    - # The base name of the image we want to publish
      name:
  repository:
    <internal_name>:
      # The fqdn name of the server if not Docker hub
      server:
      # List of kinds of versions you want to publish, that can be: rebuild (specified using --type),
      # tag, stabilization_branch, feature_branch, pull_request (for pull request merge: number)
      version:
      # List of tags we want to publish interpreted with `format(version=version)`
      # e.g. if you use `{version}-lite` when you publish the version `1.2.3` the source tag
      # (that should be built by the application build) is `latest-lite`, and it will be published
      # with the tag `1.2.3-lite`.
      tags:
      # If your images are published by different jobs you can separate them in different groups
      # and publish them with `tag-publish --group=<group>`
      group:
      # Publish the SBOM of the image, `True` by default
      sbom:
```

By default, the last line of the `SECURITY.md` file will be published (`docker`) with the tag
`latest`. Set `latest` to `False` to disable it.

#### SBOM attestation

By default (`sbom: True`), once the image is pushed, tag-publish generates a CycloneDX SBOM with
[syft](https://github.com/anchore/syft) from the local image (without downloading it again from the
registry) and attaches it to every published image, referenced by its digest, as a keyless
[cosign](https://github.com/sigstore/cosign) attestation (`cosign attest`) on the registry.

The publishing job requires the `packages: write` permission (to push the image and the
attestation) and the `id-token: write` permission (for the keyless signature), and `applications-download`
is required, so the `docker` extra must be installed: `pip install 'tag-publish[docker]'`.

The SBOM can be verified and retrieved with:

```bash
cosign verify-attestation --type cyclonedx ghcr.io/<owner>/<image>:<version>
```

The transparency log entry is posted to the public Rekor instance, which answers **502 Bad Gateway**
to request bodies above ~24 Mio. The SBOM is embedded in the DSSE envelope with a base64 overhead, so an
image with very many files can exceed this limit. Setting the syft environment variable
`SYFT_FILE_METADATA_SELECTION=none` removes the per-file entries from the SBOM and keeps only the
packages and their relationships, which divides its size by more than two.

#### Use Renovate to trigger a new build instead of the legacy rebuild

If the `ci/dpkg-versions.yaml` or `.github/dpkg-versions.yaml` file is present, the package list will be updated on publishing.

The versions will be updated by [GHCI](https://github.com/camptocamp/github-app-geo-project/) application.

### Node package to npm repository

Minimum configuration:

```yaml
node:
  packages:
    - {}
```

If the repository server is `npm.pkg.github.com` we will do a login using `GITHUB_TOKEN`.

As for PyPI, for the publications that are not on a tag, if the version declared in the
package.json file (the version that npm publishes) is already published on the registry, the
publish is skipped and considered as successful.

To publish on `npm.pkg.github.com` you requires the permissions are `packages: write`, and the `id-token: write` for the provenance.

By default the package will be published only on tag.

### HELM

The minimal config is like this:

```yaml
helm:
  packages:
    - {}
```

This will publish the `helm` charts in the current folder using [chart releaser](https://github.com/helm/chart-releaser).

The artifacts will be attached to a GitHub release, and the `index.yaml` file will be updated in the `gh-pages` branch.

The required permission is `contents: write`.

Create the required `gh-pages` branch:

```bash
git checkout --orphan gh-pages
git reset --hard
git commit --allow-empty -m "Initialize gh-pages branch"
git push origin gh-pages
```

#### Publishing destinations

By default the chart is published on both destinations, this is configurable with `types`:

```yaml
helm:
  packages:
    - {}
  types:
    - oci # Push the chart to an OCI registry, signed with cosign
    - cr # Attach the chart to a GitHub release and update the gh-pages index
```

The `gh-pages` branch and the `contents: write` permission are only required by the `cr` destination.

Removing `cr` is required to enable the GitHub release immutability option on the repository: chart
releaser creates the release and attaches the chart in a second API call, and that second call is
rejected once the release is immutable.

#### OCI registry publishing

By default, the Helm chart is also published to an OCI registry (`ghcr.io/<owner>/<repo>`) and signed with [cosign](https://github.com/sigstore/cosign) using keyless signing.

The chart is pushed to `ghcr.io/<owner>/<repo>/<chart-name>:<version>`, e.g.
`ghcr.io/camptocamp/tag-publish/tag-publish:1.2.2`.

The required permissions are `packages: write` (for pushing to ghcr.io) and `id-token: write` (for cosign keyless signing).

If the first push fails with `403: denied: installation not allowed to Create organization package`,
the `packages: write` permission is missing in the workflow, and the package must be created by a first
push or manually before the `GITHUB_TOKEN` is allowed to write on it.

To customize the OCI publishing:

```yaml
helm:
  packages:
    - folder: charts/my-chart
  oci:
    enabled: true # default: true
    registry: ghcr.io # default: ghcr.io
    sign: true # default: true, keyless signing via cosign
```

To disable OCI publishing, remove `oci` from `types`, or:

```yaml
helm:
  packages:
    - {}
  oci:
    enabled: false
```

## Dispatch

The minimal config is like this:

```yaml
dispatch:
  - {}
```

The required permission is `contents: write`.

The event is sent only when all the publications succeeded, and the `items` list contains only the
artifacts that are effectively published, then the downstream projects never trigger themselves on a
partial publication.

This will create a repository dispatch of type `published` on own repository with the `content` e.g.:

```json
{
  "version": "1.2.3",
  "version_type": "tag",
  "repository": "camptocamp/tag-publish",
  "items": [
    {
      "type": "docker",
      "image": "camptocamp/tag-publish",
      "repository": "ghcr.io",
      "tag": "1.2.3"
    },
    {
      "type": "pypi",
      "path": "."
    },
    {
      "type": "helm",
      "path": "."
    }
  ]
}
```

## Contributing

Install the pre-commit hooks:

```bash
pip install pre-commit
pre-commit install --allow-missing-config
```
