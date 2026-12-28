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
	CROSS_COMPILE \
	BUILDARCH \
	BUILDVARIANT \
	TARGETPLATFORM \
	TARGETARCH \
	TARGETVARIANT

ARG \
	HA_VERSION="" \
	UV_VERSION=""

ARG UV_EXTRA_INDEX_URL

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

RUN <<'EOF'
case "${TARGETARCH}${TARGETVARIANT}" in
	armv7|armv6)
		cat <<-'SCRIPT' > /usr/local/bin/patchelf
		#!/bin/sh
		for arg in "$@"; do
			case "$arg" in
				--version|--help|--print-*|--page-size*) exec /usr/bin/patchelf "$@" ;;
			esac
		done
		exec /usr/bin/patchelf --page-size 65536 "$@"
		SCRIPT
		chmod +x /usr/local/bin/patchelf
		;;
esac
EOF

RUN <<'EOF'
UV_VERSION="${UV_VERSION:-$(curl -fsSL "https://raw.githubusercontent.com/home-assistant/core/${HA_VERSION:-master}/requirements.txt" | awk -F'==' '/^uv==/{print $2}' || true)}"
TAG="${UV_VERSION:+download/${UV_VERSION}}"
URL="https://github.com/astral-sh/uv/releases/${TAG:-latest/download}"
dl() { mkdir -p "${2:-/usr/local/bin}" && curl -LsSf "${URL}/uv-${1}.tar.gz" | tar -xz --strip-components=1 -C "${2:-/usr/local/bin}"; }

case "${CROSS_COMPILE}" in 1) ARCH="${BUILDARCH}${BUILDVARIANT}" ;; *) ARCH="${TARGETARCH}${TARGETVARIANT}" ;; esac
case "${ARCH}" in
	amd64)         dl x86_64-unknown-linux-musl ;;
	arm64|arm64v8) dl aarch64-unknown-linux-musl ;;
	armv7)         dl armv7-unknown-linux-musleabihf ;;
	386)           dl i686-unknown-linux-musl ;;
	armv6)         ;;
	*)             echo "Unsupported arch for uv: ${ARCH}" >&2; exit 1 ;;
esac

case "${ARCH}" in
	armv6)
		dl arm-unknown-linux-musleabihf /usr/local/lib/uv/armv6
		dl armv7-unknown-linux-musleabihf /usr/local/lib/uv/armv7
		cat <<-'SCRIPT' > /usr/local/bin/uv
		#!/bin/sh
		case "$(uname -m)" in
			armv6*) exec "/usr/local/lib/uv/armv6/$(basename "$0")" "$@" ;;
			*)      exec "/usr/local/lib/uv/armv7/$(basename "$0")" "$@" ;;
		esac
		SCRIPT
		chmod +x /usr/local/bin/uv
		ln -s uv /usr/local/bin/uvx
		;;
esac
EOF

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

ENV TARGET_SYSROOT=/sysroot
RUN --mount=type=cache,target=/var/cache/apk \
	case "${TARGETARCH}${TARGETVARIANT}" in \
	amd64)			TARGET_ARCH="x86_64" ;; \
	arm64|arm64v8)	TARGET_ARCH="aarch64" ;; \
	armv7)			TARGET_ARCH="armv7" ;; \
	armv6)			TARGET_ARCH="armhf" ;; \
	386)			TARGET_ARCH="x86" ;; \
	*)				echo "Unsupported arch: ${TARGETARCH}${TARGETVARIANT}"; exit 1 ;; \
	esac && \
	HOST_TOOLS="build-base cmake linux-headers pkgconf \
	autoconf automake ninja \
	cython gfortran" && \
	TARGET_LIBS="musl-dev python3-dev libffi-dev \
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
	openblas-dev lapack-dev \
	# shapely
	geos-dev \
	# pillow
	freetype-dev fribidi-dev lcms2-dev libimagequant-dev libjpeg-turbo-dev \
	libpng-dev libwebp-dev libxcb-dev openjpeg-dev tiff-dev" && \
	if [ "${CROSS_COMPILE}" = "1" ]; then \
		HOST_TOOLS="${HOST_TOOLS} rustup zig cargo-zigbuild" && \
		apk add -U ${HOST_TOOLS} && \
		apk add --root "${TARGET_SYSROOT}" --arch ${TARGET_ARCH} --initdb \
		--keys-dir "/usr/share/apk/keys/${TARGET_ARCH}" --repositories-file /etc/apk/repositories --no-scripts \
		-U ${TARGET_LIBS}; \
	else \
		HOST_TOOLS="${HOST_TOOLS} cargo" && \
		apk add -U ${HOST_TOOLS} ${TARGET_LIBS}; \
	fi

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
	uv pip install --system Cython

