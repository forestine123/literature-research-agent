"""在 Windows 上验证控制进程退出后，服务会收到正常退出请求。"""

import subprocess
import sys
from time import monotonic, sleep
from types import SimpleNamespace

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="仅 Windows 脚本使用控制台进程句柄")
def test_console_exit_requests_shutdown(monkeypatch):
    from litresearch.workbench.windows_console import console_owner

    monkeypatch.setattr(sys, "stdin", None)
    server = SimpleNamespace(should_exit=False)
    with subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read()"],
        stdin=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as owner:
        with console_owner(server, owner.pid):
            assert not server.should_exit
            owner.stdin.close()
            assert owner.wait(timeout=5) == 0
            deadline = monotonic() + 3
            while not server.should_exit and monotonic() < deadline:
                sleep(0.02)
            assert server.should_exit
