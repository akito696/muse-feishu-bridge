#!/usr/bin/env bash
# 把飞书 listen 装成 systemd 服务（feishu-listen.service）：
# systemd 托管 run_listen.sh，run_listen 再托管 python listen，
# 进程死了秒级自动重拉，不依赖 hook 轮询（hook 运行时会整段停摆）。
# 代理环境变量从当前 shell 环境读取并写进 unit（VM 里的出口代理是
# listen 联网必需的）。VM 被替换、/etc 下的 unit 丢失时重跑本脚本即可。
set -euo pipefail

UNIT=/etc/systemd/system/feishu-listen.service
{
  echo '[Unit]'
  echo 'Description=Feishu bridge listen (muse-feishu-bridge)'
  echo 'After=network-online.target'
  echo 'Wants=network-online.target'
  echo
  echo '[Service]'
  echo 'Type=simple'
  echo 'User=root'
  echo 'Environment=HOME=/home/hatch'
  for v in http_proxy https_proxy HTTP_PROXY HTTPS_PROXY all_proxy ALL_PROXY no_proxy NO_PROXY; do
    [ -n "${!v:-}" ] && echo "Environment=$v=${!v}"
  done
  echo 'ExecStart=/home/hatch/workspace/muse-feishu-bridge/scripts/run_listen.sh'
  echo 'Restart=always'
  echo 'RestartSec=10'
  echo
  echo '[Install]'
  echo 'WantedBy=multi-user.target'
} > "$UNIT"

systemctl daemon-reload
systemctl enable --now feishu-listen.service
systemctl is-active feishu-listen.service
