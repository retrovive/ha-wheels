# syntax=docker/dockerfile:1

ARG \
	ALPINE_VERSION=3.24 \
	PYTHON_VERSION=3.14

ARG \
	BUILDPLATFORM \
	TARGETPLATFORM \
	TARGETARCH \
	TARGETVARIANT \
	QEMU_CPU

ARG CROSS_COMPILE=0

FROM python:${PYTHON_VERSION}-alpine${ALPINE_VERSION} AS base-0

ARG \
	TARGETARCH \
	TARGETVARIANT \
	QEMU_CPU

RUN <<EOF
cat <<SCRIPT > /usr/local/bin/arch-exec
#!/bin/sh
set -e

run32() {
	linux32 true 2>/dev/null && exec linux32 "\$@"
	exec "\$@"
}

case "${TARGETARCH}${TARGETVARIANT}" in
	armv7) 	export _PYTHON_HOST_PLATFORM="linux-armv7l"; run32 "\$@" ;;
	armv6)	export _PYTHON_HOST_PLATFORM="linux-armv6l" QEMU_CPU=arm1176; run32 "\$@" ;;
	386)	export _PYTHON_HOST_PLATFORM="linux-i686"; run32 "\$@" ;;
	*)	 	exec "\$@" ;;
esac

SCRIPT
chmod +x /usr/local/bin/arch-exec
EOF
SHELL ["/usr/local/bin/arch-exec", "/bin/sh", "-exo", "pipefail", "-c"]
FROM --platform=$BUILDPLATFORM python:${PYTHON_VERSION}-alpine${ALPINE_VERSION} AS base-1
ARG \
	CROSS_COMPILE

SHELL ["/bin/sh", "-exo", "pipefail", "-c"]
FROM base-${CROSS_COMPILE} AS base

ARG \
	TARGETPLATFORM \
	TARGETARCH \
	TARGETVARIANT

ARG UV_VERSION=""

ARG PIP_EXTRA_INDEX_URL \
	UV_EXTRA_INDEX_URL

# https://github.com/astral-sh/python-build-standalone/issues/229
ENV UV_NO_MANAGED_PYTHON=true
ENV UV_PYTHON_DOWNLOADS=never
ENV UV_PYTHON=/usr/local/bin/python
# Ensure installed tools can be executed out of the box
ENV UV_TOOL_BIN_DIR=/usr/local/bin

# Keeps Python from buffering stdout and stderr to avoid situations where
# the application crashes without emitting any logs due to buffering.
ENV PYTHONUNBUFFERED=1
# Enable bytecode compilation
ENV UV_COMPILE_BYTECODE=1
# Copy from the cache instead of linking since it's a mounted volume
ENV UV_LINK_MODE=copy
# Omit development dependencies
ENV UV_NO_DEV=1

RUN --mount=type=cache,target=/var/cache/apk \
	apk add -U \
	git patch ca-certificates curl bash coreutils \
	# auditwheel
	patchelf

RUN curl -LsSf https://astral.sh/uv/${UV_VERSION}/install.sh | sh

ENV PATH="/root/.local/bin:$PATH"

WORKDIR /app

RUN --mount=type=cache,target=/root/.cache/uv \
	--mount=type=cache,target=/root/.cache/pip \
	--mount=type=bind,source=uv.lock,target=uv.lock \
	--mount=type=bind,source=pyproject.toml,target=pyproject.toml \
	uv venv --system-site-packages && \
	uv sync --frozen --no-install-project --no-install-package auditwheel --no-sources-package auditwheel

FROM base AS resolver-run

WORKDIR /app
COPY . /app
RUN --mount=type=cache,target=/root/.cache/uv \
	--mount=type=cache,target=/root/.cache/pip \
	uv sync --frozen --no-install-package auditwheel --no-sources-package auditwheel

ARG \
	HA_VERSION \
	REFERENCE_WHEELS_URL=https://wheels.home-assistant.io/musllinux/ \
	CACHED_WHEELS_URL

