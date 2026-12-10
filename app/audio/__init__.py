"""Audio.

Cross-platform audio pipeline for KAZ AI.
Default target: Fedora Linux / GNOME / Wayland.
Windows port available via optional dependencies and platform-aware init.
"""

from __future__ import annotations

import sys
from typing import Literal

from app.core.config import get_config

# Platform-aware configuration
_config = get_config()
_platform = sys.platform
