"""
Keep re-planning fast on Windows laptops.

Windows throttles processes that aren't in the foreground ("EcoQoS"), which made re-plans several times
slower about two seconds after start. This opts only this process out of that throttling.
"""
from __future__ import annotations

import sys


def keep_full_speed() -> bool:
    """True if Windows accepted the request. Does nothing on other systems."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    # PROCESS_POWER_THROTTLING_STATE: version 1, we control execution speed (1), throttling off (0)
    state = (wintypes.ULONG * 3)(1, 1, 0)
    process_power_throttling = 4
    return bool(kernel.SetProcessInformation(kernel.GetCurrentProcess(), process_power_throttling,
                                             ctypes.byref(state), ctypes.sizeof(state)))
