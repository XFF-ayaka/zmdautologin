# -*- coding: utf-8 -*-
"""模拟测试：加载页误判修复 + 4分钟加载循环逻辑（等待时间缩短便于测试）。"""
import asyncio
import sys
import time

sys.path.insert(0, r"D:\autologin")

from autologin.config import Config, Account
from autologin.flow import AccountSession


# ---------- _looks_loading 单元用例（来自实跑日志的真实 OCR 文本） ----------
cases = [
    ("终末 TIPS: 塔卫二常识 寂语修会是由拉特兰派遣至塔卫二的技术研修组织，当前 着力于研究A文明的D JNOW LOADING...", True),
    ("终末 TIPS: 塔卫二常识 寂语修会是由拉特兰派遣至塔卫二的技术研修组织，当前 着力于研究A文明的D", True),  # OCR 漏读 LOADING
    ("终末 TIPS: 塔卫二常识 … L0ADING..", True),          # O 读成 0
    ("公告 CADPA 适龄提示 //正在加载资源， 过程不消耗流量", True),
    ("公告 CADPA 适龄提示 //正在清理废弃资源", True),
    ("NOW LOADING", True),
    ("loading", True),
    ("探索 枢纽区 四号谷地 重建家园·其三 前往谈剑堂，准备进行点火仪式", False),
    ("探索 重建家园·其三 2400 前往谈剑堂 雀115 激发 》右键", False),
    ("", False),
]
ok = True
for text, want in cases:
    got = AccountSession._looks_loading(text)
    mark = "PASS" if got == want else "FAIL"
    if got != want:
        ok = False
    print(f"[{mark}] {got} <- {text[:40]!r}")
assert ok, "_looks_loading 有用例失败"
print("--- _looks_loading 全部通过 ---")


class FakeLog:
    def info(self, fmt, *a):
        try:
            print("  [info]", fmt % a if a else fmt)
        except Exception:
            print("  [info]", fmt, a)

    def warning(self, fmt, *a):
        print("  [warn]", fmt, a)

    def debug(self, *a):
        pass


class FakeSession(AccountSession):
    """不启动浏览器，用脚本化的帧序列驱动 _enter_game；帧耗尽后重复最后一帧（模拟持续 OCR）。"""

    def __init__(self, frames, cfg):
        super().__init__(pw=None, cfg=cfg,
                         account=Account(name="t", phone="13300000000", password="x"),
                         log=FakeLog())
        self.frames = list(frames)
        self.taps = 0
        self.waited = 0.0

    async def _ocr_lines(self):
        if self.frames:
            return self.frames.pop(0)
        return self.last_frame

    async def _ocr_items(self):
        return []

    async def _tap(self, rx, ry):
        self.taps += 1

    async def _pause(self, s):
        self.waited += s
        await asyncio.sleep(0)  # 让出事件循环，避免空转


async def run_case(name, frames, wait_seconds, timeout):
    cfg = Config(enter_timeout_seconds=timeout, loading_wait_seconds=wait_seconds, loading_taps=3)
    s = FakeSession(frames, cfg)
    s.last_frame = frames[-1]
    t0 = time.monotonic()
    try:
        await s._enter_game()
        result = "entered"
    except Exception as e:
        result = f"error: {e}"
    print(f"[{name}] result={result}  taps={s.taps}  fake_wait={s.waited:.0f}s  real={time.monotonic() - t0:.2f}s")
    return result, s


TITLE = ["点击任意位置继续"]
BOOT_LOAD = ["公告 CADPA 适龄提示 //正在加载资源， 过程不消耗流量"]
TIPS_NO_LOADING = ["终末 TIPS: 塔卫二常识 寂语修会是由拉特兰派遣至塔卫二的技术研修组织，当前着力于研究A文明的D"]  # OCR 漏读 LOADING
GAME_A = ["探索 枢纽区 四号谷地 重建家园·其三 前往谈剑堂，准备进行点火仪式 便捷存取站 激发"]
GAME_B = ["探索 枢纽区 四号谷地 重建家园·其三 前往谈剑堂，准备进行点火仪式 便捷存取站 激发 谷地调度券"]
POPUP = ["行军者的报到 5天4小时 馈赠活动 参与活动可获得奖励 前往参与"]


async def main():
    # 用例1（核心回归）：静态 TIPS 加载页漏读 LOADING，连续多帧相同 —— 修复前会被误判为已进入
    frames = [TIPS_NO_LOADING] * 5 + [GAME_A, GAME_B, GAME_A, GAME_B, GAME_A, GAME_B]
    result, s = await run_case("用例1 漏读LOADING的静态加载页", frames, wait_seconds=5, timeout=60)
    assert result == "entered", result
    assert s.taps >= 15, f"加载页期间应每轮点 3 次屏幕，实际 {s.taps}"

    # 用例2：正常流程（点击任意位置继续 → 加载 → 弹窗 → 游戏）
    frames = [TITLE, TITLE, BOOT_LOAD, BOOT_LOAD, POPUP, POPUP, GAME_A, GAME_B, GAME_A]
    result, _ = await run_case("用例2 正常流程", frames, wait_seconds=5, timeout=60)
    assert result == "entered", result

    # 用例3：加载页一直不消失 → 超时报错，且等待期间按轮点击屏幕
    frames = [TIPS_NO_LOADING] * 100
    result, s = await run_case("用例3 一直加载到超时", frames, wait_seconds=5, timeout=15)
    assert result.startswith("error"), result
    assert s.taps >= 3, f"加载等待后应点击屏幕，实际 {s.taps}"

    # 用例4：游戏画面一直动态变化（复核两次不同）→ 应判定进入而不是死等
    dy = ["探索 重建家园·其三 前往谈剑堂 甲二型 电 便捷存取站 激发 虫肉 ×1",
          "战斗 前往北部禁区 空甲型电 深度0.0865 激发 旧供水设施",
          "枢纽区 深度0.0865 台115 获得 激发 右键 供水"]
    frames = dy * 10
    result, _ = await run_case("用例4 动态游戏画面", frames, wait_seconds=5, timeout=60)
    assert result == "entered", result

    print("--- 全部用例通过 ---")


asyncio.run(main())