RUN --mount=type=cache,target=/root/.cache/uv \
	--mount=type=cache,target=/root/.cache/pip \
	if [ "${CROSS_COMPILE}" = "1" ]; then \
		uv pip install --system wheel setuptools setuptools-rust setuptools-scm cffi mypy crossenv; \
	fi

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

    HOST_RUST_TARGET=$(rustc -vV | awk '/^host:/ {print $2}' | sed 's/-alpine-/-unknown-/')
	case "${TARGETARCH}${TARGETVARIANT}" in
		armv7)
			ZIG_ARGS="-target arm-linux-musleabihf -mcpu=generic+v7a"
			RUST_TARGET="armv7-unknown-linux-musleabihf"
			WHEEL_ARCH="armv7l"
			;;
		armv6)
			ZIG_ARGS="-target arm-linux-musleabihf -mcpu=arm1176jzf_s"
			RUST_TARGET="arm-unknown-linux-musleabihf"
			WHEEL_ARCH="armv6l"
			;;
		386)
			ZIG_ARGS="-target x86-linux-musl"
			RUST_TARGET="i686-unknown-linux-musl"
			WHEEL_ARCH="i686"
			;;
		*)
			ZIG_ARGS="-target $(uname -m)-linux-musl"
			RUST_TARGET="${HOST_RUST_TARGET}"
			WHEEL_ARCH="$(uname -m)"
			;;
	esac

	PY_VER=$(python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")

	MUSL_LD=$(ls ${TARGET_SYSROOT}/lib/ld-musl-*.so.1 2>/dev/null | head -n 1)

	printf '#!/bin/sh\nexec cargo-zigbuild zig cc -- %s %s "$@"\n' "${ZIG_ARGS}" "${MUSL_LD:+-Wl,$MUSL_LD}" > /usr/local/bin/zig-cc
	printf '#!/bin/sh\nexec cargo-zigbuild zig c++ -- %s %s "$@"\n' "${ZIG_ARGS}" "${MUSL_LD:+-Wl,$MUSL_LD}" > /usr/local/bin/zig-cxx
	printf '#!/bin/sh\nexec cargo-zigbuild zig ar "$@"\n' > /usr/local/bin/zig-ar
	chmod +x /usr/local/bin/zig-cc /usr/local/bin/zig-cxx /usr/local/bin/zig-ar

	UPPER=$(echo "${RUST_TARGET}" | tr '[:lower:]-' '[:upper:]_')
	LOWER=$(echo "${RUST_TARGET}" | tr '-' '_')

	cat <<-'EOT' > /usr/local/bin/install-build-deps
		#!/usr/bin/env python3
		import ast, configparser, subprocess, sys, tomllib; from pathlib import Path as P
		d = P(sys.argv[1] if len(sys.argv) > 1 else ".")
		r = tomllib.loads((d / "pyproject.toml").read_text()).get("build-system", {}).get("requires", []) if (d / "pyproject.toml").is_file() else []
		if (d / "setup.cfg").is_file(): c = configparser.ConfigParser(interpolation=None); c.read(d / "setup.cfg"); r += [l.strip() for l in c.get("options", "setup_requires", fallback="").splitlines() if l.strip()]
		if (d / "setup.py").is_file(): r += [e.value for n in ast.walk(ast.parse((d / "setup.py").read_text())) if isinstance(n, ast.Call) for k in n.keywords if k.arg == "setup_requires" and isinstance(k.value, (ast.List, ast.Tuple)) for e in k.value.elts if isinstance(e, ast.Constant)]
		if r: subprocess.check_call(["uv", "pip", "install", "--system", *dict.fromkeys(r)])
	EOT
	chmod +x /usr/local/bin/install-build-deps

    python -m crossenv \
		--system-site-packages \
		--cc=/usr/local/bin/zig-cc \
		--cxx=/usr/local/bin/zig-cxx \
		--ar=/usr/local/bin/zig-ar \
		--machine="${WHEEL_ARCH}" \
		--env="CC=/usr/local/bin/zig-cc" \
		--env="CXX=/usr/local/bin/zig-cxx" \
		--env="AR=/usr/local/bin/zig-ar" \
		--env="CFLAGS=-isystem ${TARGET_SYSROOT}/usr/include/python${PY_VER}" \
		--env="CXXFLAGS=-isystem ${TARGET_SYSROOT}/usr/include/python${PY_VER}" \
		"${TARGET_SYSROOT}/usr/bin/python${PY_VER}" .venv
	CROSSENV_PYTHON_BIN=".venv/cross/bin/python"

	cat <<-EOT > /usr/local/bin/with-target
		#!/bin/sh
		unset CROSS_COMPILE
		. "\$HOME/.cargo/env"

		export MATURIN_PEP517_ARGS="--target ${RUST_TARGET} --auditwheel repair --compatibility \$WHEEL_PLATFORM_PREFIX -i python${PY_VER}"
		export PIP_NO_BUILD_ISOLATION="0"
		export HA_WHEELS_PREBUILD_CMD="rustup target add ${RUST_TARGET} && install-build-deps ."
		export PIP_WHEEL_SYS_EXECUTABLE="${CROSSENV_PYTHON_BIN}"
		export WHEEL_ARCH="${WHEEL_ARCH}"
		export AUDITWHEEL_PLAT="${WHEEL_PLATFORM_PREFIX}_${WHEEL_ARCH}"
		export AUDITWHEEL_LD_LIBRARY_PATH="${TARGET_SYSROOT}/usr/lib:${TARGET_SYSROOT}/lib"

		export CARGO="cargo-zigbuild"
		export CARGO_TARGET_${UPPER}_LINKER="/usr/local/bin/zig-cc"
		export CARGO_BUILD_TARGET="${RUST_TARGET}"
		export TARGET_SYSROOT="${TARGET_SYSROOT}"

		export PYO3_CROSS_LIB_DIR="${TARGET_SYSROOT}/usr/lib"
		export PYO3_CROSS_INCLUDE_DIR="${TARGET_SYSROOT}/usr/include/python${PY_VER}"
		export PKG_CONFIG_ALLOW_CROSS="1"
		export PKG_CONFIG_SYSROOT_DIR="${TARGET_SYSROOT}"
		export PKG_CONFIG_PATH="${TARGET_SYSROOT}/usr/lib/pkgconfig:${TARGET_SYSROOT}/usr/share/pkgconfig"
		export HOST_CC="gcc"
		export HOST_CXX="g++"

		export OPENSSL_DIR="${TARGET_SYSROOT}/usr"
		export OPENSSL_LIB_DIR="${TARGET_SYSROOT}/usr/lib"
		export OPENSSL_INCLUDE_DIR="${TARGET_SYSROOT}/usr/include"
	EOT
	printf '%s\n' 'exec "$@"' >> /usr/local/bin/with-target
else
	printf '%s\n' '#!/bin/sh' 'unset CROSS_COMPILE' 'exec "$@"' > /usr/local/bin/with-target
fi

chmod +x /usr/local/bin/with-target
EOF

WORKDIR /app
COPY . /app
RUN --mount=type=cache,target=/root/.cache/uv \
	--mount=type=cache,target=/root/.cache/pip \
	uv sync --locked

ARG \
	PIP_EXTRA_INDEX_URL \
	REQUIREMENT_SPECIFIERS \
	REQUIREMENTS_FILE

RUN --mount=type=cache,target=/root/.cache \
	with-target uv run --no-sync build "${REQUIREMENT_SPECIFIERS:-}" -r=${REQUIREMENTS_FILE:-} -w /app/wheelhouse

FROM scratch AS build
COPY --from=builder /app/wheelhouse /
FROM alpine:${ALPINE_VERSION} AS default_target

RUN echo "ERROR: You must explicitly specify a target stage! (e.g., --target resolver)" >&2 && exit 1