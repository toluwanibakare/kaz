"""Platform adapter registry for KAZ AI."""
from __future__ import annotations

from typing import Callable, Dict, Optional

from app.platform.base import PlatformAdapter, PlatformCapabilities, PlatformInfo, detect_platform
from app.platform.fedora_gnome import FedoraGnomeWaylandAdapter
from app.platform.windows import WindowsAdapter

AdapterFactory = Callable[[PlatformInfo], PlatformAdapter]

_ADAPTERS: Dict[str, AdapterFactory] = {}
_active_adapter: Optional[PlatformAdapter] = None


def register_platform_adapter(key: str, factory: AdapterFactory) -> None:
    """Register a platform adapter factory under a key like 'linux:gnome' or 'darwin'."""
    _ADAPTERS[key.lower()] = factory


def _select_adapter(info: PlatformInfo) -> PlatformAdapter:
    candidates = [
        f"{info.os_name}:{info.distro}:{info.desktop_env}:{info.display_server}",
        f"{info.os_name}:{info.desktop_env}:{info.display_server}",
        f"{info.os_name}:{info.desktop_env}",
        f"{info.os_name}:{info.distro}",
        info.os_name,
    ]
    for key in candidates:
        factory = _ADAPTERS.get(key.lower())
        if factory is not None:
            return factory(info)
    if info.os_name == "linux":
        # Default Linux fallback still reuses the Linux/GNOME/Wayland tools where available.
        return FedoraGnomeWaylandAdapter(info)
    return PlatformAdapter(info)


def get_platform_adapter(refresh: bool = False) -> PlatformAdapter:
    """Return the singleton PlatformAdapter for the current host."""
    global _active_adapter
    if _active_adapter is None or refresh:
        info = detect_platform()
        _active_adapter = _select_adapter(info)
    return _active_adapter


# Built-in registrations
register_platform_adapter("linux:fedora:gnome:wayland", FedoraGnomeWaylandAdapter)
register_platform_adapter("linux:gnome:wayland", FedoraGnomeWaylandAdapter)
register_platform_adapter("linux:gnome", FedoraGnomeWaylandAdapter)
register_platform_adapter("windows:windows:explorer:win32", WindowsAdapter)
register_platform_adapter("windows:explorer:win32", WindowsAdapter)
register_platform_adapter("windows:windows", WindowsAdapter)
register_platform_adapter("windows", WindowsAdapter)

__all__ = [
    "PlatformAdapter",
    "PlatformCapabilities",
    "PlatformInfo",
    "detect_platform",
    "get_platform_adapter",
    "register_platform_adapter",
]
