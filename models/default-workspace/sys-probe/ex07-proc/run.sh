#!/usr/bin/env bash
# 练习 7：读 /proc，自己写一个 mini ps
#
# 结论先行：/proc 是内核暴露进程状态的伪文件系统。ps / top / htop 都只是它的
#           消费者。能自己解析它，你就有了不依赖任何工具的观测能力。
#           内核没有秘密接口，你现在看到的就是同一份数据。
#
# 观察点：status / maps / cmdline 三个文件；以及你手搓的表格和真 ps 的对照。

set -uo pipefail

self=$$
echo "== 本脚本 PID=$self =="
echo

echo "-- 1. 先把自己看个透 --"
echo "   --- /proc/$self/cmdline（NUL 分隔，所以要 tr）---"
tr '\0' ' ' < "/proc/$self/cmdline"; echo
echo "   --- /proc/$self/status（前 12 行）---"
head -12 "/proc/$self/status" | sed 's/^/   /'
echo "   --- /proc/$self/maps（前 6 行）---"
head -6 "/proc/$self/maps" | sed 's/^/   /'
echo "   ↑ 每行是 地址段 权限 偏移 设备 inode 路径。0 字节的段是映射不是文件。"
echo

echo "-- 2. 遍历所有进程，手搓一个 ps --"
printf '%-7s %-7s %-6s %-18s %-8s\n' PID PPID STATE COMM RSS_KB
for d in /proc/[0-9]*; do
  pid=${d#/proc/}
  [ -r "$d/status" ] || continue          # 进程可能刚好退掉
  name=$(awk '/^Name:/{print $2}'   "$d/status" 2>/dev/null)
  stat=$(awk '/^State:/{print $2}'  "$d/status" 2>/dev/null)
  ppid=$(awk '/^PPid:/{print $2}'   "$d/status" 2>/dev/null)
  rss=$(awk '/^VmRSS:/{print $2}'   "$d/status" 2>/dev/null)
  printf '%-7s %-7s %-6s %-18s %-8s\n' "$pid" "${ppid:-?}" "${stat:-?}" "${name:-?}" "${rss:--}"
done | sort -n
echo

echo "-- 3. 和真正的 ps 对照 --"
ps -o pid,ppid,stat,comm,rss --sort=pid | head -12 | sed 's/^/   /'
echo

echo "== 想一想 =="
echo "1. VmRSS 和 VmSize 差在哪？为什么 maps 里一堆 0 字节的段？"
echo "2. 遍历到一半某个进程退了，你的脚本会怎样？ps 怎么处理才稳？"
echo "3. 这就是为什么 ps 里有的进程状态是 Z——它还在表里，但内存已经没了。"
echo
echo "   作业：给这个脚本加 --tree 参数，按 PPID 递归画进程树。"
