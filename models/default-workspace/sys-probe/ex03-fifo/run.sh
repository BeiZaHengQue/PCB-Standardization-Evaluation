#!/usr/bin/env bash
# 练习 3：命名管道（FIFO）
#
# 结论先行：管道可以不属于同一棵进程树，因为它在文件系统里有个名字（inode）。
#           但数据仍然只活在**内核缓冲区**里——FIFO 文件的大小永远是 0。
#           名字只是"门"，不是"容器"。
#
# 观察点：lsof 看到两个不相干的进程抓着同一个 FIFO；ls -l 上第一列是 p。

set -uo pipefail

fifo=$(mktemp -u /tmp/ex03.XXXXXX.fifo)
mkfifo "$fifo"
trap 'rm -f "$fifo"' EXIT

echo "== 创建了 FIFO: $fifo =="
ls -l "$fifo"
echo "   第一列是 p (pipe)，不是 - (普通文件)，也不是 d (目录)"
echo

echo "-- 1. 没有 writer 时，读会阻塞 --"
if timeout 1 cat "$fifo" >/dev/null 2>&1; then
  echo "   读到了东西（不该发生）"
else
  echo "   cat 被 timeout 杀掉了 -> 没有 writer，open 读端会一直等"
  echo '   这就是「管道」语义：open 本身也要等对手方出现'
fi
echo

echo "-- 2. 一个和本脚本无关的进程在后台当 writer --"
(
  exec 3> "$fifo"                       # 打开写端，一直抓着
  echo "hello from a stranger process" >&3
  sleep 1                               # 故意不马上关，好让 lsof 抓到
) &
writer=$!
sleep 0.2

echo "   writer PID = $writer    本脚本 PID = $$"
echo "   它们之间没有父子关系，靠的是同一个 FIFO 的 inode。"
echo
echo "   --- lsof 谁抓着这个 FIFO ---"
if command -v lsof >/dev/null; then
  lsof "$fifo" 2>/dev/null | sed 's/^/   /'
else
  echo "   (没装 lsof，跳过。可以直接 ls -l /proc/$writer/fd)"
fi
echo

data=$(cat "$fifo")
echo "   主进程读到: $data"
wait "$writer"
echo

echo "-- 3. 数据真的没落盘 --"
ls -l "$fifo"
echo "   大小还是 0。FIFO 是内核里那根管子的名字，不是存储。"
echo

echo "== 想一想 =="
echo "1.  两个进程不共享 fd 表，凭什么能读到同一份数据？"
echo "2.  如果 writer 消失了，还在阻塞的 reader 会怎样？（提示：读到 EOF，返回 0）"
echo
echo "   验证：strace -e trace=mkfifo,openat,read,write bash run.sh 2>&1 | head -40"
