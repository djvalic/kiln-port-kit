# The Kiln OS builder's base image, for a checkout without one.
#
# kiln-dev setup builds the base image from the checkout's own
# tools/builder/Dockerfile when the checkout has it (Kiln OS's private
# tree). The public export has no tools/builder/ yet, so setup uses this
# pinned copy instead: the same Debian base (by digest) and the same
# package list as Kiln OS v1.2.1's tools/builder/Dockerfile, without the
# release builder's entrypoint (kiln-dev has its own). Kiln OS is
# GPL-3.0-or-later; this file is taken from it with that license
# (https://github.com/djvalic/kiln-os).
#
# When Kiln's builder adds a package, add it here too and say so in
# CHANGELOG.md; the image tag follows this file's content.
FROM docker.io/library/debian:trixie-slim@sha256:a72b4433de1cf7d6bae0c4cee74d0547f58601a643b3375f070c51600d63b6b2

ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
# Buildroot host tools; kernel builds (flex, bison, libssl, libelf);
# tests: qemu-user + bwrap, Klipper's reactor (greenlet, cffi),
# squashfs/zip tools; kmod to load binfmt_misc; Noto Sans for the install
# screens; HelixScreen's unit tests built for this machine: clang and lld,
# SDL2, libusb, ALSA, libsystemd and zlib headers, PyYAML for the
# language packs; e2fsprogs for the eMMC repair tools' tests
RUN apt-get update && apt-get install -y --no-install-recommends \
	build-essential g++ make file wget curl ca-certificates cpio unzip zip \
	rsync bc bzip2 xz-utils lzop patch perl python3 python3-dev \
	python3-setuptools python3-greenlet python3-cffi python3-serial \
	python3-jinja2 python3-pil git libncurses-dev flex bison libssl-dev \
	libelf-dev ccache squashfs-tools qemu-user-static bubblewrap kmod \
	util-linux procps tzdata cmake ninja-build pkg-config gettext \
	texinfo gawk u-boot-tools device-tree-compiler openssh-client \
	fonts-noto-core fonts-noto-extra gh \
	clang lld libsdl2-dev libusb-1.0-0-dev libasound2-dev libsystemd-dev \
	zlib1g-dev python3-yaml e2fsprogs \
	&& rm -rf /var/lib/apt/lists/*

ENV HOME=/work FORCE_UNSAFE_CONFIGURE=1
WORKDIR /work
