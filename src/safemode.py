# SPDX-FileCopyrightText: 2026 Joshua Abell
#
# SPDX-License-Identifier: BSD-3-Clause
#

"""Runs instead of code.py when CircuitPython starts in safe mode.

Safe mode normally waits forever for a human. The map runs unattended, so
reboot and try again unless someone deliberately asked for safe mode.
"""

import time

import microcontroller
import supervisor

reason = supervisor.runtime.safe_mode_reason
print("Safe mode:", reason)

if reason not in (supervisor.SafeModeReason.USER, supervisor.SafeModeReason.PROGRAMMATIC):
    time.sleep(10)  # leave a window to connect and investigate
    microcontroller.on_next_reset(microcontroller.RunMode.NORMAL)
    microcontroller.reset()
