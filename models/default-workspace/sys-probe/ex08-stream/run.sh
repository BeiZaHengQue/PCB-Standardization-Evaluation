#!/usr/bin/env bash
# 练习 8：一切皆文件，以及组合小工具
#
# 结论先行：Unix 的设计哲学是"每个程序做一件小事，用字节流串起来"。
#           grep / awk / sort 彼此完全不知道对方存在，却能协作——
#           因为它们只依赖"标准输入输出是字节流"这一个约定。
#
# 观察点：一条流水线的结果；strace -c 里系统调用的分布。

set -uo pipefail

src=/etc/passwd
[ -r "$src" ] || src=/etc/hosts

echo "== 数据源: $src =="
head -3 "$src" | sed 's/^/   /'
echo

echo "-- 1. 一条流水线：统计登录 shell 的分布 --"
if [ "$src" = /etc/passwd ]; then
  awk -F: '{print $7}' "$src" | sort | uniq -c | sort -rn | head -5 | sed 's/^/   /'
else
  awk '{print $1}' "$src" | sort | uniq -c | sort -rn | head -5 | sed 's/^/   /'
fi
echo

echo "-- 2. 同一条流水线，底层有哪些系统调用 --"
if command -v strace >/dev/null; then
  strace -c -f bash -c "awk -F: '{print \$7}' '$src' 2>/dev/null | sort | uniq -c" 2>&1 | tail -14 | sed 's/^/   /'
else
  echo "   (没装 strace，跳过。apt install strace)"
fi
echo "   ↑ 你会看到 read/write 占大头：整条流水线就是在搬运字节。"
echo

echo "-- 3. 为什么 | 能接住任何东西 --"
echo "   因为管道两端只认字节，不认格式。程序之间没有接口协议，只有流。"
echo "   这也是 man 7 pipe 里 PIPE_BUF 存在的原因：小写入的原子性。"
echo

echo "== 想一想 =="
echo "1. 为什么 uniq 必须紧跟在 sort 后面？"
echo "2. 如果数据 10G 装不进内存，sort 怎么还能工作？"
echo "   （答案就是外部排序——数据库、MapReduce 的起点，也是你后面可以下潜的方向）"
echo
echo "   试试：ls -l /etc | awk '{s+=\$5} END {print s/1024\"KB\"}'"
