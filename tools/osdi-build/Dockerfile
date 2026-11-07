# SPDX-License-Identifier: GPL-3.0-or-later
# Build image for Windows OSDI libraries.
#
# The reference image ships OpenVAF-Reloaded, which can emit Windows (COFF) object files but
# expects an MSVC-style `link.exe`. This image adds the MinGW-w64 cross linker and a small
# `link.exe` wrapper so that `openvaf-r --target x86_64-pc-windows` produces DLLs that use only
# the Windows Universal C Runtime (UCRT, part of every Windows 10/11 installation).
FROM hpretl/iic-osic-tools:2026.10
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends gcc-mingw-w64-x86-64 binutils-mingw-w64-x86-64 \
 && rm -rf /var/lib/apt/lists/*
COPY dllstub.c link.sh /opt/osdi-build/
RUN x86_64-w64-mingw32-gcc -O2 -c /opt/osdi-build/dllstub.c -o /opt/osdi-build/dllstub.o \
 && chmod +x /opt/osdi-build/link.sh \
 && ln -s /opt/osdi-build/link.sh /usr/local/bin/link.exe
USER 1000:1000
ENTRYPOINT []
CMD ["bash"]
