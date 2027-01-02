"""单个账号在 cg.163.com 上的完整流程：登录 → 启动云终末地 → 等待进入游戏 → 停留 → 退出。"""
from __future__ import annotations

import asyncio
import random
import time
from typing import Callable, Optional
from urllib.parse import quote

from playwright.async_api import BrowserContext, Page, TimeoutError as PWTimeoutError

from . import screen
from .config import Account, Config, ROOT

PROFILE_ROOT = ROOT / "profiles"
SCREEN_DIR = ROOT / "logs" / "screens"
SEARCH_URL = "https://cg.163.com/#/search?key=" + quote("终末地")
GAME_URL_MARK = "run.html"


class AccountError(RuntimeError):
    """账号流程失败（可重试）。"""


class RateLimited(AccountError):
    """网易接口提示操作频繁。"""


class StopRequested(Exception):
    """收到手动停止请求。"""


class SkipRequested(Exception):
    """收到跳过当前账号的请求（停止整体运行用 StopRequested）。"""


class AccountSession:
    def __init__(self, pw, cfg: Config, account: Account, log,
                 on_phase: Optional[Callable[[str], None]] = None):
        self.pw = pw
        self.cfg = cfg
        self.account = account
        self.log = log
        self.on_phase = on_phase or (lambda _p: None)
        self.stop: asyncio.Event = asyncio.Event()
        # 跳过当前账号事件（由 Runner 注入；run() 里未提供时为 None，即不可跳过）
        self.skip: asyncio.Event | None = None
        self.shot_dir = SCREEN_DIR / account.profile_key()
        self._shot_seq = 0
        self.ctx: BrowserContext | None = None
        self.page: Page | None = None
        # 这个账号要启动的游戏（搜索页里的完整标题）：账号里单独指定则用账号的，否则用配置默认
        self.game_title = (account.game_title or cfg.game_title).strip()

    # ------------------------------------------------------------------ 基础工具
    def phase(self, label: str) -> None:
        self.on_phase(label)

    def _check_stop(self) -> None:
        if self.stop.is_set():
            raise StopRequested()
        if self.skip is not None and self.skip.is_set():
            raise SkipRequested()

    async def _pause(self, seconds: float) -> None:
        """可被停止/跳过事件打断的等待。"""
        self._check_stop()
        stop_t = asyncio.ensure_future(self.stop.wait())
        skip_t = (asyncio.ensure_future(self.skip.wait())
                  if self.skip is not None else None)
        tasks = {stop_t, skip_t} if skip_t is not None else {stop_t}
        try:
            end = time.monotonic() + seconds
            while True:
                left = end - time.monotonic()
                if left <= 0:
                    return
                await asyncio.wait(tasks, timeout=min(0.25, left),
                                   return_when=asyncio.FIRST_COMPLETED)
                self._check_stop()
        finally:
            stop_t.cancel()
            if skip_t is not None:
                skip_t.cancel()

    async def _shot(self, name: str) -> None:
        try:
            if self.page is None or self.page.is_closed():
                return
            self.shot_dir.mkdir(parents=True, exist_ok=True)
            self._shot_seq += 1
            path = self.shot_dir / f"{time.strftime('%H%M%S')}_{self._shot_seq:02d}_{name}.png"
            await self.page.screenshot(path=str(path))
        except Exception:
            pass

    async def _tap(self, rx: float, ry: float) -> None:
        page = await self._ensure_page()
        vp = page.viewport_size or {"width": self.cfg.viewport_width,
                                    "height": self.cfg.viewport_height}
        await page.mouse.click(vp["width"] * rx, vp["height"] * ry)

    # ------------------------------------------------------------------ 浏览器
    async def _launch(self, profile_dir) -> BrowserContext:
        profile_dir.mkdir(parents=True, exist_ok=True)
        kwargs = dict(
            user_data_dir=str(profile_dir),
            headless=self.cfg.headless,
            viewport={"width": self.cfg.viewport_width, "height": self.cfg.viewport_height},
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            args=[
                "--disable-blink-features=AutomationControlled",
                "--mute-audio",
            ],
        )
        if self.cfg.browser_channel:
            kwargs["channel"] = self.cfg.browser_channel
        last_err: Exception | None = None
        for attempt in range(2):
            try:
                return await self.pw.chromium.launch_persistent_context(**kwargs)
            except Exception as e:  # profile 被上次残留锁住时清理再试一次
                last_err = e
                if attempt == 0:
                    for lock in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
                        try:
                            (profile_dir / lock).unlink()
                        except OSError:
                            pass
                    await asyncio.sleep(1.0)
        raise AccountError(f"启动浏览器失败：{last_err}")

    async def _open_browser(self) -> Page:
        """（重新）启动该账号专属浏览器并返回页面。"""
        profile = PROFILE_ROOT / self.account.profile_key()
        old = self.ctx
        self.ctx = None
        if old is not None:
            await self._close(old)
        self.ctx = await self._launch(profile)
        self.page = self.ctx.pages[0] if self.ctx.pages else await self.ctx.new_page()
        return self.page

    async def _ensure_page(self) -> Page:
        """页面被关掉（用户关窗口、浏览器崩溃等）时自动重新拉起。"""
        if self.ctx is None or self.page is None or self.page.is_closed() or not self.ctx.pages:
            self.log.warning("浏览器页面已关闭，重新打开浏览器")
            return await self._open_browser()
        return self.page

    async def _close(self, ctx: BrowserContext | None) -> None:
        if ctx is None:
            return
        try:
            await ctx.close()
        except Exception:
            pass

    # ------------------------------------------------------------------ 页面判定
    async def _is_logged_in(self) -> bool:
        """登录态保存在 localStorage 的 NCG-token 里。"""
        try:
            page = await self._ensure_page()
            token = await page.evaluate(
                "() => { try { return localStorage.getItem('NCG-token'); } catch (e) { return null; } }")
            return bool(token)
        except Exception:
            return False

    async def _read_toast(self) -> str:
        try:
            page = await self._ensure_page()
            return await page.evaluate(
                """() => {
                    const cand = [...document.querySelectorAll('div, span, p')].filter(e =>
                        e.children.length === 0 && e.offsetParent !== null &&
                        /操作频繁|稍后再试|密码错误|账号或密码|账号不存在|未注册|已锁定|被冻结|操作失败|验证失败|格式不正确|请先同意/.test(e.innerText || ''));
                    return cand.length ? cand[cand.length - 1].innerText.trim().slice(0, 100) : '';
                }"""
            )
        except Exception:
            return ""

    async def _quota_exhausted(self) -> bool:
        """页面是否弹出了「您今日的免费时长已用光」提示。"""
        try:
            page = await self._ensure_page()
            return await page.evaluate(
                "() => { const t = document.body ? document.body.innerText : ''; "
                "return t.includes('免费时长已用光') || t.includes('免费时长已用完'); }")
        except Exception:
            return False

    async def _has_captcha(self) -> bool:
        try:
            page = await self._ensure_page()
            if await page.locator(
                '.yidun_modal, .yidun, [class*="yidun"], [id*="yidun"], [class*="captcha"], iframe[src*="captcha"]'
            ).count() > 0:
                return True
            for f in page.frames:
                u = f.url or ""
                if any(k in u for k in ("captcha", "dun.163", "yidun", "verify")):
                    return True
        except Exception:
            pass
        return False

    # ------------------------------------------------------------------ 打开搜索页
    async def _open_search(self) -> None:
        self.phase("打开 cg.163.com")
        page = await self._ensure_page()
        # 同一 URL（hash 路由）直接 goto 不一定真正重新加载；先跳 about:blank 强制刷新，
        # 避免限流重试时残留的登录弹窗遮罩把卡片挡住
        try:
            if page.url.startswith("https://cg.163.com"):
                await page.goto("about:blank", timeout=15000)
        except Exception:
            pass
        await page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=60000)
        await self._pause(3.0)
        await self._dismiss_popup()
        try:
            await self._card().wait_for(state="visible", timeout=15000)
        except PWTimeoutError:
            await self._dismiss_popup()
            await page.wait_for_timeout(1500)
            await self._card().wait_for(state="visible", timeout=10000)
        self._check_stop()

    async def _dismiss_popup(self) -> None:
        """关闭首页的广告弹窗（button.slide-close）。"""
        for _ in range(3):
            try:
                page = await self._ensure_page()
                btn = page.locator("button.slide-close").first
                if await btn.is_visible(timeout=600):
                    await btn.click(timeout=2000)
                    await self._pause(0.4)
                    continue
            except StopRequested:
                raise
            except Exception:
                pass
            break

    def _card(self):
        page = self.page
        return page.locator("li.searchitem").filter(has_text=self.game_title).first

    async def _click_if_visible(self, text: str, timeout: float = 0.8) -> bool:
        try:
            page = await self._ensure_page()
            loc = page.get_by_text(text, exact=True).first
            if await loc.is_visible(timeout=int(timeout * 1000)):
                await loc.click(timeout=3000)
                return True
        except Exception:
            pass
        return False

    # ------------------------------------------------------------------ 登录
    async def _login(self) -> None:
        self.phase("登录")
        attempts = max(1, self.cfg.login_rate_limit_retries + 1)
        for attempt in range(1, attempts + 1):
            try:
                await self._login_once()
                self.log.info("登录成功（%s）", self.account.masked_phone)
                return
            except RateLimited as e:
                if attempt >= attempts:
                    raise
                wait = self.cfg.rate_limit_cooldown_seconds
                self.log.warning("网易提示「%s」，%d 秒后重试登录（%d/%d）", e, wait, attempt, attempts)
                self.phase(f"限流冷却 {wait}s")
                await self._pause(wait)
                # 缓冲时间过后重新打开页面再试
                await self._ensure_page()
                await self._open_search()

    async def _login_once(self) -> None:
        page = await self._ensure_page()
        # 1) 点「秒玩」触发登录弹窗
        await self._dismiss_popup()
        await self._card().locator(".g-Btn").first.click(timeout=8000)
        modal = page.locator(".cofirm.login")
        try:
            await modal.wait_for(state="visible", timeout=15000)
        except PWTimeoutError:
            if await self._is_logged_in():
                return
            raise AccountError("点击秒玩后没有出现登录弹窗")
        await self._pause(1.0)

        # 2) 填手机号
        tel = page.locator('div.login-phone input[type="tel"]:visible').first
        try:
            await tel.click(timeout=5000)
        except PWTimeoutError:
            raise AccountError("登录弹窗里找不到手机号输入框")
        await tel.fill("")
        await page.keyboard.type(self.account.phone, delay=30)
        await self._pause(0.4)

        # 3) 切到密码登录（该接口有频率限制：短时间内调用过多会提示「操作频繁」）
        await page.locator("div.login-phone .login-type-entry:visible").first.click(timeout=5000)
        pwd = page.locator('div.password-login input[type="password"]:visible').first
        deadline = time.monotonic() + 20
        while True:
            self._check_stop()
            try:
                if await pwd.count() > 0 and await pwd.is_visible():
                    break
            except Exception:
                pass
            toast = await self._read_toast()
            if toast:
                if "频繁" in toast or "稍后" in toast:
                    raise RateLimited(toast)
                raise AccountError(f"登录失败：{toast}")
            if time.monotonic() > deadline:
                raise AccountError("点击「密码登录」后没有出现密码输入框")
            await self._pause(0.3)

        # 4) 填密码
        await self._pause(0.4)
        await pwd.click(timeout=5000)
        await page.keyboard.type(self.account.password, delay=30)
        await self._pause(0.3)

        # 5) 提交（首次会弹用户协议确认，需要点「同意」后再点一次「登录」）
        submit = page.locator("div.password-login button[type=submit]").first
        await submit.click(timeout=5000)
        await self._pause(0.9)

        agree = page.get_by_text("同意", exact=True).last
        try:
            if await agree.is_visible(timeout=1200):
                await agree.click(timeout=3000)
                self.log.info("已同意用户协议")
                await self._pause(0.6)
                if await submit.is_visible():
                    await submit.click(timeout=5000)
        except Exception:
            pass

        # 6) 等登录结果：localStorage 里出现 NCG-token 即为登录成功
        self.phase("等待登录结果")
        deadline = time.monotonic() + self.cfg.login_timeout_seconds
        captcha_deadline: float | None = None
        captcha_noted = False
        while time.monotonic() < deadline:
            self._check_stop()
            if await self._is_logged_in():
                await self._pause(1.0)
                return
            if await self._has_captcha():
                if self.cfg.headless or self.cfg.manual_timeout_seconds <= 0:
                    await self._shot("captcha_needed")
                    raise AccountError("登录出现安全验证（滑块/验证码）：请用显示窗口模式（headless=false）再试，并手动完成验证")
                if not captcha_noted:
                    captcha_noted = True
                    captcha_deadline = time.monotonic() + self.cfg.manual_timeout_seconds
                    self.log.warning("出现安全验证：请在浏览器窗口中手动完成（最长等待 %d 秒）",
                                     self.cfg.manual_timeout_seconds)
                    self.phase("等待人工验证")
                elif captcha_deadline and time.monotonic() > captcha_deadline:
                    await self._shot("captcha_timeout")
                    raise AccountError("安全验证等待超时")
            toast = await self._read_toast()
            if toast:
                if "频繁" in toast or "稍后" in toast:
                    raise RateLimited(toast)
                raise AccountError(f"登录失败：{toast}")
            await self._pause(1.0)

        await self._shot("login_timeout")
        raise AccountError("等待登录超时")

    # ------------------------------------------------------------------ 启动游戏
    async def _launch_and_stay(self) -> None:
        await self._start_game()
        await self._dismiss_checkin()
        await self._enter_game()

        await self._random_taps_in_game()

        stay = (self.account.stay_seconds if self.account.stay_seconds is not None
                else self.cfg.stay_seconds)
        self.log.info("已进入游戏画面，停留 %d 秒", stay)
        self.phase(f"游戏中停留 {stay}s")
        await self._pause(stay)

        if not await self._exit_game():
            self.log.warning("没有找到「退出游戏」菜单（可能还在加载画面），已直接关闭浏览器，云端会话稍后会自动回收")

    async def _random_taps_in_game(self) -> None:
        """进入游戏后，先在游戏画面内随机点若干下（每下间隔随机 1~5 秒），再点「领取 / 一键领取」。"""
        lo = max(1, self.cfg.random_taps_min)
        hi = max(lo, self.cfg.random_taps_max)
        count = random.randint(lo, hi)
        page = await self._ensure_page()
        vp = page.viewport_size or {"width": self.cfg.viewport_width,
                                    "height": self.cfg.viewport_height}
        self.log.info("进入游戏后将在画面随机点击 %d 次（每下间隔随机 1~5 秒）", count)
        for i in range(count):
            self._check_stop()
            rx = random.uniform(0.15, 0.85)
            ry = random.uniform(0.15, 0.78)
            x, y = int(vp["width"] * rx), int(vp["height"] * ry)
            await page.mouse.click(x, y)
            self.log.info("  随机点击 %d/%d：(%d, %d)", i + 1, count, x, y)
            if i < count - 1:
                await self._pause(random.uniform(1, 5))
        # 随机点击完成后，再点画面上出现的「领取 / 一键领取」按钮（可能连续出现多个）
        for _ in range(3):
            self._check_stop()
            if not await self._try_tap_claim():
                break

    async def _ocr_items(self) -> list[dict]:
        """截屏并 OCR，返回带坐标的文字框列表（坐标基于截图，中心点为 cx/cy）。"""
        page = await self._ensure_page()
        self.shot_dir.mkdir(parents=True, exist_ok=True)
        path = self.shot_dir / "_ocr_current.png"
        await page.screenshot(path=str(path))
        return await asyncio.to_thread(screen.recognize_items, path)

    @staticmethod
    def _find_claim_button(items: list[dict]) -> dict | None:
        """在 OCR 结果里找「一键领取 / 领取」按钮，优先一键领取。"""
        def norm(text: str) -> str:
            return text.replace(" ", "").replace("\u3000", "")

        for it in items:
            t = norm(it["text"])
            if ("一键领取" in t or "键领取" in t) and "已领取" not in t:
                return it
        for it in items:
            t = norm(it["text"])
            if t in ("领取", "立即领取", "点击领取", "领取奖励", "领取奖励。"):
                return it
        return None

    async def _tap_ocr_item(self, item: dict) -> None:
        """点击一个 OCR 文字框的中心（截图坐标按比例换算到页面坐标）。"""
        page = await self._ensure_page()
        vp = page.viewport_size or {"width": self.cfg.viewport_width,
                                    "height": self.cfg.viewport_height}
        iw, ih = vp["width"], vp["height"]
        try:
            from PIL import Image
            with Image.open(self.shot_dir / "_ocr_current.png") as im:
                iw, ih = im.size
        except Exception:
            pass
        x = item["cx"] * vp["width"] / iw
        y = item["cy"] * vp["height"] / ih
        await page.mouse.click(x, y)
        self.log.info("点击了「%s」按钮：(%d, %d)", item["text"].strip(), int(x), int(y))

    async def _try_tap_claim(self) -> bool:
        """画面上有「领取 / 一键领取」按钮就点一下；没有就什么也不做。"""
        try:
            items = await self._ocr_items()
        except Exception as e:
            self.log.debug("OCR 失败：%s", e)
            return False
        item = self._find_claim_button(items)
        if item is None:
            return False
        await self._tap_ocr_item(item)
        await self._pause(1.0)
        return True

    async def _start_game(self) -> None:
        self.phase("启动云终末地")
        page = await self._ensure_page()
        await self._dismiss_popup()

        if GAME_URL_MARK not in page.url:
            # 登录成功后可能已经自动弹出「请选择服务器」
            if not await self._click_if_visible("马上游玩", timeout=1.0):
                if not await self._card().is_visible():
                    await self._open_search()
                    await self._dismiss_popup()
                # 点官服卡片的「秒玩」
                try:
                    await self._card().locator(".g-Btn").first.click(timeout=8000)
                except PWTimeoutError:
                    pass
            await self._pause(1.0)
            await self._click_if_visible("马上游玩")
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and GAME_URL_MARK not in page.url:
                self._check_stop()
                await self._click_if_visible("马上游玩", timeout=0.3)
                if GAME_URL_MARK in page.url:
                    break
                toast = await self._read_toast()
                if toast:
                    raise AccountError(f"启动游戏失败：{toast}")
                if await self._quota_exhausted():
                    await self._shot("no_quota")
                    raise AccountError("今日免费时长已用光，无法启动云游戏（次日 0 点重置，或看广告/开通会员获取时长）")
                await self._pause(0.5)
            if GAME_URL_MARK not in page.url:
                await self._shot("no_run_page")
                raise AccountError("点击秒玩后没有进入云游戏页面（run.html）")

        # 等串流 video 出现并开始播放
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            self._check_stop()
            ok = await page.evaluate(
                """() => { const v = document.querySelector('video');
                    return !!v && v.readyState >= 3 && v.videoWidth > 0; }"""
            )
            if ok:
                return
            await self._pause(0.5)
        raise AccountError("等待云游戏串流画面超时")

    async def _dismiss_checkin(self) -> None:
        """关闭「云玩打卡」活动弹窗（iframe: cloudgame.webapp.163.com/checkin）。"""
        for _ in range(8):
            self._check_stop()
            page = await self._ensure_page()
            frame = None
            for f in page.frames:
                if "checkin" in (f.url or ""):
                    frame = f
                    break
            if frame is not None:
                try:
                    await frame.locator("button.pc_close").first.click(timeout=1500)
                    self.log.info("已关闭云玩打卡弹窗")
                    await self._pause(0.8)
                except Exception:
                    pass
                return
            await self._pause(0.4)

    # ------------------------------------------------------------------ OCR 进入游戏
    async def _ocr_lines(self) -> list[str]:
        page = await self._ensure_page()
        self.shot_dir.mkdir(parents=True, exist_ok=True)
        path = self.shot_dir / "_ocr_current.png"
        await page.screenshot(path=str(path))
        return await asyncio.to_thread(screen.recognize_lines, path)

    @staticmethod
    def _clean_lines(lines: list[str]) -> list[str]:
        """过滤掉云游戏状态条 / 键位提示这类与游戏画面状态无关、每帧都有或会变的文字。"""
        key_names = {"空格", "左键", "右键", "Tab", "Shift", "Ctrl"}
        out = []
        for line in lines:
            s = line.strip()
            if not s:
                continue
            if any(k in s for k in ("延时", "丢包", "UID", "ms", "％", "%")):
                continue
            if "可锁定鼠标" in s or "视角移动" in s:
                continue
            if s in key_names:
                continue
            if len(s) <= 3 and all(ord(ch) < 128 for ch in s):
                continue
            out.append(s)
        return out

    @staticmethod
    def _text_similar(a: str, b: str) -> float:
        """两帧 OCR 文本的词集合 Jaccard 相似度（OCR 每帧可能漏字，不能要求完全相等）。"""
        if not a or not b:
            return 0.0
        sa, sb = set(a.split()), set(b.split())
        if not sa or not sb:
            return 0.0
        return len(sa & sb) / len(sa | sb)

    # OCR 常把艺术字读错：O→0、I→l/1 等，先把常见误读归一再匹配 LOADING
    _LOADING_FIX = str.maketrans({"0": "O", "1": "I", "|": "I", "l": "L", "!": "I"})

    @classmethod
    def _looks_loading(cls, text: str) -> bool:
        """判断画面是否还在加载（终末地的场景加载页是静态 TIPS + NOW LOADING，
        OCR 有概率把 LOADING 这个艺术字漏读或读错，导致静态 TIPS 文本被误判为已进入游戏）。"""
        if not text:
            return False
        # 归一化误读字符后再匹配（L0ADING / JNOW LOADING / LOADING.. 等都能覆盖）
        norm = text.upper().translate(cls._LOADING_FIX)
        if "LOADING" in norm or "LOAD" in norm:
            return True
        if "TIPS" in norm:  # 场景加载页的「TIPS: 塔卫二常识 …」
            return True
        return any(k in text for k in (
            "正在加载", "加载中", "加载资源", "正在清理", "正在连接",
            "连接服务器", "正在进入", "排队中", "加载中...",
        ))

    async def _enter_game(self) -> None:
        self.phase("等待进入游戏")
        deadline = time.monotonic() + self.cfg.enter_timeout_seconds
        if not screen.available():
            await self._enter_game_fallback(deadline)
            return

        last_text = ""
        last_logged = ""
        popup_text = ""
        popup_clicks = 0
        title_text = ""
        title_clicks = 0
        stable = 0
        step = 0
        loading_logged = False
        confirm_fails = 0
        while time.monotonic() < deadline:
            self._check_stop()
            try:
                lines = self._clean_lines(await self._ocr_lines())
            except Exception as e:
                self.log.debug("OCR 失败：%s", e)
                lines = []
            text = " ".join(lines)

            if text != last_logged:
                last_logged = text
                step += 1
                await self._shot(f"step{step:02d}")
                self.log.info("画面：%s", text[:100] if text else "（无文字）")

            if "点击任意位置继续" in text:
                await self._tap(0.5, 0.5)
                await self._pause(1.5)
                title_text, title_clicks = "", 0
                last_text, stable = "", 0
                continue
            if "适龄提示" in text or "CADPA" in text or "沪ICP备" in text:
                # 标题/加载资源画面：OCR 偶尔漏掉「点击任意位置继续」，兜底点一下画面中间，
                # 且不把这类画面算作「已进入游戏」
                if text != title_text:
                    title_text, title_clicks = text, 0
                if title_clicks < 3:
                    title_clicks += 1
                    await self._tap(0.5, 0.5)
                    await self._pause(1.5)
                last_text, stable = "", 0
                continue
            if "获得奖励" in text:
                await self._tap(0.5, 0.812)
                await self._pause(1.5)
                last_text, stable = "", 0
                continue
            is_popup = (("签到" in text and ("领取" in text or "一键" in text))
                        or "馈赠活动" in text or "前往参与" in text or "限时签到" in text)
            if is_popup:
                if text != popup_text:
                    popup_text, popup_clicks = text, 0
                if popup_clicks < 3:
                    # 游戏内活动弹窗（限时签到 / 馈赠活动 …）：有「领取 / 一键领取」先点它，再点右上角关闭
                    popup_clicks += 1
                    try:
                        claim = self._find_claim_button(await self._ocr_items())
                    except Exception:
                        claim = None
                    if claim is not None:
                        await self._tap_ocr_item(claim)
                        await self._pause(1.5)
                    await self._tap(0.952, 0.175)
                    await self._pause(1.2)
                    last_text, stable = "", 0
                    continue
            if self._looks_loading(text):
                # 加载画面：等 loading_wait_seconds 再点几次屏幕，循环直到画面不再有 loading
                if not loading_logged:
                    loading_logged = True
                    self.log.info("检测到加载画面：%s", text[:80])
                wait = max(5, self.cfg.loading_wait_seconds)
                self.log.info("加载中，等待 %d 秒后点 %d 次屏幕再检查（剩余预算 %d 秒）",
                              wait, self.cfg.loading_taps, int(deadline - time.monotonic()))
                await self._pause(wait)
                for _ in range(max(1, self.cfg.loading_taps)):
                    self._check_stop()
                    await self._tap(random.uniform(0.3, 0.7), random.uniform(0.3, 0.6))
                    await self._pause(0.6)
                last_text, stable = "", 0
                continue
            for kw, msg in (("实名", "该账号需要实名认证，无法自动进入游戏"),
                            ("时长已用完", "免费时长已用完"),
                            ("已用光", "免费时长已用光"),
                            ("余额不足", "余额不足，无法启动游戏")):
                if kw in text:
                    await self._shot("enter_blocked")
                    raise AccountError(msg)

            if len(text) >= 2 and self._text_similar(text, last_text) >= 0.6:
                stable += 1
            else:
                stable = 0
            last_text = text
            if stable >= 2:
                # 复核：隔几秒再采一帧。加载页的静态文字（TIPS 等）也可能连续几帧相似，
                # 若复核帧出现 loading 特征、或与刚才画面明显不同，就回到等待循环
                await self._pause(6)
                try:
                    confirm = " ".join(self._clean_lines(await self._ocr_lines()))
                except Exception:
                    confirm = ""
                if confirm and self._looks_loading(confirm):
                    self.log.info("复核发现仍在加载（%s），继续等待", confirm[:60])
                    last_text, stable, confirm_fails = "", 0, 0
                    continue
                if confirm and self._text_similar(confirm, text) >= 0.45:
                    self.log.info("识别到游戏画面：%s", text[:90])
                    return
                if confirm:
                    # 画面在明显变化：加载页是静态的，持续变化且无 loading 特征的画面基本就是游戏本体
                    confirm_fails += 1
                    self.log.info("复核画面发生变化（%d/2），继续观察", confirm_fails)
                    if confirm_fails >= 2:
                        self.log.info("画面持续变化且无 loading 特征，判定已进入游戏")
                        return
                else:
                    confirm_fails = 0
                last_text, stable = "", 0
                continue
            await self._pause(1.0)

        await self._shot("enter_timeout")
        raise AccountError("等待进入游戏超时")

    async def _enter_game_fallback(self, deadline: float) -> None:
        """没装 OCR 时的简化流程：固定时序点击（不稳定，仅作兜底）。"""
        self.log.warning("未安装 rapidocr-onnxruntime，使用固定等待模式进入游戏（建议 pip install rapidocr-onnxruntime）")
        await self._pause(12)
        await self._tap(0.5, 0.5)       # 点击任意位置继续
        await self._pause(35)
        await self._tap(0.5, 0.812)     # 获得奖励 ✓
        await self._pause(6)
        await self._tap(0.952, 0.175)   # 活动签到弹窗 X
        await self._pause(4)
        if time.monotonic() > deadline:
            raise AccountError("等待进入游戏超时")

    # ------------------------------------------------------------------ 退出游戏
    async def _exit_game(self, quiet: bool = False) -> bool:
        """Esc 唤出控制菜单 → 退出游戏 → 直接退出。"""
        self.phase("退出游戏")
        page = self.page
        if page is None or page.is_closed():
            return False
        try:
            exit_btn = page.get_by_text("退出游戏", exact=True).first
            # 随机点击可能打开了某个游戏内面板，一次 Esc 不一定能唤出云游戏菜单，多按几次
            for _ in range(3):
                await page.keyboard.press("Escape")
                await page.wait_for_timeout(900)
                if await exit_btn.is_visible(timeout=1200):
                    break
            else:
                return False
            await exit_btn.click(timeout=3000)
            await page.wait_for_timeout(1200)
            confirm = page.get_by_text("直接退出", exact=True).first
            if await confirm.is_visible(timeout=1500):
                await confirm.click(timeout=3000)
                await page.wait_for_timeout(1500)
                self.log.info("已退出云游戏会话")
                return True
            return True
        except Exception as e:
            if not quiet:
                self.log.warning("退出游戏时出错（已忽略）：%s", e)
            return False

    # ------------------------------------------------------------------ 主流程
    async def run(self, stop: asyncio.Event, skip: asyncio.Event | None = None) -> str:
        self.stop = stop
        self.skip = skip
        self.shot_dir.mkdir(parents=True, exist_ok=True)
        self.log.info("目标游戏：%s", self.game_title)
        await self._open_browser()
        try:
            await self._open_search()
            if await self._is_logged_in():
                self.log.info("复用已保存的登录状态（%s）", self.account.masked_phone)
            else:
                await self._login()
            await self._launch_and_stay()
            return "完成"
        except (StopRequested, SkipRequested):
            page = self.page
            if page is not None and not page.is_closed() and GAME_URL_MARK in page.url:
                reason = "收到停止请求" if self.stop.is_set() else "收到跳过请求"
                self.log.info("%s，正在退出云游戏会话…", reason)
                try:
                    await self._exit_game(quiet=True)
                except Exception:
                    pass
            raise
        except Exception:
            await self._shot("error")
            raise
        finally:
            await self._close(self.ctx)
