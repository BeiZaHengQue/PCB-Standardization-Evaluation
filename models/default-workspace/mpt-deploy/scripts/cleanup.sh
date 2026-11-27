#!/usr/bin/env bash
# 清理 MoneyPrinterTurbo 的历史任务目录，防止磁盘被素材/成片撑满。
#
# 用法：
#   ./cleanup.sh                 # 默认清理 30 天前的 storage/tasks/*
#   KEEP_DAYS=14 ./cleanup.sh    # 保留 14 天
#   DRY_RUN=1 ./cleanup.sh       # 只打印，不删除
#
# 建议放到 cron（低峰期执行）：
#   0 4 * * * /opt/mpt/mpt-deploy/scripts/cleanup.sh >> /var/log/mpt-cleanup.log 2>&1
#
# 注意：正在生成的任务不要删。脚本只按修改时间清理，执行前请确认没有长任务在跑。

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STORAGE="${STORAGE_DIR:-$ROOT/storage}"
DAYS="${KEEP_DAYS:-30}"
DRY_RUN="${DRY_RUN:-0}"

TASKS="$STORAGE/tasks"
CACHE="$STORAGE/cache_videos"

if [[ "$STORAGE" == "/" || -z "$STORAGE" ]]; then
	echo "拒绝执行：STORAGE 路径不合法：$STORAGE" >&2
	exit 1
fi

if [[ ! -d "$STORAGE" ]]; then
	echo "找不到 storage 目录：$STORAGE" >&2
	exit 1
fi

echo "[$(date '+%F %T')] storage=$STORAGE keep=${DAYS}d dry_run=$DRY_RUN"

clean_dir() {
	local dir="$1"
	local label="$2"
	[[ -d "$dir" ]] || return 0

	local count
	count=$(find "$dir" -mindepth 1 -maxdepth 1 -type d -mtime +"$DAYS" | wc -l | tr -d ' ')
	echo "$label: 待清理 $count 项"

	if [[ "$DRY_RUN" == "1" ]]; then
		find "$dir" -mindepth 1 -maxdepth 1 -type d -mtime +"$DAYS" -print
		return 0
	fi

	find "$dir" -mindepth 1 -maxdepth 1 -type d -mtime +"$DAYS" -print0 \
		| xargs -0 -r rm -rf
}

clean_dir "$TASKS" "tasks"
clean_dir "$CACHE" "cache_videos"

# 清理残留的临时文件
find "$STORAGE" -maxdepth 1 -type f -name '*.tmp' -mtime +1 -delete 2>/dev/null || true

echo "[$(date '+%F %T')] done"
