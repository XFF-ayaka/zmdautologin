"""账号轮换调度：定时开始、循环执行、随时停止、随时跳过当前账号。"""
from __future__ import annotations

import asyncio
import datetime as dt
import sys
import time

from playwright.async_api import async_playwright

from .config import ROOT, Account, Config
from .flow import (AccountError, AccountSession, RateLimited, SkipRequested,
                   StopRequested)
from .state import StatusStore

TS_FMT = "%Y-%m-%d %H:%M:%S"


def parse_start_at(text: str, now: dt.datetime | None = None) -> dt.datetime:
    """解析定时开始时间：绝对时间或每天的 HH:MM（已过则顺延到明天）。"""
    now = now or dt.datetime.now()
    text = (text or "").strip()
    if not text:
        raise ValueError("定时时间为空")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S",
                "%Y/%m/%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return dt.datetime.strptime(text, fmt)
        except ValueError:
            pass
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            t = dt.datetime.strptime(text, fmt).time()
            target = now.replace(hour=t.hour, minute=t.minute, second=t.second, microsecond=0)
            if target <= now:
                target += dt.timedelta(days=1)
            return target
        except ValueError:
            pass
    raise ValueError(f"无法识别的定时时间: {text!r}（支持 HH:MM 或 YYYY-MM-DD HH:MM）")


