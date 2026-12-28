# syntax=docker/dockerfile:1

ARG \
    ALPINE_VERSION=3.24 \
    PYTHON_VERSION=3.14

FROM python:${PYTHON_VERSION}-alpine${ALPINE_VERSION}

ARG \
    PYTHON_VERSION \
    HA_VERSION="2026.12.3" \
    EXTRA_INDEX_URL="https://retrovive.github.io/ha-wheels/" \
    TARGETARCH \
    TARGETVARIANT \
    QEMU_CPU

ENV PYTHONUNBUFFERED=1

SHELL ["/bin/sh", "-exo", "pipefail", "-c"]

RUN apk add --no-cache \
    bluez bluez-deprecated bluez-libs \
    ca-certificates \
    curl \
    eudev-libs \
    ffmpeg \
    git \
    libpcap \
    libstdc++ \
    libturbojpeg \
    tzdata \
    zlib

COPY --from=ghcr.io/alexxit/go2rtc:1.10.0 /usr/local/bin/go2rtc /bin/go2rtc
RUN go2rtc --version

# Patch ctypes.util.find_library for Alpine/musl (matches home-assistant/docker-base)
RUN curl -fsSL "https://raw.githubusercontent.com/home-assistant/docker-base/master/python/${PYTHON_VERSION}/patches/musl-find_library.patch" \
    | git apply --unsafe-paths --directory="/usr/local/lib/python${PYTHON_VERSION}" -p2 -

WORKDIR /usr/src

RUN git clone --depth 1 --branch "${HA_VERSION}" https://github.com/home-assistant/core homeassistant

RUN <<'EOF'
UV_VERSION=$(awk -F'==' '/^uv==/{print $2}' homeassistant/requirements.txt || true)
TAG="${UV_VERSION:+download/${UV_VERSION}}"
URL="https://github.com/astral-sh/uv/releases/${TAG:-latest/download}"

case "${TARGETARCH}${TARGETVARIANT}" in
    amd64)         UV_TARGET="x86_64-unknown-linux-musl" ;;
    arm64|arm64v8) UV_TARGET="aarch64-unknown-linux-musl" ;;
    armv7)         UV_TARGET="armv7-unknown-linux-musleabihf" ;;
    armv6)         UV_TARGET="arm-unknown-linux-musleabihf" ;;
    386)           UV_TARGET="i686-unknown-linux-musl" ;;
    *)             echo "Unsupported arch: ${TARGETARCH}${TARGETVARIANT}" >&2; exit 1 ;;
esac

curl -LsSf "${URL}/uv-${UV_TARGET}.tar.gz" | tar -xz --strip-components=1 -C /usr/local/bin
EOF

RUN cd homeassistant && python - <<'EOF'
import json
from pathlib import Path

COMPONENTS_PATH = Path("homeassistant/components")
DISABLED_INTEGRATIONS: list[str] = []

def gather_recursive_requirements(
    domain: str, seen: set[str] | None = None
) -> set[str]:
    """Recursively gather requirements from a module."""
    if seen is None:
        seen = set(DISABLED_INTEGRATIONS)

    if domain in seen:
        return set()

    seen.add(domain)

    path = COMPONENTS_PATH / domain / "manifest.json"
    if not path.exists():
        return set()

    integration = json.loads(path.read_text())

    reqs: set[str] = set(integration.get("requirements", []))
    deps: list[str] = integration.get("dependencies", [])
    after_deps: list[str] = integration.get("after_dependencies", [])

    for dep_domain in deps + after_deps:
        if dep_domain not in seen:
            reqs.update(gather_recursive_requirements(dep_domain, seen))
    return reqs


Path("requirements_integrations.txt").write_text("\n".join(
    {
        *gather_recursive_requirements("default_config"),
        *gather_recursive_requirements("google_translate"),
        *gather_recursive_requirements("met"),
        *gather_recursive_requirements("radio_browser"),
        *gather_recursive_requirements("isal"),
    }
) + "\n")
EOF


RUN uv pip install \
        --system \
        --no-cache \
        --no-build \
        --index-strategy unsafe-best-match \
        --extra-index-url ${EXTRA_INDEX_URL} \
        --extra-index-url https://wheels.home-assistant.io/musllinux-index/ \
        -r homeassistant/requirements.txt \
        -r homeassistant/requirements_integrations.txt \
        "homeassistant==${HA_VERSION}"

WORKDIR /config
VOLUME /config

EXPOSE 8123

ENV UV_NO_BUILD=1
ENV PIP_ONLY_BINARY=:all:

CMD ["hass", "--config", "/config"]
