#!/usr/bin/env bash
# 练习 1：文件描述符表
#
# 结论先行：fd 不是"文件"，是当前进程 fd 表里的一个小整数下标。
#           你看到的 0/1/2 只是约定的前三项，表可以任意的加、复制、关闭。
#
# 观察点：每次操作后 ls -l /proc/$$/fd 的变化。
#         注意每个 fd 是指向真实对象的符号链接。

set -uo pipefail

echo "== 本 shell PID: $$ =="
echo

echo "-- 0. 默认的 fd 表 --"
echo "   0=stdin 1=stdout 2=stderr，都指向当前终端（/dev/pts/N 或 /dev/tty）"
ls -l "/proc/$$/fd"
echo

echo "-- 1. exec 3> 往表里加一项 --"
tmp=$(mktemp)
exec 3> "$tmp"
echo "   打开了 fd 3 -> $tmp"
ls -l "/proc/$$/fd"
echo

echo "-- 2. >&3 是复制 fd，不是重定向到一个叫 3 的文件 --"
echo "this line goes into fd 3" >&3
echo "   写完了，把文件内容读出来："
cat "$tmp"
echo

echo "-- 3. 关掉 fd 3 --"
exec 3>&-
ls -l "/proc/$$/fd"
echo
echo "   ↑ 3 消失了。fd 号会被复用——这也是为什么关错了会串味。"
echo

echo "-- 4. 单个命令的重定向只发生在子进程里 --"
{ echo "这行进文件，不上屏幕"; } > "$tmp"
echo "   屏幕上只剩这句。文件里是："
cat "$tmp"

rm -f "$tmp"
echo

echo "== 想一想 =="
echo "1.  ls > out.txt 时，打开 out.txt 的是 ls 还是 shell？在 ls exec 之前还是之后？"
echo "2.  shell 为什么每次执行命令前都要 fork 一次，而不是直接改自己的 fd 表？"
echo
echo "   验证：strace -f -e trace=openat,dup2,close bash -c 'ls > /tmp/o.txt' 2>&1 | head -20"
