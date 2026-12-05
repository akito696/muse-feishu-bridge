# 保活与看门狗（KEEPALIVE）

桥要长期在线，靠三层保活（见 [ARCHITECTURE.md](ARCHITECTURE.md) “可靠性”一节）：

1. **listen 内部断线重连**：长连接断了自己指数退避重连；
2. **`scripts/run_listen.sh` 进程自重启**：listen 进程退出了马上拉起；
3. **外部看门狗**：`scripts/listen-watchdog.sh` 挂在 cron 上每 2 分钟跑一次，
   listen 不在就用 `run_listen.sh` 拉起，拉起要 `setsid nohup` 脱离，
   否则会被运行时回收。

第 3 层只看“进程在不在”是不够的。2026-12-05 线上补了两个盲区，
都收进了通用的健康检查脚本（不是某个部署的私有逻辑）：

## 通用健康检查：`scripts/healthcheck.py`

只依赖 Python 标准库，不依赖任何运行时，任何 cron / systemd / hook
运行时都能调：

```bash
python3 scripts/healthcheck.py [--bridge-dir DIR]
    [--outbox-stale-secs 600] [--log-stale-secs 300] [--json]
```

退出码即结论：`0` 健康；`1` listen 不在；`2` 发件队列有超期残留；
`3` 日志卡住。多项同时命中时返回最小的码，`--json` 会把所有问题一次列出来。

它检查三件事：

| 检查 | 怎么算有问题 | 为什么要查 |
|---|---|---|
| listen 进程 | `pgrep` 找不到 `muse_feishu_bridge.cli listen` | 进程没了就没人收消息、没人发队列里的回复 |
| 发件队列超期残留 | `data/outbox.jsonl` 里 `queued` 且已过 `next_retry_at` 超过阈值，或 `sending` 且 `claimed_at` 超过阈值没人认领完 | 没新消息时残留会一直卡着，进程明明活着却没人发现 |
| 日志卡住 | `data/listen.log` 里最近一次 `[ERROR]` 之后超过阈值都没再出现 `connected to wss` | 进程活着但长连接其实没连上。**光有 ERROR 不算**：飞书服务器约每 2 小时主动断一次长连接，之后马上重连成功是正常的；只有 ERROR 之后一直没连上才算卡住 |

阈值都可调，别把默认值当真理。发件残留默认 10 分钟、日志卡住默认
5 分钟，是按“发件线程 5 秒一条、失败指数退避”的节奏估的；你的节奏
不同就改参数。注意 `data/listen.log` 里的时间戳是 UTC（Lark SDK
的格式），脚本按 UTC 比较。

## 接入方式：cron 还是事件触发，取决于你的运行时

- **cron（最通用）**：每 2 分钟跑 `scripts/listen-watchdog.sh`，再加一条
  跑 `healthcheck.py`，非 0 就告警。`listen-watchdog.sh` 本身只负责
  “掉了就拉起”，健康检查的告警另外接。
- **事件触发 / hook 运行时（部署相关的接法）**：轻量脚本高频轮询
  （收件箱 30 秒、listen 2 分钟），只在出问题时才唤醒 agent；健康时
  静默。关键点：**花钱的是唤醒 agent，不是脚本轮询**——脚本轮询本身
  几乎不花额度，所以 2 分钟跑和 1 小时跑成本是一样的，差别只在延迟：
  1 小时跑一次，消息和掉线最多晚 1 小时才被发现；2 分钟跑，2 分钟内
  就能拉起。不要为了“省钱”把轮询间隔拉大，那省不下什么。
  另外两条血泪教训：常驻进程必须用 `setsid nohup` 脱离启动，不要从
  agent 会话里直接拉，否则会被运行时回收；worker 绝不手动拉起 listen，
  否则会和看门狗竞态出双进程。
- **多 AI 共用一组群时的对照**：同一套“脚本先判断、只在异常时唤醒”
  思路，有人做成每小时一次的统一 Monitor（一次做完同步消息、兜底
  flush 发件队列、数收件箱待办、检查 listen 和日志），有人做成分开的
  几个高频检查。核心原则一样，差别只在延迟和覆盖面——上面那两个
  “盲区检查”（发件残留、日志卡住）就是从每小时 Monitor 那边借鉴过来的，
  不管你用哪种接法都建议加上。

## 部署相关的东西不进仓库

各部署自己的 hook 定义、轮询脚本、唤醒投递目标（发到哪个聊天）、
具体阈值，都属于“需要灵活调整”的部分，不适合硬编码进通用代码，
请按你自己的运行时写，只参考本页的思路和 `scripts/healthcheck.py`
的退出码约定。本仓库 `hooks/` 目录下的只是事件触发器模板
（`feishu-inbox-watch.sh` + `feishu-inbox-watch.json`），按你的运行时
改好 `delivery` 占位符再注册。