class Runner:
    def __init__(self, cfg: Config, accounts: list[Account], log, *, once: bool = False,
                 start_at: str | None = None, status: StatusStore | None = None):
        self.cfg = cfg
        self.accounts = accounts
        self.log = log
        self.status = status or StatusStore()
        self.once = once
        # 命令行 --at 覆盖 config.start_at
        self.start_at = start_at if start_at is not None else cfg.start_at
        self.stop_event = asyncio.Event()
        self.stop_file = ROOT / cfg.stop_file
        self._stop_reason = ""
        # 跳过当前账号：SKIP 文件或控制台回车触发
        self.skip_event = asyncio.Event()
        self.skip_file = ROOT / cfg.skip_file

    # ---------- 停止 ----------
    def request_stop(self, reason: str = "") -> None:
        if not self.stop_event.is_set():
            self._stop_reason = reason
            self.log.info("收到停止请求%s", f"（{reason}）" if reason else "")
            self.status.update(state="stopping", message=reason or "stopped by user")
            self.stop_event.set()

    async def _watch_stop_file(self) -> None:
        while not self.stop_event.is_set():
            if self.stop_file.exists():
                self.request_stop(f"检测到停止文件 {self.stop_file.name}")
                return
            if self.skip_file.exists():
                try:
                    self.skip_file.unlink()
                except OSError:
                    pass
                if not self.skip_event.is_set():
                    self.log.info("检测到跳过文件 %s，将跳过当前账号", self.skip_file.name)
                self.skip_event.set()
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                pass

    async def _watch_console(self) -> None:
        """控制台模式：输入 skip 回车跳过当前账号；输入 quit 回车停止。"""
        try:
            if not sys.stdin or not sys.stdin.isatty():
                return
        except Exception:
            return
        loop = asyncio.get_running_loop()
        while not self.stop_event.is_set():
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:  # 控制台被关闭 / EOF
                return
            text = line.strip().lower()
            if text == "quit":
                self.request_stop("控制台输入 quit")
                return
            if text == "skip":
                if not self.skip_event.is_set():
                    self.log.info("收到控制台跳过请求，将跳过当前账号…")
                self.skip_event.set()
            elif text:
                self.log.info("未知命令「%s」（输入 skip 回车=跳过当前账号，输入 quit 回车=停止）", text)

    async def _sleep(self, seconds: float) -> None:
        """可被停止事件打断的等待。"""
        if seconds <= 0:
            return
        try:
            await asyncio.wait_for(self.stop_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    # ---------- 定时 ----------
    async def _wait_until_start(self) -> None:
        if not self.start_at:
            return
        target = parse_start_at(self.start_at)
        if target <= dt.datetime.now():
            self.log.warning("定时时间 %s 已过，立即开始", target.strftime(TS_FMT))
            return
        self.status.update(state="waiting", scheduled_start_at=target.strftime(TS_FMT))
        self.log.info("定时开始已设定：%s（还有 %s）", target.strftime(TS_FMT),
                      _fmt_delta((target - dt.datetime.now()).total_seconds()))
        last_notice = 0.0
        while True:
            if self.stop_event.is_set():
                return
            left = (target - dt.datetime.now()).total_seconds()
            if left <= 0:
                break
            if time.monotonic() - last_notice >= 60:
                self.log.info("距定时开始还有 %s", _fmt_delta(left))
                last_notice = time.monotonic()
            await self._sleep(min(left, 0.5))
        self.log.info("到达定时时间，开始执行")

    # ---------- 主流程 ----------
    async def run(self) -> int:
        # 清掉上一次运行遗留的停止/跳过标志，避免刚启动就被停或跳过
        for f in (self.stop_file, self.skip_file):
            try:
                if f.exists():
                    f.unlink()
            except OSError:
                pass
        watcher = asyncio.create_task(self._watch_stop_file())
        console = asyncio.create_task(self._watch_console())
        try:
            await self._wait_until_start()
            if self.stop_event.is_set():
                self.log.info("启动前已收到停止请求，退出")
                self.status.update(state="stopped", current_account=None, phase=None,
                                   message=self._stop_reason or "启动前停止")
                return 0
            self.status.update(state="running")
            self._log_plan()
            end_message = "全部完成"
            async with async_playwright() as pw:
                cycle = 0
                succeeded: set[str] = set()
                max_cycles = max(1, self.cfg.max_cycles)
                while not self.stop_event.is_set():
                    pending = [a for a in self.accounts if a.phone not in succeeded]
                    if not pending:
                        end_message = "全部账号成功"
                        self.log.info("全部 %d 个账号都已成功，结束运行", len(self.accounts))
                        break
                    if cycle >= max_cycles:
                        end_message = f"达到最大轮数 {max_cycles}"
                        self.log.info("已达到最大轮数 %d，结束运行；未成功账号：%s",
                                      max_cycles, "、".join(a.name for a in pending))
                        break
                    cycle += 1
                    self.status.update(cycle=cycle)
                    skipped = len(self.accounts) - len(pending)
                    self.log.info("==== 第 %d/%d 轮：本轮执行 %d 个账号%s ====",
                                  cycle, max_cycles, len(pending),
                                  f"（跳过已成功的 {skipped} 个）" if skipped else "")
                    ok_count = 0
                    limited_count = 0
                    skipped_count = 0
                    for account in pending:
                        if self.stop_event.is_set():
                            break
                        result = await self._run_account(pw, account)
                        if result == "ok":
                            ok_count += 1
                            succeeded.add(account.phone)
                        elif result == "rate_limited":
                            limited_count += 1
                        elif result == "skipped":
                            skipped_count += 1
                        if self.stop_event.is_set():
                            break
                        await self._sleep(self.cfg.cycle_delay_seconds)
                    if self.stop_event.is_set():
                        break
                    self.log.info("第 %d 轮结束：本轮成功 %d 个%s；累计成功 %d/%d",
                                  cycle, ok_count,
                                  f"，手动跳过 {skipped_count} 个" if skipped_count else "",
                                  len(succeeded), len(self.accounts))
                    if self.once:
                        self.log.info("--once：完成一轮账号后退出")
                        break
                    if not self.cfg.loop_accounts:
                        self.log.info("loop_accounts=false：完成一轮账号后退出")
                        break
                    if limited_count and ok_count == 0:
                        wait = self.cfg.rate_limit_round_cooldown_seconds
                        self.log.warning("本轮没有账号成功（%d 个被网易限流），等待 %d 秒后再开始下一轮",
                                         limited_count, wait)
                        self.status.update(phase=f"限流冷却 {wait}s")
                        await self._sleep(wait)
            self.status.update(state="stopped", current_account=None, phase=None,
                               message=self._stop_reason or end_message)
            return 0
        except asyncio.CancelledError:
            self.status.update(state="stopped", current_account=None, phase=None,
                               message="收到中断信号（Ctrl+C）")
            self.log.info("已中断，正在清理")
            raise
        finally:
            watcher.cancel()
            console.cancel()
            for t in (watcher, console):
                try:
                    await t
                except (asyncio.CancelledError, Exception):
                    pass

    def _log_plan(self) -> None:
        def _label(a: Account) -> str:
            extra = f"，{a.game_title}" if a.game_title else ""
            return f"{a.name}({a.masked_phone}{extra})"
        names = "、".join(_label(a) for a in self.accounts)
        self.log.info("开始运行：共 %d 个账号 [%s]", len(self.accounts), names)
        self.log.info("默认游戏：%s；进入游戏后停留 %d 秒；浏览器：%s",
                      self.cfg.game_title, self.cfg.stay_seconds,
                      "后台（headless）" if self.cfg.headless else "显示窗口")
        if self.cfg.loop_accounts:
            self.log.info("最多执行 %d 轮；某个账号成功后，后面的轮次跳过它", self.cfg.max_cycles)
        else:
            self.log.info("只跑一轮（loop_accounts=false 或 --once）")
        self.log.info("随时停止：按 Ctrl+C，或执行  python main.py stop")
        self.log.info("跳过当前账号：运行中输入 skip 回车，或执行  python main.py skip")

    async def _run_account(self, pw, account: Account) -> str:
        """跑一个账号；返回 ok / failed / rate_limited / skipped / stopped。"""
        attempts = max(1, self.cfg.retries_per_account + 1)
        for attempt in range(1, attempts + 1):
            if self.stop_event.is_set():
                return "stopped"
            self.log.info("===== 账号「%s」(%s)  第 %d/%d 次 =====",
                          account.name, account.masked_phone, attempt, attempts)
            self.status.update(current_account=account.name, phase="starting")
            session = AccountSession(
                pw, self.cfg, account, self.log,
                on_phase=lambda phase, a=account: self._set_phase(a, phase),
            )
            try:
                message = await session.run(self.stop_event, self.skip_event)
                self.log.info("账号「%s」本轮完成：%s", account.name, message)
                self.status.account_result(account.name, account.masked_phone, True, message)
                return "ok"
            except SkipRequested:
                # 用户要求跳过：不再重试这个账号，清掉标志后直接换下一个
                self.skip_event.clear()
                self.log.info("账号「%s」已按用户要求跳过，切换下一个账号", account.name)
                self.status.account_result(account.name, account.masked_phone, False,
                                           "用户手动跳过")
                return "skipped"
            except StopRequested:
                self.status.account_result(account.name, account.masked_phone, False, "手动停止")
                return "stopped"
            except RateLimited as e:
                # flow 内部已经等待冷却重试过；仍被限流就跳过该账号，避免越点越封
                self.log.warning("账号「%s」被网易限流：%s（跳过该账号，稍后重跑）", account.name, e)
                self.status.account_result(account.name, account.masked_phone, False, str(e))
                return "rate_limited"
            except AccountError as e:
                self.log.error("账号「%s」失败：%s", account.name, e)
                self.status.account_result(account.name, account.masked_phone, False, str(e))
                if attempt < attempts:
                    await self._sleep(self.cfg.cycle_delay_seconds)
            except Exception as e:  # noqa: BLE001
                self.log.exception("账号「%s」出现未预期错误：%s", account.name, e)
                self.status.account_result(account.name, account.masked_phone, False,
                                           f"{type(e).__name__}: {e}")
                if attempt < attempts:
                    await self._sleep(self.cfg.cycle_delay_seconds)
        return "failed"

    def _set_phase(self, account: Account, phase: str) -> None:
        if not self.stop_event.is_set():
            self.status.update(current_account=account.name, phase=phase)


def _fmt_delta(seconds: float) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} 小时 {m} 分 {s} 秒"
    if m:
        return f"{m} 分 {s} 秒"
    return f"{s} 秒"
