"""Internet data used on this PC, per network and per app (Windows).

Reads the usage records Windows keeps for Settings > Network > Data usage (WinRT NetworkInformation), through
PowerShell so no extra Python package is needed. No admin rights required. Windows updates these records every
few minutes and keeps roughly the last 30 days.
"""
from __future__ import annotations
import base64
import json
import os
import re
import subprocess
import sys
from datetime import datetime

IS_WINDOWS = sys.platform == "win32"

_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$null = [Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType=WindowsRuntime]
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | ? { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
$NI = [Windows.Networking.Connectivity.NetworkInformation]
$p = $NI::GetInternetConnectionProfile()
if ($env:KAZ_NET) { $p = $NI::GetConnectionProfiles() | ? { $_.ProfileName -eq $env:KAZ_NET } | Select -First 1 }
if (-not $p) { '{"network": null}'; exit }
$out = @{ network = $p.ProfileName; metered = ($p.GetConnectionCost().NetworkCostType -ne 'Unrestricted') }
if ($env:KAZ_START) {
  $start = [DateTimeOffset]::Parse($env:KAZ_START); $end = [DateTimeOffset]::Parse($env:KAZ_END)
  $states = New-Object Windows.Networking.Connectivity.NetworkUsageStates
  $tot = Await ($p.GetNetworkUsageAsync($start, $end, [Windows.Networking.Connectivity.DataUsageGranularity]::Total, $states)) ([System.Collections.Generic.IReadOnlyList[Windows.Networking.Connectivity.NetworkUsage]])
  $out.total = [int64](($tot | Measure-Object -Property BytesReceived -Sum).Sum + ($tot | Measure-Object -Property BytesSent -Sum).Sum)
  $apps = Await ($p.GetAttributedNetworkUsageAsync($start, $end, $states)) ([System.Collections.Generic.IReadOnlyList[Windows.Networking.Connectivity.AttributedNetworkUsage]])
  $out.apps = @($apps | % { @{ id = $_.AttributionId; bytes = [int64]($_.BytesReceived + $_.BytesSent) } })
}
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$out | ConvertTo-Json -Compress -Depth 4
"""
_ENCODED = base64.b64encode(_SCRIPT.encode("utf-16-le")).decode()

_FRIENDLY = {"chrome": "Chrome", "msedge": "Edge", "msedgewebview2": "Edge WebView", "firefox": "Firefox",
             "svchost": "Windows services (incl. updates)", "onedrive": "OneDrive", "code": "VS Code",
             "teams": "Teams", "ms-teams": "Teams", "zoom": "Zoom", "whatsapp": "WhatsApp", "telegram": "Telegram",
             "python": "Python", "pythonw": "Python", "node": "Node.js", "git-remote-https": "Git", "curl": "curl",
             "steam": "Steam", "spotify": "Spotify", "explorer": "File Explorer", "backgroundtaskhost": "Windows background tasks"}


def app_name(attribution_id: str) -> str:
    """'\\device\\...\\chrome.exe' -> 'Chrome'; 'SpotifyAB.SpotifyMusic_zpdn...' -> 'Spotify'."""
    if not attribution_id:
        return "Windows system"
    if "\\" in attribution_id:
        base = re.sub(r"\.exe$", "", attribution_id.rsplit("\\", 1)[-1], flags=re.I)
        return _FRIENDLY.get(base.lower(), base[:1].upper() + base[1:])
    family = attribution_id.split("_", 1)[0]                      # packaged (Store) app: Publisher.AppName_hash
    for key, name in _FRIENDLY.items():
        if key in family.lower():
            return name
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", family.rsplit(".", 1)[-1])


def query(start: datetime | None = None, end: datetime | None = None, network: str | None = None) -> dict:
    """{"network", "metered"} for the current (or named) network, plus "total" bytes and "apps" [(name, bytes)]
    biggest first when a time range is given. {"network": None} when not connected or not on Windows."""
    if not IS_WINDOWS:
        return {"network": None}
    env = {**os.environ, "KAZ_NET": network or "", "KAZ_START": start.astimezone().isoformat() if start else "",
           "KAZ_END": (end or datetime.now()).astimezone().isoformat() if start else ""}
    proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", _ENCODED],
                          capture_output=True, text=True, encoding="utf-8", env=env, timeout=45,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode != 0:
        raise RuntimeError(f"data usage query failed: {proc.stderr.strip()[:300]}")
    data = json.loads(proc.stdout.strip() or '{"network": null}')
    if "apps" in data:
        merged: dict[str, int] = {}
        for row in data["apps"] or []:
            name = app_name(row.get("id") or "")
            merged[name] = merged.get(name, 0) + int(row.get("bytes") or 0)
        data["apps"] = sorted(merged.items(), key=lambda kv: -kv[1])
    return data


def human(n_bytes: float) -> str:
    mb = n_bytes / 1024 ** 2
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{mb:.0f} MB"
