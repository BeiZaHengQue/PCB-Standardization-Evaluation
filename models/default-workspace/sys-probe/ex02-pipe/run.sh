#!/usr/bin/env bash
# 练习 2：匿名管道与进程树
#
# 结论先行：`a | b` 让 shell fork 出两个子进程，把 a 的 stdout 和
#           b 的 stdin 都接到**同一个内核管道对象**上。a 和 b 互不知道对方存在。
#
# 观察点：pstree -p 看清父子关系；/proc/<pid>/fd 看两端接的到底是什么。

set -uo pipefail

echo "== 本 shell PID: $$ =="
echo

echo "-- 1. 放一个 5 秒的管道在后台，趁它还活着看进程树 --"
sleep 5 | sleep 5 &
pipeline_last=$!
sleep 0.3

echo "   后台管道最后一个进程的 PID (\$!) = $pipeline_last"
echo
echo "   --- pstree -p $$ ---"
if command -v pstree >/dev/null; then
  pstree -p "$$" | sed 's/^/   /'
else
  echo "   (没装 psmisc，跳过 pstree)"
fi
echo
echo "   --- 本 shell 的直接子进程 ---"
ps -o pid,ppid,pgid,stat,comm --ppid "$$" | sed 's/^/   /'
echo
echo "   --- 管道两端各自的 fd 表 ---"
for d in /proc/[0-9]*; do
  pid=${d#/proc/}
  comm=$(cat "$d/comm" 2>/dev/null) || continue
  [ "$comm" = "sleep" ] || continue
  echo "   PID $pid ($comm):"
  ls -l "$d/fd" 2>/dev/null | sed 's/^/       /'
done
echo "   ↑ 一个 sleep 的 fd 1、另一个的 fd 0，指向同一个 pipe:[数字]"
echo

echo "-- 2. wait 等后台任务 --"
wait
echo "   管道结束。"
echo

echo "-- 3. 管道的退出码默认只看最后一个命令 --"
false | true
echo "   false | true 的退出码: $?    (是 0，因为只看 true)"
set -o pipefail
false | true
echo "   开了 pipefail 之后:   $?    (191/1，左边失败被暴露出来)"
echo
echo "   → 这就是脚本里必写 set -euo pipefail 的原因之一"
echo

echo "== 想一想 =="
echo "1.  管道里的数据存在哪？写满之后 writer 为什么会卡住？"
echo "2.  两个 sleep 谁先退出？右边先退，左边写的时候会收到什么？"
echo
echo "   提示：man 7 pipe（看 PIPE_BUF 和 SIGPIPE）；cat /proc/sys/fs/pipe-max-size"
