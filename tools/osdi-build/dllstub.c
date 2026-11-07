/* SPDX-License-Identifier: GPL-3.0-or-later
 * Minimal DLL runtime pieces that MSVC's msvcrt.lib would otherwise provide. */
#include <windows.h>

int _fltused = 0x9875;

BOOL WINAPI DllMainCRTStartup(HINSTANCE inst, DWORD reason, LPVOID reserved)
{
    (void)inst; (void)reason; (void)reserved;
    return TRUE;
}
