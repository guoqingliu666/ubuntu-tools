#!/bin/sh
# Reproducible binary package. No root privileges, network, or install-time scripts.
set -eu
umask 022
cd "$(dirname "$0")/.."
export LC_ALL=C.UTF-8 TZ=UTC
export SOURCE_DATE_EPOCH=1735689600
build=$(mktemp -d)
trap 'rm -r -- "$build"' EXIT
name=ubuntu-tools-sogou
install -Dm644 packaging/control "$build/DEBIAN/control"
install -Dm644 "packaging/$name.desktop" "$build/usr/share/applications/$name.desktop"
install -Dm644 LICENSE "$build/usr/share/doc/$name/copyright"
install -d "$build/usr/share/$name" dist
install -m644 assistant.py sogou.py "$build/usr/share/$name/"
chmod 755 "$build"
if command -v desktop-file-validate >/dev/null; then
    desktop-file-validate "packaging/$name.desktop"
fi
find "$build" -exec touch --date="@$SOURCE_DATE_EPOCH" '{}' +
dpkg-deb --root-owner-group --build -Zxz "$build" "dist/$name.deb"
(cd dist && sha256sum "$name.deb" > SHA256SUMS)
