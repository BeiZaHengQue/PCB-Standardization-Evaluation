#!/usr/bin/env bash
# 练习 4：信号与 trap
#
# 结论先行：信号是内核投递给进程的**异步**通知。trap 只是把"默认动作"
#           换成"跑一段我的代码"。EXIT trap 无论正常退出还是被信号终止都会跑
#           （SIGKILL 除外——它连内核都不给你机会）。
#
# 观察点：sleep 被打断；trap 里能拿到信号名；清理逻辑一定会执行。

set -uo pipefail

tmp=$(mktemp)

cleanup() {
  echo "[trap EXIT] 清理临时文件 $tmp"
  rm -f "$tmp"
}
on_signal() {
  echo "[trap $1] 收到 SIG$1，先清理再退"
  exit 143
}
trap cleanup EXIT
trap 'on_signal TERM' TERM
trap 'on_signal INT'  INT

echo "== 本脚本 PID: $$ =="
echo "== 临时文件: $tmp =="
echo
echo "   SIGKILL 是个例外：kill -9 不会触发任何 trap。"
echo "   所以关键清理要落在 EXIT trap 上，而不是指望每个信号都处理。"
echo

echo "-- 1. 1 秒后脚本给自己发 TERM，看 trap 抢在默认动作前跑 --"
( sleep 1; kill -TERM "$$" ) &
for i in 1 2 3 4 5; do
  echo "   tick $i"
  sleep 1
done

echo "   这行通常不会打印（TERM 先到）。"
echo "   如果它打印了，说明你改装了 trap——去 /proc/$$/status 的 SigCgt 看看。"
