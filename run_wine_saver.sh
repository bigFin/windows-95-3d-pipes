#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Run only the identified OSR2 Pipes executable. This is not a native OSR2 VM.
set -euo pipefail

private="$(cd -- "$(dirname -- "$0")" && pwd)/out/osr2-private"
wine=${1:?Give the absolute path to Wine}
wine=$(readlink -f -- "$wine")
if [[ ! -x "$wine" || "$wine" != /nix/store/*/bin/wine ]]; then
  printf 'Expected an executable Nix Wine path, got %s\n' "$wine" >&2
  exit 2
fi
shift
case "${1:-/s}" in
  /s|/c) mode=${1:-/s} ;;
  *) printf 'Use /s (full screen) or /c (settings).\n' >&2; exit 2 ;;
esac

printf '%s  %s\n' \
  6c883892818726633e06df25de46668f20d3c9ef955031cb25a6b96fd8ae9ba7 \
  "$private/wine-input/SSPIPES.SCR" | sha256sum --check

exec bwrap --unshare-net --unshare-pid --die-with-parent \
  --ro-bind /nix/store /nix/store \
  --ro-bind /run/opengl-driver /run/opengl-driver \
  --proc /proc --dev /dev --tmpfs /tmp \
  --ro-bind /tmp/.X11-unix/X194 /tmp/.X11-unix/X194 \
  --ro-bind "$private/WineXauthority" /Xauthority \
  --ro-bind "$private/wine-input/SSPIPES.SCR" /input/SSPIPES.SCR \
  --bind "$private/wine-home" /home/pipes \
  --chdir /home/pipes --clearenv --setenv HOME /home/pipes \
  --setenv PATH "$(dirname "$wine")" \
  --setenv DISPLAY :194 --setenv XAUTHORITY /Xauthority \
  --setenv __GLX_VENDOR_LIBRARY_NAME mesa \
  --setenv LIBGL_DRIVERS_PATH /run/opengl-driver/lib/dri \
  --setenv LIBGL_ALWAYS_SOFTWARE 1 --setenv GALLIUM_DRIVER llvmpipe \
  --setenv WINEDLLOVERRIDES 'mscoree,mshtml=' \
  --setenv WINEDEBUG "${WINEDEBUG:--all}" \
  "$wine" 'Z:\input\SSPIPES.SCR' "$mode"
