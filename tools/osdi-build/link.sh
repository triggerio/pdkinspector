#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Installed as `link.exe` in the osdi-build image.
# Translates the MSVC link.exe call issued by OpenVAF-Reloaded into a MinGW-w64 ld call.
# Expected call: link.exe /NOLOGO <objs...> /OUT:<file> /DLL msvcrt.lib <import.lib>
#
# C runtime symbols are imported from ucrtbase.dll (Windows Universal CRT, present on every
# Windows 10/11). The import library is generated per link from the symbols the objects need,
# because MinGW's own libucrt.a deliberately omits math functions such as exp/log/pow.
set -euo pipefail
out=""
inputs=()
for a in "$@"; do
  case "$a" in
    /OUT:*) out="${a#/OUT:}" ;;
    /NOLOGO|/DLL) ;;
    msvcrt.lib) ;;                       # replaced by the generated ucrtbase import library
    /*:*) echo "link.exe wrapper: unsupported option $a" >&2; exit 2 ;;
    *) inputs+=("$a") ;;
  esac
done
[ -n "$out" ] || { echo "link.exe wrapper: no /OUT:" >&2; exit 2; }

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
NM=x86_64-w64-mingw32-nm

# Undefined symbols of all inputs minus the symbols defined by any input or by the DLL stub.
$NM -u "${inputs[@]}" 2>/dev/null | awk '$1=="U"{print $2}' | sort -u > "$tmp/undef"
$NM --defined-only "${inputs[@]}" /opt/osdi-build/dllstub.o 2>/dev/null \
  | awk 'NF==3{print $3}' | sort -u > "$tmp/def"
# __chkstk (stack probe for large frames) is a static part of the MSVC runtime, not a ucrtbase
# export. It is mapped to libgcc's MS-compatible probe ___chkstk_ms below.
comm -23 "$tmp/undef" "$tmp/def" | grep -vx '__chkstk' > "$tmp/need" || true
{ echo "LIBRARY ucrtbase.dll"; echo "EXPORTS"; cat "$tmp/need"; } > "$tmp/ucrtbase.def"
x86_64-w64-mingw32-dlltool -d "$tmp/ucrtbase.def" -l "$tmp/libucrtbase_osdi.a"

# Export exactly the OSDI interface (OSDI_* tables, osdi_log callback slot). GNU ld does not
# understand the MSVC export directives in the objects and would otherwise export everything.
{ echo "EXPORTS"; grep -E '^(OSDI_|osdi_)' "$tmp/def" | sed 's/$/ DATA/'; } > "$tmp/exports.def"

exec x86_64-w64-mingw32-ld -shared --entry DllMainCRTStartup --dynamicbase --nxcompat \
  --high-entropy-va --disable-auto-import --disable-runtime-pseudo-reloc \
  --defsym=__chkstk=___chkstk_ms \
  -o "$out" "$tmp/exports.def" "${inputs[@]}" /opt/osdi-build/dllstub.o "$tmp/libucrtbase_osdi.a" \
  "$(x86_64-w64-mingw32-gcc -print-libgcc-file-name)"
