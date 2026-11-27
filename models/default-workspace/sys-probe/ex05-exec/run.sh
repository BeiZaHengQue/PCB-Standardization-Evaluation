#!/usr/bin/env bash
# 练习 5：exec 族 —— 新建进程 vs 原地替换
#
# 结论先行：fork 复制出一个进程，exec 用新程序**覆盖当前进程的地址空间**。
#           shell 执行一条外部命令 = fork + exec + wait。PID 不变，程序变了。
#
# 观察点：strace -f -e trace=execve 里那几个 execve 分别属于谁。

set -uo pipefail

echo "== 本脚本: BASHPID=$BASHPID   \$\$=$$  =="
echo '   此刻两者相等；一进到 ( ) 里，$$ 不变而 BASHPID 会变。'
echo

echo "-- 1. bash -c 会 fork 一个新进程，再 exec 成 bash --"
bash -c 'echo "   子 bash: BASHPID=$BASHPID  PPID=$PPID"'
bash -c 'echo "   它的父进程应当就是本脚本: $PPID"'
echo "   回到脚本: BASHPID=$BASHPID  <-- 还是原来那个进程"
echo

echo "-- 2. exec 是原地替换：进程号不变，内存里的程序换了 --"
echo "   在子 shell 里 exec，好让脚本继续跑："
(
  echo "   exec 前: BASHPID=$BASHPID, 跑的是 bash"
  exec sleep 1
  echo "   这行永远不会执行：地址空间已经被 sleep 覆盖了"
)
echo "   子 shell 结束，本脚本还在: BASHPID=$BASHPID"
echo

echo "-- 3. 直接 exec 掉整个脚本：之后不再有本脚本的任何代码 --"
echo '   接下来这行会把自己变成 date，你再也看不到"脚本结束"'
exec date
echo "脚本结束"   # 永远到不了