ARG REQUIREMENTS_FILE=requirements.txt

RUN --mount=type=cache,target=/root/.cache/uv \
	--mount=type=cache,target=/root/.cache/pip \
	uv run --no-sync resolver -o /app/out/${REQUIREMENTS_FILE} --ha-version=${HA_VERSION} --reference-wheels-url=${REFERENCE_WHEELS_URL} --cached-wheels-url=${CACHED_WHEELS_URL}

FROM scratch AS resolver

ARG REQUIREMENTS_FILE=requirements.txt
COPY --from=resolver-run /app/out/${REQUIREMENTS_FILE} /${REQUIREMENTS_FILE}

FROM base AS builder

RUN --mount=type=cache,target=/var/cache/apk \
	apk add -U \
	build-base cmake linux-headers pkgconf \
	autoconf automake ninja cargo \
	python3-dev cython libffi-dev \
	xz-dev bzip2-dev \
	# cryptography
	openssl-dev openssl-libs-static \
	# pillow, aiokafka
	zlib-dev \
	# av
	ffmpeg-dev \
	# pyyaml
	yaml-dev \
	# lxml
	libxml2-dev libxslt-dev \
	# scipy, numpy, pandas
	gfortran openblas-dev lapack-dev \
	# pillow
	freetype-dev fribidi-dev lcms2-dev libimagequant-dev libjpeg-turbo-dev \
	libpng-dev libwebp-dev libxcb-dev openjpeg-dev tiff-dev

RUN --mount=type=cache,target=/var/cache/apk <<EOF
if [ "${CROSS_COMPILE}" = "1" ]; then
    apk add -U \
    rustup zig cargo-zigbuild 
fi
EOF

RUN <<EOF
if [ "${CROSS_COMPILE}" = "1" ]; then
	rustup-init -y \
			--default-toolchain stable \
			&& . "$HOME/.cargo/env" \
			&& rustc --version \
			&& cargo --version
fi
EOF

RUN --mount=type=cache,target=/root/.cache/uv \
	--mount=type=cache,target=/root/.cache/pip \
	uv pip install --system Cython setuptools setuptools-rust mypy

RUN --mount=type=cache,target=/root/.cache/uv \
	--mount=type=cache,target=/root/.cache/pip \
	--mount=type=bind,source=uv.lock,target=uv.lock \
	--mount=type=bind,source=pyproject.toml,target=pyproject.toml \
	--mount=type=bind,source=patches,target=patches \
	--mount=type=bind,source=src/ha_wheels/patch_package.py,target=src/ha_wheels/patch_package.py \
	--mount=type=bind,source=src/ha_wheels/utils.py,target=src/ha_wheels/utils.py \
	uv run --no-project .venv/bin/python -m src.ha_wheels.patch_package auditwheel==6.8.2 && \
	if [ "${CROSS_COMPILE}" = "1" ]; then \
		uv run --no-project .venv/bin/python -m src.ha_wheels.patch_package maturin==1.16.0; \
	fi

ENV MATURIN_PATCHED_DIR="/app/.venv/lib/patched-packages/maturin"
RUN --mount=type=cache,target=/root/.cache \
	--mount=type=cache,target=/root/.cargo/registry \
	--mount=type=cache,target=/root/.cargo/git \
	--mount=type=cache,target=${MATURIN_PATCHED_DIR}/target \
	if [ "${CROSS_COMPILE}" = "1" ]; then \
		uv pip install --system "maturin @ file://${MATURIN_PATCHED_DIR}"; \
	fi

