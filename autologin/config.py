"""配置与账号加载。"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, fields
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
ACCOUNTS_PATH = ROOT / "accounts.json"


@dataclass
class Config:
    # 目标游戏在 cg.163.com 搜索页里的完整标题
    game_title: str = "明日方舟：终末地（官服）"
    # 进入游戏画面后停留的秒数，然后退出换下一个账号
    stay_seconds: int = 30
    # 进入游戏后随机点击游戏画面的次数范围（每次之间随机等 1~5 秒）
    random_taps_min: int = 3
    random_taps_max: int = 6
    # 从点击启动到出现游戏画面（串流）的最长等待秒数
    enter_timeout_seconds: int = 900
    # 检测到加载画面（loading）时：每轮等待多少秒后再点屏幕检查
    loading_wait_seconds: int = 240
    # 每轮加载等待结束后点几次屏幕（提示「点击任意位置继续」时用来推进画面）
    loading_taps: int = 3
    # 登录弹窗出现后等待登录完成的最长秒数
    login_timeout_seconds: int = 240
    # 遇到需要人工处理的验证码/风控时，最多等待多少秒（0 表示不等待，直接判失败）
    manual_timeout_seconds: int = 300
    # 登录时被网易提示「操作频繁」（errcode 3601）后的冷却时间（秒）与重试次数
    rate_limit_cooldown_seconds: int = 300
    login_rate_limit_retries: int = 2
    # 一轮里所有账号都被限流时，等多久再开始下一轮
    rate_limit_round_cooldown_seconds: int = 900
    # 是否显示浏览器窗口（True=后台无窗口；首次登录/验证码建议 False）
    headless: bool = False
    # 浏览器通道：msedge / chrome / ""（Playwright 自带 chromium）
    browser_channel: str = "msedge"
    viewport_width: int = 1440
    viewport_height: int = 900
    # 两个账号之间的间隔秒数
    cycle_delay_seconds: int = 5
    # 每个账号失败后的重试次数
    retries_per_account: int = 1
    # 是否多轮重试：true = 失败的账号在后续轮次继续尝试（已成功的账号下一轮跳过），最多 max_cycles 轮；false = 只跑一轮
    loop_accounts: bool = True
    # 最多执行几轮（所有账号都成功后提前结束）
    max_cycles: int = 4
    # 定时开始时间，格式 "HH:MM" 或 "YYYY-MM-DD HH:MM[:SS]"；None 表示立即开始
    start_at: str | None = None
    # 一键停止标志文件名（放在项目根目录）
    stop_file: str = "STOP"
    # 一键跳过当前账号标志文件名（放在项目根目录，控制台回车或 python main.py skip 触发）
    skip_file: str = "SKIP"

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        path = path or CONFIG_PATH
        data: dict = {}
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"config.json 中有未知配置项: {sorted(unknown)}")
        return cls(**data)

    def save(self, path: Path | None = None) -> None:
        path = path or CONFIG_PATH
        path.write_text(
            json.dumps(self.__dict__, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


@dataclass
class Account:
    name: str
    phone: str
    password: str
    enabled: bool = True
    stay_seconds: int | None = None
    # 可选：这个账号启动哪个游戏（搜索页里的完整标题），如「明日方舟：终末地（B服）」
    game_title: str | None = None

    @property
    def masked_phone(self) -> str:
        return mask_phone(self.phone)

    def profile_key(self) -> str:
        """账号对应的本地浏览器资料目录名（不含密码，跨进程稳定）。"""
        safe = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", self.name).strip("_") or "account"
        tail = self.phone[-4:] if len(self.phone) >= 4 else self.phone
        digest = hashlib.md5(self.phone.encode("utf-8")).hexdigest()[:6]
        return f"{safe}_{tail}_{digest}"


def mask_phone(phone: str) -> str:
    if len(phone) >= 7:
        return phone[:3] + "****" + phone[-4:]
    return "***"


def load_accounts(path: Path | None = None, only: list[str] | None = None) -> list[Account]:
    path = path or ACCOUNTS_PATH
    if not path.exists():
        raise FileNotFoundError(f"找不到账号文件: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("accounts.json 顶层必须是数组")
    out: list[Account] = []
    seen_phone: set[str] = set()
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise ValueError(f"accounts.json 第 {i} 项不是对象")
        name = str(item.get("name") or f"账号{i}").strip()
        phone = str(item.get("phone") or "").strip()
        password = str(item.get("password") or "")
        if not re.fullmatch(r"1\d{10}", phone):
            raise ValueError(f"账号「{name}」的手机号格式不对（需 11 位数字）")
        if not password:
            raise ValueError(f"账号「{name}」缺少密码")
        if phone in seen_phone:
            raise ValueError(f"账号「{name}」手机号重复")
        seen_phone.add(phone)
        enabled = item.get("enabled", True)
        stay = item.get("stay_seconds")
        game_title = item.get("game_title")
        out.append(Account(name=name, phone=phone, password=password,
                           enabled=bool(enabled), stay_seconds=int(stay) if stay is not None else None,
                           game_title=str(game_title).strip() if game_title else None))
    if only:
        wanted = [s.strip() for s in only if s.strip()]
        picked = []
        for w in wanted:
            hit = [a for a in out if a.name == w or a.phone == w]
            if not hit:
                raise ValueError(f"accounts.json 中找不到账号: {w}")
            picked.extend(hit)
        out = picked
    enabled = [a for a in out if a.enabled]
    if not enabled:
        raise ValueError("没有启用中的账号，请检查 accounts.json 的 enabled 字段")
    return enabled
