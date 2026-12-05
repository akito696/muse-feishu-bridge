#!/usr/bin/env python3
"""飞书桥健康检查：不依赖任何运行时，只读桥的数据文件做判断。

检查三件事（对应保活链里原来只有脚本才知道的两项盲区，2026-12-05 补上）：

1. listen 进程在不在（长连接还活着吗）
2. 发件队列有没有超期残留：status=queued 且已过 next_retry_at 超过
   --outbox-stale-secs，或 status=sending 且 claimed_at 超过
   --outbox-stale-secs 没人认领完——没新消息时残留会一直卡着，没人发现
3. listen 日志是不是卡住了：最近一次 [ERROR] 之后超过
   --log-stale-secs 都没再出现 connected to wss。光有 ERROR 不算，
   断线重连成功是正常的（飞书服务器约每 2 小时主动断一次长连接，
   之后马上重连成功）；只有 ERROR 之后一直没连上才算卡住。

用法（cron / systemd / 任何 hook 运行时都能调，退出码即结论）：

    python3 scripts/healthcheck.py [--bridge-dir DIR]
        [--outbox-stale-secs 600] [--log-stale-secs 300] [--json]

退出码：0 健康；1 listen 不在；2 发件队列有超期残留；3 日志卡住。
多项同时命中时返回最小的那个码，--json 会把所有问题一次列出来。

注意：data/listen.log 里的时间戳是 UTC（Lark SDK 的格式），比较时按 UTC 算。
阈值都可调，别把默认值当真理：发件残留的 10 分钟、日志卡住的 5 分钟，
都是按“发件线程 5 秒一条、失败指数退避”的节奏估的；你的节奏不同就改参数。
"""

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

LISTEN_PATTERN = r"[m]use_feishu_bridge[.]cli listen"
LOG_TS = re.compile(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")


def listen_up() -> bool:
    try:
        r = subprocess.run(
            ["pgrep", "-f", LISTEN_PATTERN],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return r.returncode == 0
    except FileNotFoundError:
        return False


def outbox_stuck_count(bridge_dir: Path, stale_secs: float) -> int:
    """发件队列里超期未发的残留条数。文件不存在按 0 条算。"""
    path = bridge_dir / "data" / "outbox.jsonl"
    now = time.time()
    stuck = 0
    try:
        with path.open() as f:
            for line in f:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if (
                    r.get("status") == "queued"
                    and r.get("next_retry_at", 0)
                    and r["next_retry_at"] < now - stale_secs
                ):
                    stuck += 1
                if (
                    r.get("status") == "sending"
                    and r.get("claimed_at", 0)
                    and r["claimed_at"] < now - stale_secs
                ):
                    stuck += 1
    except FileNotFoundError:
        pass
    return stuck


def log_stuck(bridge_dir: Path, stale_secs: float) -> bool:
    """日志里最近一次 ERROR 之后 stale_secs 秒都没再连上。"""
    path = bridge_dir / "data" / "listen.log"
    last_conn = last_err = None
    try:
        with path.open(errors="ignore") as f:
            for line in f:
                m = LOG_TS.search(line)
                if not m:
                    continue
                ts = (
                    datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
                    .replace(tzinfo=timezone.utc)
                    .timestamp()
                )
                if "connected to wss" in line:
                    last_conn = ts
                if "[ERROR]" in line:
                    last_err = ts
    except FileNotFoundError:
        return False
    now = time.time()
    return bool(
        last_err
        and (not last_conn or last_err > last_conn)
        and (now - last_err > stale_secs)
    )


def main() -> int:
    here = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description="飞书桥健康检查")
    ap.add_argument("--bridge-dir", type=Path, default=here,
                    help="桥的根目录（默认：脚本所在仓库根目录）")
    ap.add_argument("--outbox-stale-secs", type=float, default=600,
                    help="发件残留判定阈值（秒），默认 600")
    ap.add_argument("--log-stale-secs", type=float, default=300,
                    help="日志卡住判定阈值（秒），默认 300")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = ap.parse_args()

    problems = []
    if not listen_up():
        problems.append({"code": "listen_down",
                         "detail": "listen 进程不在"})
    stuck = outbox_stuck_count(args.bridge_dir, args.outbox_stale_secs)
    if stuck:
        problems.append({"code": "outbox_stuck", "stuck": stuck,
                         "detail": f"发件队列有 {stuck} 条超期残留"})
    if log_stuck(args.bridge_dir, args.log_stale_secs):
        problems.append({"code": "listen_log_stuck",
                         "detail": "日志报错后一直没重连上"})

    code_map = {"listen_down": 1, "outbox_stuck": 2, "listen_log_stuck": 3}
    exit_code = min((code_map[p["code"]] for p in problems), default=0)

    if args.json:
        print(json.dumps({"healthy": not problems, "problems": problems},
                         ensure_ascii=False))
    elif problems:
        print("不健康：" + "；".join(p["detail"] for p in problems))
    else:
        print("健康：listen 在跑，发件队列无超期残留，日志无卡住")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
