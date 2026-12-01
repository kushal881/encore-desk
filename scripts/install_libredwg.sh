#!/bin/sh
# Installs the LibreDWG converter (dwg2dxf / dxf2dwg) used by the layout tool to read a client's .dwg (issue #102).
# One place for the version and its checksum: the Railway image (Dockerfile) and the GitHub test run both use this script.
#   sh scripts/install_libredwg.sh /opt/libredwg      -> /opt/libredwg/bin/dwg2dxf, /opt/libredwg/bin/dxf2dwg
# Needs a C compiler, make, curl and xz (all in the python:3.12-bookworm image and on GitHub's ubuntu runners). Compiler
# warnings are not fatal: newer C libraries (GitHub's runners) warn on LibreDWG 0.13.3 and would stop the build.
# The programs are linked statically to LibreDWG, so the final image needs only the two program files and the C library.
set -eu
PREFIX="${1:-/opt/libredwg}"
VERSION="0.13.3"
SHA256="83f1f6e78a744777a481ff4520e4cef3f8ac4b2c1c25671077ca12fe81e8816e"
URL="https://github.com/LibreDWG/libredwg/releases/download/${VERSION}/libredwg-${VERSION}.tar.xz"

WORK="$(mktemp -d)"
cd "$WORK"
curl -fsSL -o libredwg.tar.xz "$URL"
echo "${SHA256}  libredwg.tar.xz" | sha256sum -c -
tar xf libredwg.tar.xz
cd "libredwg-${VERSION}"
./configure --prefix="$PREFIX" --disable-bindings --disable-shared --enable-static --disable-dependency-tracking --disable-werror --disable-Werror >/dev/null
make -j"$(nproc)" -C src >/dev/null
make -j"$(nproc)" -C programs >/dev/null
make -C programs install-strip >/dev/null
cd /
rm -rf "$WORK"
"$PREFIX/bin/dwg2dxf" --version
