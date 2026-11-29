# Releasing

How a maintainer prepares and publishes a release of DebugLens Edge. Nothing in
this document happens automatically: no workflow tags, builds for release, or
publishes anything.

## Versions

The packages follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
and share one version number. While the major version is 0, a minor version may
contain breaking changes; the [changelog](../CHANGELOG.md) always lists them.
The contracts have versions of their own (the URL prefix `/api/v1`, the event
contract 1.0, the rule format 1, the capsule format 1), which change only as
[the contracts document](api/contracts.md#versioning-rules) describes.

The version is written in these places; change all of them together:

| Package | Files |
| ------- | ----- |
| SDK `debuglens` | `packages/python-sdk/pyproject.toml`, `packages/python-sdk/src/debuglens/_version.py` |
| API `debuglens-api` | `apps/api/pyproject.toml`, `apps/api/src/debuglens_api/__init__.py` |
| MQTT bridge `debuglens-mqtt-bridge` | `apps/mqtt-bridge/pyproject.toml`, `apps/mqtt-bridge/src/debuglens_mqtt_bridge/__init__.py` |
| Simulator `debuglens-simulator` | `apps/simulator/pyproject.toml`, `apps/simulator/src/debuglens_simulator/__init__.py` |
| Dashboard `@debuglens/dashboard` | `apps/dashboard/package.json` |

Then run `uv lock` and `pnpm install` so that the lockfiles name the new
versions.

## Before a release

1. Every check of the [development guide](development.md) passes locally,
   including the PostgreSQL tests and the end-to-end tests
   (`pnpm test:e2e`), and the full Python test suite on Python 3.11, the
   oldest supported version.
2. Every workflow passes on GitHub for the commit to release: `CI (Python)`,
   `CI (frontend)`, `CI (end-to-end)`, `CI (containers)`, and `Security`.
3. The checks of the [release security review](security/release-review.md)
   are repeated, and the review is updated with their results and dates.
4. `CHANGELOG.md`: the `Unreleased` entries move under the new version with the
   release date, and release notes exist in `docs/releases/`.
5. The commit author's name and e-mail address in the Git history are the ones
   the project wants to publish: every commit carries them.

## Build the packages

```powershell
uv build --package debuglens --out-dir dist/sdk
python scripts/verify_sdk_wheel.py dist/sdk
uv build --package debuglens-api --out-dir dist/api
uv build --package debuglens-mqtt-bridge --out-dir dist/mqtt-bridge
uv build --package debuglens-simulator --out-dir dist/simulator
pnpm build
```

`scripts/verify_sdk_wheel.py` installs the SDK wheel into a clean virtual
environment without network access and imports it. The dashboard's production
build lands in `apps/dashboard/dist`.

## Software bill of materials

Each release ships a CycloneDX SBOM per package, made from the lockfiles. For
the Python packages, `uv export` lists the locked third-party packages and
`cyclonedx-py` turns the list into an SBOM whose root component is the package
(workspace packages, such as the SDK that the API uses, are the roots of their
own SBOMs):

```powershell
uv export --package debuglens-api --no-dev --frozen --format requirements-txt --no-hashes --no-emit-workspace -o dist/requirements-debuglens-api.txt
uvx --from cyclonedx-bom==9.0.0 cyclonedx-py requirements --pyproject apps/api/pyproject.toml --output-format JSON --output-file dist/sbom-debuglens-api.cdx.json dist/requirements-debuglens-api.txt
```

Repeat both commands for `debuglens` (`packages/python-sdk`),
`debuglens-mqtt-bridge` (`apps/mqtt-bridge`), and `debuglens-simulator`
(`apps/simulator`). For the dashboard, pnpm writes the SBOM of its production
dependencies:

```powershell
pnpm sbom --sbom-format cyclonedx --prod --out dist/sbom-dashboard.cdx.json
```

These commands were run while preparing 0.1.0: the API's SBOM lists 16
packages, the MQTT bridge's 8, the SDK and the simulator none besides
themselves (the SDK has no dependencies; the simulator depends on the SDK
only), and the dashboard's 7. `dist/` is ignored by Git.

## Publish

Publishing needs the maintainers' accounts and is done by a maintainer, never
by an automated agent:

1. Push the release commit and wait for every workflow to pass.
2. Tag the commit (`v0.1.0`) and push the tag.
3. Create a GitHub release from the tag with the release notes, and attach the
   packages and SBOMs from `dist/`.
4. Publish the SDK to PyPI, preferably with
   [trusted publishing](https://docs.pypi.org/trusted-publishers/) from a
   workflow that only runs for tags.

0.1.0 has not been tagged, released, or published.
