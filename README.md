# ha-wheels

Run Home Assistant on 32-bit Alpine Linux (`armv7l`, `armv6l`, `i686`) with prebuilt `musllinux` wheels, hosted on GitHub Pages as a PEP 503 package index.

## Using the index

Use `https://retrovive.github.io/ha-wheels/` together with Home Assistant's `musllinux` index so pure-Python and HA-hosted wheels resolve alongside our 32-bit builds:

```sh
pip install \
  --extra-index-url https://retrovive.github.io/ha-wheels/ \
  --extra-index-url https://wheels.home-assistant.io/musllinux-index/ \
  <package>
```

```sh
uv pip install \
  --index-strategy unsafe-best-match \
  --extra-index-url https://retrovive.github.io/ha-wheels/ \
  --extra-index-url https://wheels.home-assistant.io/musllinux-index/ \
  <package>
```

## Running Home Assistant

`Dockerfile.ha` shows how to build a Home Assistant image using these wheels:

```sh
docker buildx build --platform linux/arm/v7 -f Dockerfile.ha --build-arg HA_VERSION=<version> -t homeassistant .
```

You don't have to use Docker. You can follow the same steps from `Dockerfile.ha` directly on Alpine Linux for a regular Home Assistant Core install: install the system packages, then install Home Assistant with `uv` or `pip` pointed at both indexes above.

## Why

Home Assistant dropped official support and prebuilt wheels for 32-bit architectures (`armv7l`, `armv6l`, `i686`). This repo keeps building those wheels so older 32-bit hardware can still run current Home Assistant releases without compiling native packages on the device.

## How the pipeline works

- `check.yml` checks daily for new Home Assistant releases (and also runs on pushes to `Dockerfile`, `patches/`, or `src/`).
- `resolver.yml` fetches Home Assistant's requirements and checks what's already on HA's `musllinux` index and ours, keeping only the native packages that still need a build.
- `build.yml` compiles and repairs those wheels with `auditwheel` in Alpine (`Dockerfile`), then uploads them to the monthly GitHub release.
- `deploy.yml` updates `wheels.json` from the release assets, builds the PEP 503 index, and deploys it to GitHub Pages.
- `smoke-test.yml` builds `Dockerfile.ha` and boots Home Assistant to verify the published wheels actually run.

## Patches

Per-package overrides (source patches, env vars, git URLs, prebuild commands) live in `patches/patches.json`, with patch files next to it in `patches/`. Entries can define a `common` section and optional per-platform sections (`linux/arm/v7`, `linux/arm/v6`, `linux/386`, `linux/arm64`).

## Local development

Tools and dependencies are managed with [mise](https://mise.jdx.dev/):

```sh
mise install
```

Run tests and checks:

```sh
uv run pytest
uv run ruff check src tests
uv run ty check src tests
```

Build a single wheel locally:

```sh
docker buildx build \
  --platform linux/arm64 \
  --target build \
  --build-arg REQUIREMENT_SPECIFIERS="<package>" \
  --output type=local,dest=./build-output \
  .
```

Run workflows locally with `act`:

```sh
mise act:run workflow_dispatch resolver.yml -i '{"ha-version":"<version>","platforms":"linux/arm64"}'
mise act:run workflow_dispatch build.yml -i '{"requirement-specifiers":"<package>","platforms":"linux/arm64"}'
```

## License

The build scripts and configuration in this repository are licensed separately (see `LICENSE`). Prebuilt wheels published in GitHub Releases are compiled from upstream packages and Alpine system libraries and remain under their respective upstream licenses (including GPL/LGPL where applicable, such as `av` and bundled FFmpeg libraries).
