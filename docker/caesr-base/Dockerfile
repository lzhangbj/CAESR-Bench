# syntax=docker/dockerfile:1
#
# CAESR-Bench base image (caesr-base) and egress proxy image (caesr-proxy).
#
# The image supplies only the root file system. The task runtime (Blender 4.5.3,
# the task Python runtimes and wheels, CUDA pieces where a task needs them, the
# agent CLIs and the in-container helper scripts) is delivered into the
# container when a run starts and is not part of this image.
#
# Build:
#   docker build --target caesr-base  -t caesr-base  .
#   docker build --target caesr-proxy -t caesr-proxy .
#
# For reproducible builds pin the base by digest (ubuntu:22.04@sha256:...) and,
# optionally, point apt at a dated archive snapshot.
#
# GPU access comes from the host through the NVIDIA Container Toolkit; this
# image contains no NVIDIA driver or CUDA libraries. The runner sets
# NVIDIA_VISIBLE_DEVICES / NVIDIA_DRIVER_CAPABILITIES per container
# (simulators need "graphics" for EGL on the GPU).

ARG UBUNTU_IMAGE=ubuntu:22.04

# ---------------------------------------------------------------------------
FROM ${UBUNTU_IMAGE} AS caesr-base

ARG DEBIAN_FRONTEND=noninteractive
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Pre-create /usr/local/share/fonts so fontconfig-config's postinst skips
# `chown root:staff`, which fails with EINVAL in single-UID rootless Podman
# builds where GID 50 is unmapped.
RUN mkdir -p /usr/local/share/fonts \
 && apt-get -o APT::Sandbox::User=root update \
 && apt-get -o APT::Sandbox::User=root install -y --no-install-recommends \
      # --- base tools used by the harness and the in-container scripts
      bash coreutils util-linux procps findutils grep sed gawk diffutils \
      ca-certificates curl wget openssl \
      tar gzip bzip2 xz-utils zstd unzip zip \
      file patch less jq ripgrep nano vim-tiny iproute2 \
      locales tzdata \
      # --- compiler toolchain (gcc/g++ 11.4, make 4.3, binutils 2.38)
      build-essential cmake pkg-config gdb strace git \
      # --- system Python 3.10 with its standard library (no pip)
      python3 python3-minimal python3-distutils python3-lib2to3 \
      # --- video tools (ffmpeg/ffprobe 4.4.2)
      ffmpeg \
      # --- OpenGL / EGL (glvnd + Mesa, llvmpipe for CPU rendering)
      libglvnd0 libgl1 libglx0 libegl1 libopengl0 libgles2 \
      libglx-mesa0 libegl-mesa0 libgl1-mesa-dri libgbm1 libdrm2 \
      # --- X11 / Wayland client libraries (Blender, MuJoCo, OpenCV)
      libx11-6 libx11-xcb1 libxcb1 libxext6 libxrender1 libxi6 libxrandr2 \
      libxxf86vm1 libxfixes3 libxcursor1 libxinerama1 libxkbcommon0 \
      libxkbcommon-x11-0 libsm6 libice6 \
      libwayland-client0 libwayland-cursor0 libwayland-egl1 libdecor-0-0 \
      # --- other shared libraries that prebuilt wheels and Blender load
      libglib2.0-0 libfontconfig1 libfreetype6 fonts-dejavu-core \
      libgomp1 libnuma1 libblas3 liblapack3 libasound2 libsndfile1 \
 && sed -i 's/^# *en_US.UTF-8 UTF-8/en_US.UTF-8 UTF-8/' /etc/locale.gen \
 && locale-gen en_US.UTF-8 \
 && ln -sf /usr/share/zoneinfo/Etc/UTC /etc/localtime \
 && echo Etc/UTC > /etc/timezone \
 && apt-get clean \
 && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb

# Unprivileged run user. HOME is a per-run mount (/work/home), so it is not
# created here; /work, /logs and /public are provided by the runner.
RUN groupadd --gid 1000 agent \
 && useradd --uid 1000 --gid 1000 --no-create-home --home-dir /work/home \
      --shell /bin/bash agent

ENV LANG=en_US.UTF-8 \
    LC_ALL=en_US.UTF-8 \
    TZ=Etc/UTC \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

LABEL org.opencontainers.image.title="caesr-base" \
      org.opencontainers.image.description="CAESR-Bench base root file system (Ubuntu 22.04)" \
      org.opencontainers.image.base.name="ubuntu:22.04"

WORKDIR /
USER 1000:1000
CMD ["/bin/bash"]

# ---------------------------------------------------------------------------
# Egress proxy: needs only /bin/sh, coreutils and the Python 3 standard library.
FROM ${UBUNTU_IMAGE} AS caesr-proxy

ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get -o APT::Sandbox::User=root update \
 && apt-get -o APT::Sandbox::User=root install -y --no-install-recommends python3 ca-certificates \
 && apt-get clean \
 && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb \
 && groupadd --gid 1000 proxy-user \
 && useradd --uid 1000 --gid 1000 --no-create-home --home-dir /nonexistent \
      --shell /usr/sbin/nologin proxy-user

ENV LANG=C.UTF-8 PYTHONDONTWRITEBYTECODE=1
LABEL org.opencontainers.image.title="caesr-proxy" \
      org.opencontainers.image.description="CAESR-Bench egress proxy root file system (Ubuntu 22.04)"
USER 1000:1000
CMD ["/bin/sh"]
