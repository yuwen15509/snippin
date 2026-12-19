#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSION="$(python3 -c "import sys; sys.path.insert(0, '$ROOT_DIR'); import snippin; print(snippin.__version__)")"
PKG_NAME="snippin"
ARCH="all"
DIST_DIR="${ROOT_DIR}/dist"
BUILD_DIR="$(mktemp -d)"
trap 'rm -rf "$BUILD_DIR"' EXIT

PKG_ROOT="${BUILD_DIR}/${PKG_NAME}_${VERSION}_${ARCH}"

mkdir -p \
    "${PKG_ROOT}/DEBIAN" \
    "${PKG_ROOT}/usr/bin" \
    "${PKG_ROOT}/usr/lib/snippin/snippin" \
    "${PKG_ROOT}/usr/share/applications" \
    "${PKG_ROOT}/usr/share/icons/hicolor/scalable/apps" \
    "${PKG_ROOT}/etc/xdg/autostart" \
    "${DIST_DIR}"

# Copy Python package (exclude __pycache__)
cp "${ROOT_DIR}"/snippin/*.py "${PKG_ROOT}/usr/lib/snippin/snippin/"
chmod 0644 "${PKG_ROOT}"/usr/lib/snippin/snippin/*.py

# Copy launcher executable
cp "${ROOT_DIR}/bin/snippin" "${PKG_ROOT}/usr/bin/snippin"
chmod 0755 "${PKG_ROOT}/usr/bin/snippin"

# Copy desktop entries & icon
cp "${ROOT_DIR}/packaging/snippin.desktop" "${PKG_ROOT}/usr/share/applications/snippin.desktop"
chmod 0644 "${PKG_ROOT}/usr/share/applications/snippin.desktop"

cp "${ROOT_DIR}/packaging/snippin-autostart.desktop" "${PKG_ROOT}/etc/xdg/autostart/snippin-autostart.desktop"
chmod 0644 "${PKG_ROOT}/etc/xdg/autostart/snippin-autostart.desktop"

cp "${ROOT_DIR}/packaging/snippin.svg" "${PKG_ROOT}/usr/share/icons/hicolor/scalable/apps/snippin.svg"
chmod 0644 "${PKG_ROOT}/usr/share/icons/hicolor/scalable/apps/snippin.svg"

# Maintainer scripts
cp "${ROOT_DIR}/packaging/postinst" "${PKG_ROOT}/DEBIAN/postinst"
cp "${ROOT_DIR}/packaging/prerm" "${PKG_ROOT}/DEBIAN/prerm"
chmod 0755 "${PKG_ROOT}/DEBIAN/postinst" "${PKG_ROOT}/DEBIAN/prerm"

# Installed size in KiB
INSTALLED_SIZE="$(du -sk "${PKG_ROOT}/usr" "${PKG_ROOT}/etc" | awk '{s+=$1} END {print s}')"

cat > "${PKG_ROOT}/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERSION}
Section: graphics
Priority: optional
Architecture: ${ARCH}
Installed-Size: ${INSTALLED_SIZE}
Maintainer: Personal Tool <snippin@local>
Depends: python3 (>= 3.10), python3-gi, python3-pil, gir1.2-gtk-3.0, gir1.2-gdkpixbuf-2.0, gir1.2-gstreamer-1.0, gstreamer1.0-pipewire, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good
Recommends: xdg-desktop-portal-gnome | xdg-desktop-portal-gtk
Description: Lightweight screenshot and floating pin tool for Ubuntu/GNOME
 Snippin is a minimal Snipaste-like screenshot and screen-pinning tool for
 Ubuntu desktops (supports both Wayland and X11 with adaptive HiDPI scaling).
  - Press F1 to freeze screen and drag-select a region.
  - Press F3 to pin the screenshot floating on top of all windows.
  - Right-click pinned screenshots to draw, copy, save, or destroy.
EOF
chmod 0644 "${PKG_ROOT}/DEBIAN/control"
find "${PKG_ROOT}" -type d -exec chmod 0755 {} +

OUT_DEB="${DIST_DIR}/${PKG_NAME}_${VERSION}_${ARCH}.deb"
dpkg-deb --root-owner-group --build "${PKG_ROOT}" "${OUT_DEB}"

echo "Built package: ${OUT_DEB}"
