#!/usr/bin/env bash
# 练习 6：子 shell ( ) 与花括号 { }
#
# 结论先行：( ) 会 fork 一个子进程，里面的 cd、变量都影响不到外面；
#           { } 在当前进程里执行，状态会留下。
#           "隔离"最便宜的来源就是这个 fork，代价是内存页要写时复制。
#
# 观察点：BASHPID 变了没有；PWD / 变量在括号内外是否不同。

set -uo pipefail

orig=$PWD
echo "== 开始: PWD=$PWD  BASHPID=$BASHPID =="
echo

echo "-- 1. 圆括号：换进程 --"
( cd /tmp; echo "   子 shell: PWD=$PWD  BASHPID=$BASHPID" )
echo "   回来后:   PWD=$PWD  BASHPID=$BASHPID"

echo "-- 2. 花括号：不换进程 --"
{ cd /tmp; echo "   花括号:   PWD=$PWD  BASHPID=$BASHPID"; }
echo "   回来后:   PWD=$PWD   <-- 被改了！"
cd "$orig"
echo "   手动 cd 回来: PWD=$PWD"
echo

echo "-- 3. 变量同理 --"
x=outer
( x=inner; echo "   子 shell 里: x=$x" )
echo "   外面:        x=$x"
{ x=changed; }
echo "   花括号之后:  x=$x"
echo

echo "-- 4. 并发：子 shell 才能真正并行 --"
(
  ( sleep 1; echo "   [A] 1 秒完成" ) &
  ( sleep 1; echo "   [B] 1 秒完成" ) &
  wait
)
echo "   上面两件事总共只花了约 1 秒——花括号做不到这个"
echo

echo "== 想一想 =="
echo "1. 子 shell 真的复制了整块内存吗？还是共享物理页 + 写时复制？"
echo "2. 为什么 ( ) 里改了变量外面没变，但外面改了文件里面能看见？"
echo
echo "   验证：ps -o pid,vsz,rss,comm --ppid $$ ；man 2 fork 里讲 COW 的那段"