ENV WHEEL_PLATFORM_PREFIX="musllinux_1_2"
ENV REQUIRE_CYTHON=1
RUN <<EOF
if [ "${CROSS_COMPILE}" = "1" ]; then
	. "$HOME/.cargo/env"
	case "${TARGETARCH}${TARGETVARIANT}" in
		armv7)
			ZIG_ARGS="-target arm-linux-musleabihf -mcpu=generic+v7a"
			RUST_TARGET="armv7-unknown-linux-musleabihf"
			;;
		armv6)
			ZIG_ARGS="-target arm-linux-musleabihf -mcpu=arm1176jzf_s"
			RUST_TARGET="arm-unknown-linux-musleabihf"
			;;
		386)
			ZIG_ARGS="-target x86-linux-musl"
			RUST_TARGET="i686-unknown-linux-musl"
			;;
		*)
			ZIG_ARGS="-target $(uname-m)-linux-musl"
			RUST_TARGET=$(rustc -vV | awk '/^host:/ {print $2}' | sed 's/-alpine-/-unknown-/')
			;;
	esac

    printf '#!/bin/sh\nexec cargo-zigbuild zig cc -- %s "$@"\n' "${ZIG_ARGS}" > /usr/local/bin/zig-cc
    printf '#!/bin/sh\nexec cargo-zigbuild zig c++ -- %s "$@"\n' "${ZIG_ARGS}" > /usr/local/bin/zig-cxx
    printf '#!/bin/sh\nexec cargo-zigbuild zig ar "$@"\n' > /usr/local/bin/zig-ar
    chmod +x /usr/local/bin/zig-cc /usr/local/bin/zig-cxx /usr/local/bin/zig-ar

	UPPER=$(echo "${RUST_TARGET}" | tr '[:lower:]-' '[:upper:]_')
	LOWER=$(echo "${RUST_TARGET}" | tr '-' '_')

    PYTHON_INTERPRETER=$(readlink -f "$(command -v python3)")

    PIP_BUILD_CONSTRAINT=$(mktemp)
    printf "maturin @ file:///app/.venv/lib/patched-packages/maturin" > "${PIP_BUILD_CONSTRAINT}"

	cat <<-EOT > /usr/local/bin/with-target
		#!/bin/sh
		. "\$HOME/.cargo/env"
		export RUST_TARGET="${RUST_TARGET}"

		export CARGO_TARGET_${UPPER}_LINKER="/usr/local/bin/zig-cc"
		export CC_${LOWER}="/usr/local/bin/zig-cc"
		export CXX_${LOWER}="/usr/local/bin/zig-cxx"
		export AR_${LOWER}="/usr/local/bin/zig-ar"

        export PIP_BUILD_CONSTRAINT="${PIP_BUILD_CONSTRAINT}"
        export HA_WHEELS_PREBUILD_CMD="command -v rustup >/dev/null 2>&1 && rustup target add ${RUST_TARGET}"

        export MATURIN_PEP517_ARGS="--target ${RUST_TARGET} --auditwheel repair --compatibility \$WHEEL_PLATFORM_PREFIX --interpreter ${PYTHON_INTERPRETER}"
        export HA_WHEELS_SKIP_AUDITWHEEL_MATURIN="1"
	EOT
	printf '%s\n' 'exec "$@"' >> /usr/local/bin/with-target
else
	printf '%s\n' '#!/bin/sh' 'exec "$@"' > /usr/local/bin/with-target
fi

chmod +x /usr/local/bin/with-target
EOF

WORKDIR /app
COPY . /app
RUN --mount=type=cache,target=/root/.cache/uv \
	--mount=type=cache,target=/root/.cache/pip \
	uv sync --locked

ARG \
	REQUIREMENT_SPECIFIERS \
	REQUIREMENTS_FILE

RUN --mount=type=cache,target=/root/.cache \
	with-target uv run --no-sync build "${REQUIREMENT_SPECIFIERS:-}" -r=${REQUIREMENTS_FILE:-} -w /app/wheelhouse

FROM scratch AS build
COPY --from=builder /app/wheelhouse /
FROM alpine:${ALPINE_VERSION} AS default_target

RUN echo "ERROR: You must explicitly specify a target stage! (e.g., --target resolver)" >&2 && exit 1