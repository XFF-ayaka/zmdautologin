# -*- coding: utf-8 -*-
"""模拟测试：运行中手动跳过当前账号（SKIP 文件 / 控制台回车 / SkipRequested 处理）。"""
import asyncio
import sys

sys.path.insert(0, r"D:\autologin")

from autologin.config import Config, Account
from autologin.flow import AccountSession, SkipRequested
from autologin.runner import Runner


class FakeLog:
    def __init__(self):
        self.lines = []

    def info(self, fmt, *a):
        self.lines.append("[info] " + (fmt % a if a else fmt))
        print(self.lines[-1])

    def warning(self, fmt, *a):
        self.lines.append("[warn] " + (fmt % a if a else fmt))
        print(self.lines[-1])

    def error(self, fmt, *a):
        self.lines.append("[err] " + (fmt % a if a else fmt))
        print(self.lines[-1])

    def exception(self, fmt, *a):
        self.warning(fmt, *a)


async def test_pause_wakes_on_skip():
    """_pause 在 skip 事件置位后应立刻以 SkipRequested 打断，而不是等满 30 秒。"""
    s = AccountSession(None, Config(), Account(name="t", phone="13300000000", password="x"), FakeLog())
    s.stop = asyncio.Event()
    s.skip = asyncio.Event()
    s.skip.set()
    try:
        await asyncio.wait_for(s._pause(30), timeout=3)
    except SkipRequested:
        print("[PASS] _pause 被 skip 立刻打断")
        return
    except asyncio.TimeoutError:
        raise AssertionError("skip 置位后 _pause 没有被打断")
    raise AssertionError("skip 置位后 _pause 正常返回了，没有抛 SkipRequested")


async def test_pause_not_broken_by_clear_skip():
    """skip 未置位时 _pause 应正常睡满。"""
    s = AccountSession(None, Config(), Account(name="t", phone="13300000000", password="x"), FakeLog())
    s.stop = asyncio.Event()
    s.skip = asyncio.Event()
    await asyncio.wait_for(s._pause(0.3), timeout=3)
    print("[PASS] _pause 正常睡满")


async def test_runner_skip_account():
    """_run_account 收到 SkipRequested 应返回 skipped、清掉 skip_event，且不重试。"""
    calls = []

    class FakeSession:
        def __init__(self, pw, cfg, account, log, on_phase=None):
            self.account = account

        async def run(self, stop, skip=None):
            calls.append(self.account.name)
            if self.account.name == "A":
                skip.set()
                raise SkipRequested()
            return "完成"

    import autologin.runner as runner_mod
    orig = runner_mod.AccountSession
    runner_mod.AccountSession = FakeSession
    try:
        cfg = Config(retries_per_account=2, cycle_delay_seconds=0)
        accounts = [Account(name="A", phone="13300000001", password="x"),
                    Account(name="B", phone="13300000002", password="x")]
        r = Runner(cfg, accounts, FakeLog())
        assert await r._run_account(None, accounts[0]) == "skipped"
        assert not r.skip_event.is_set(), "处理后应清掉 skip_event"
        assert await r._run_account(None, accounts[1]) == "ok"
        assert calls == ["A", "B"], f"A 被跳过后不应重试，实际调用 {calls}"
        print("[PASS] runner 跳过账号并继续下一个（不重试）")
    finally:
        runner_mod.AccountSession = orig


async def test_skip_file_watcher():
    """SKIP 文件出现应触发 skip_event 并删除文件；STOP 优先级不变。"""
    import tempfile
    cfg = Config(stop_file="STOP", skip_file="SKIP")
    r = Runner(cfg, [], FakeLog())
    task = asyncio.create_task(r._watch_stop_file())
    try:
        r.skip_file.write_text("skip\n", encoding="utf-8")
        for _ in range(40):
            await asyncio.sleep(0.05)
            if r.skip_event.is_set():
                break
        assert r.skip_event.is_set(), "SKIP 文件应触发 skip_event"
        assert not r.skip_file.exists(), "SKIP 文件应被清理"
        print("[PASS] SKIP 文件触发跳过")
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


class FakeStdin:
    def __init__(self, lines):
        self._it = iter(lines)

    def isatty(self):
        return True

    def readline(self):
        try:
            return next(self._it)
        except StopIteration:
            return ""


async def test_console_commands():
    """控制台命令：skip 回车=跳过当前账号；quit 回车=停止；其它输入只提示不动作。"""
    import sys
    import autologin.runner as runner_mod

    old_stdin = sys.stdin
    sys.stdin = FakeStdin(["skip\n", "hello\n", "quit\n", "skip\n"])
    try:
        r = Runner(Config(), [], FakeLog())
        await asyncio.wait_for(r._watch_console(), timeout=3)
        assert r.skip_event.is_set(), "输入 skip 回车应触发跳过"
        assert r.stop_event.is_set(), "输入 quit 回车应停止"
        assert r._stop_reason == "控制台输入 quit", r._stop_reason
        print("[PASS] 控制台 skip/quit 命令")
    finally:
        sys.stdin = old_stdin


async def test_console_bare_enter_ignored():
    """单独按回车（空行）不再触发跳过。"""
    import sys
    import autologin.runner as runner_mod

    old_stdin = sys.stdin
    sys.stdin = FakeStdin(["\n", "\n", ""])
    try:
        r = Runner(Config(), [], FakeLog())
        await asyncio.wait_for(r._watch_console(), timeout=3)
        assert not r.skip_event.is_set(), "空回车不应触发跳过"
        assert not r.stop_event.is_set(), "空回车不应停止"
        print("[PASS] 空回车被忽略")
    finally:
        sys.stdin = old_stdin


async def main():
    await test_pause_wakes_on_skip()
    await test_pause_not_broken_by_clear_skip()
    await test_runner_skip_account()
    await test_skip_file_watcher()
    await test_console_commands()
    await test_console_bare_enter_ignored()
    print("--- 全部用例通过 ---")


asyncio.run(main())
