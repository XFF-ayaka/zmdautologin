"""云终末地（cg.163.com）多账号自动登录轮换工具 —— 命令行入口。

用法:
    python main.py run                      立即开始（按 config.json / accounts.json）
    python main.py run --at "23:30"         定时开始（今天；已过则明天）
    python main.py run --at "2026-01-01 08:00" --once   指定时间只跑一轮
    python main.py skip                     让正在运行的实例跳过当前账号、继续下一个
    python main.py stop                     让正在运行的实例停下来
    python main.py status                   查看当前状态
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
from pathlib import Path

from autologin.config import ACCOUNTS_PATH, ROOT, Config, load_accounts
from autologin.logging_setup import setup_logging
from autologin.runner import Runner, parse_start_at
from autologin.state import StatusStore


def _config_path(args) -> Path | None:
    return Path(args.config).resolve() if getattr(args, "config", None) else None


def cmd_run(args) -> int:
    cfg = Config.load(_config_path(args))
    if args.headless:
        cfg.headless = True
    if args.show:
        cfg.headless = False
    if args.once:
        cfg.loop_accounts = False
    if args.cycles is not None:
        cfg.max_cycles = max(1, args.cycles)
    if args.stay is not None:
        cfg.stay_seconds = args.stay

    # 校验定时时间，避免跑到一半才发现格式不对
    if args.at:
        try:
            target = parse_start_at(args.at)
        except ValueError as e:
            print(f"错误：{e}", file=sys.stderr)
            return 2
        if target <= dt.datetime.now():
            print(f"错误：定时时间 {target:%Y-%m-%d %H:%M:%S} 已经过去了", file=sys.stderr)
            return 2

    accounts_path = Path(args.accounts).resolve() if args.accounts else ACCOUNTS_PATH
    try:
        accounts = load_accounts(accounts_path, only=args.only)
    except Exception as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2

    log, log_path = setup_logging()
    log.info("日志文件：%s", log_path)
    runner = Runner(cfg, accounts, log, once=args.once, start_at=args.at)
    try:
        code = asyncio.run(runner.run())
    except KeyboardInterrupt:
        log.info("收到 Ctrl+C，已停止")
        code = 130
    return code


def cmd_skip(args) -> int:
    cfg = Config.load(_config_path(args))
    skip_file = ROOT / cfg.skip_file
    status = StatusStore.read() or {}
    running = status.get("state") in ("waiting", "running", "starting", "stopping")
    skip_file.write_text(
        f"skip requested at {dt.datetime.now():%Y-%m-%d %H:%M:%S}\n", encoding="utf-8")
    if running:
        print(f"已写入跳过标志 {skip_file.name}；正在运行的实例（账号：{status.get('current_account') or '-'}）"
              f"会跳过当前账号并继续下一个。")
    else:
        print(f"已写入跳过标志 {skip_file.name}。当前没有检测到正在运行的实例"
              f"（标志会在下次运行启动时自动清除）。")
    return 0


def cmd_stop(args) -> int:
    cfg = Config.load(_config_path(args))
    stop_file = ROOT / cfg.stop_file
    status = StatusStore.read() or {}
    running = status.get("state") in ("waiting", "running", "starting", "stopping")
    stop_file.write_text(
        f"stop requested at {dt.datetime.now():%Y-%m-%d %H:%M:%S}\n", encoding="utf-8")
    if running:
        print(f"已写入停止标志 {stop_file.name}；正在运行的实例（账号：{status.get('current_account') or '-'}，"
              f"阶段：{status.get('phase') or '-'}）会在几秒内退出。")
    else:
        print(f"已写入停止标志 {stop_file.name}。当前没有检测到正在运行的实例。")
    return 0


def cmd_status(args) -> int:
    status = StatusStore.read()
    if not status:
        print("没有状态记录（尚未运行过）。")
        return 0
    print(f"状态      : {status.get('state')}")
    if status.get("scheduled_start_at"):
        print(f"定时开始  : {status.get('scheduled_start_at')}")
    print(f"进程 PID  : {status.get('pid')}    更新时间: {status.get('updated_at')}")
    if status.get("cycle"):
        print(f"轮次      : 第 {status.get('cycle')} 轮")
    if status.get("current_account"):
        print(f"当前账号  : {status.get('current_account')}（{status.get('phase') or '-'}）")
    if status.get("message"):
        print(f"说明      : {status.get('message')}")
    accounts = status.get("accounts") or {}
    if accounts:
        print("账号记录  :")
        for name, rec in accounts.items():
            print(f"  - {name} ({rec.get('phone', '')})  成功 {rec.get('success', 0)} / "
                  f"失败 {rec.get('failed', 0)}  最近: {rec.get('last_result', '-')} "
                  f"{rec.get('last_run_at', '')}  {rec.get('last_message', '')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="main.py",
        description="云终末地（cg.163.com）多账号自动登录、启动、停留、轮换工具",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="开始运行（立即或定时）")
    r.add_argument("--at", help="定时开始时间：HH:MM（今天，已过则明天）或 \"YYYY-MM-DD HH:MM[:SS]\"")
    r.add_argument("--once", action="store_true", help="只把所有账号跑一轮就退出")
    r.add_argument("--cycles", type=int, metavar="N", help="最多执行几轮（默认用 config.json 的 max_cycles，默认 4；成功的账号后续轮次跳过）")
    r.add_argument("--only", nargs="+", metavar="账号", help="只跑指定账号（名字或手机号）")
    r.add_argument("--accounts", help="账号文件路径（默认 accounts.json）")
    r.add_argument("--config", help="配置文件路径（默认 config.json）")
    r.add_argument("--stay", type=int, help="覆盖 config.json 的 stay_seconds（进入游戏后停留秒数）")
    r.add_argument("--headless", action="store_true", help="后台运行（不显示浏览器窗口）")
    r.add_argument("--show", action="store_true", help="显示浏览器窗口（覆盖 config.json）")
    r.set_defaults(func=cmd_run)

    s = sub.add_parser("skip", help="跳过正在运行的实例的当前账号，继续下一个")
    s.add_argument("--config", help="配置文件路径（默认 config.json）")
    s.set_defaults(func=cmd_skip)

    s = sub.add_parser("stop", help="随时停止正在运行的实例")
    s.add_argument("--config", help="配置文件路径（默认 config.json）")
    s.set_defaults(func=cmd_stop)

    st = sub.add_parser("status", help="查看运行状态")
    st.set_defaults(func=cmd_status)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
