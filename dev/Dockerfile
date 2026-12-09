# kiln-dev and kiln-sim: the kit's layers on top of the Kiln OS builder image.
#
# BASE is the builder image built by "kiln-dev setup" from the mounted Kiln OS
# checkout's own tools/builder/Dockerfile (unchanged): the same Debian, host
# tools, cross-build and test dependencies as Kiln OS's own builds.
#
#   kiln-dev  BASE + this kit (the CLI in dev/kiln_dev)
#   kiln-sim  kiln-dev + what the emulator needs: nginx, Xvfb, x11vnc, noVNC
#             and websockify, python3-venv (Moonraker's Python packages go
#             into a venv in /work at the first start, from Moonraker's own
#             pinned requirements file)
#
# Build context: the kit's root. The launcher also bind-mounts the kit over
# /opt/kiln-dev, so kit changes need no image rebuild.
ARG BASE=localhost/kiln-builder:latest

FROM ${BASE} AS kiln-dev
# git inside the container reads the checkout mounted read-only at /kiln
# (owned by another user on the host): every folder is safe here
RUN git config --system --add safe.directory '*'
ENV PYTHONPATH=/opt/kiln-dev/dev PYTHONDONTWRITEBYTECODE=1 \
	KILN_DEV_IN_CONTAINER=1 KILN_DEV_KILN=/kiln
COPY kiln-dev README.md LICENSE /opt/kiln-dev/
COPY dev /opt/kiln-dev/dev
COPY docs /opt/kiln-dev/docs
WORKDIR /work
ENTRYPOINT ["python3", "-m", "kiln_dev"]
CMD ["--help"]

FROM kiln-dev AS kiln-sim
RUN apt-get update && apt-get install -y --no-install-recommends \
	nginx xvfb x11vnc novnc python3-websockify python3-venv \
	x11-utils xauth libgl1 libegl1 libsodium23 procps \
	&& rm -rf /var/lib/apt/lists/* \
	&& rm -f /etc/nginx/sites-enabled/default
EXPOSE 80 7125 6080
