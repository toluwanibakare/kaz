"""Windows named-pipe IPC: the daemon control channel and the HUD bridge, over real pipes."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import uuid

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows named pipes")


def _pipe() -> str:
    return "\\\\.\\pipe\\kaz-test-" + uuid.uuid4().hex


def test_ipc_path_is_named_pipe_on_windows():
    from app.core.ipc import ipc_path

    assert ipc_path("kaz-ai") == "\\\\.\\pipe\\kaz-ai"


async def test_control_round_trip_over_pipe(monkeypatch):
    from app.core import control

    monkeypatch.setattr(control, "SOCK_PATH", _pipe())
    seen = []

    async def handler(cmd):
        seen.append(cmd)
        return "ok " + cmd

    server = await control.serve(handler)
    try:
        reply = await asyncio.to_thread(control.send_command, "status")
    finally:
        server.close()
    assert seen == ["status"]
    assert reply == "ok status"


def test_control_returns_none_without_daemon(monkeypatch):
    from app.core import control

    monkeypatch.setattr(control, "SOCK_PATH", _pipe())
    assert control.send_command("status", timeout=0.5) is None


# Same server shape as ui/main.js startSocket(). The HUD server is Node (libuv), and an asyncio pipe
# server is not a faithful stand-in: it drops clients that write and close before it accepts them.
_NODE_HUD = r"""
const net = require("net");
// Exit once the expected number of lines has arrived (a fixed lifetime dropped late messages on a busy CPU),
// with a safety cap so a lost message fails the test instead of hanging it.
const want = Number(process.argv[2]);
let got = 0;
const s = net.createServer((c) => {
  c.setEncoding("utf8");
  c.on("data", (d) => { process.stdout.write(d); got += d.split("\n").length - 1; if (got >= want) process.stdout.write("", () => process.exit(0)); });
  c.on("error", () => {});
});
s.listen(process.argv[1], () => console.error("READY"));
setTimeout(() => process.exit(0), 30000);
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node, like the HUD")
def test_bridge_burst_reaches_node_hud(monkeypatch):
    from app.ui import bridge

    name = _pipe()
    monkeypatch.setattr(bridge, "SOCK_PATH", name)
    monkeypatch.setattr(bridge, "_level_pipe", None)
    # The test checks that busy-pipe retries deliver every message, not the 0.2 s budget the live HUD gets:
    # on a loaded CPU a send can need longer than that to find a free pipe instance.
    real_open = bridge.open_pipe
    monkeypatch.setattr(bridge, "open_pipe", lambda path, mode, timeout: real_open(path, mode, max(timeout, 5.0)))
    hud = subprocess.Popen(["node", "-e", _NODE_HUD, name, "52"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert hud.stderr.readline().strip() == "READY"
        # A burst of one-shot sends outruns the HUD's waiting pipe instances; all must still land.
        assert all(bridge.send_reply(str(i)) for i in range(50))
        assert bridge.send_level(0.5) and bridge.send_level(0.25)  # second one reuses the open pipe
        bridge._level_pipe.close()
        bridge._level_pipe = None
        out, _ = hud.communicate(timeout=40)
    finally:
        hud.kill()
    lines = [json.loads(x) for x in out.splitlines()]
    assert sorted(int(x["text"]) for x in lines if x["type"] == "reply") == list(range(50))
    assert [x["v"] for x in lines if x["type"] == "level"] == [0.5, 0.25]


def test_bridge_returns_false_without_hud(monkeypatch):
    from app.ui import bridge

    monkeypatch.setattr(bridge, "SOCK_PATH", _pipe())
    monkeypatch.setattr(bridge, "_level_pipe", None)
    assert bridge.send({"type": "reply", "text": "x"}) is False
    assert bridge.send_level(0.1) is False
