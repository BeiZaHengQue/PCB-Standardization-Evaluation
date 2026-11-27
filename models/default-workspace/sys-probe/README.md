# sys-probe：用脚本给系统做体检

8 个练习，一个练习一个目录。目标不是"学会写 bash"，而是借脚本把
**进程 / 文件描述符 / 管道 / 信号 / 虚拟内存 / 一切皆文件** 这些概念
变成你自己的直觉。

跑完这 8 个，再回到 C 写 `fork + pipe + dup2`，你会发现是同一件事的两种写法。

---

## 环境

跑在 Linux 或 WSL 里（Windows 原生 cmd/PowerShell 不行）。

```bash
sudo apt install strace psmisc procps lsof    # Debian / Ubuntu
```

`strace`、`pstree`(psmisc)、`lsof` 缺失时脚本会跳过对应观察点，不会崩。

## 怎么用

每个目录只有一个 `run.sh`：

```bash
cd sys-probe/ex01-fd
bash run.sh
```

**先读脚本里的注释，再跑。** 每个 `-- 观察点 --` 下面就是你要盯的东西。
最好再开一个终端，按脚本打印的 PID 去 `cat /proc/<pid>/...` 手动看。

如果报 `bash\r: No such file or directory`（Git 换行符搞的）：

```bash
find sys-probe -name '*.sh' -exec sed -i 's/\r$//' {} +
```

---

## 索引

| 目录 | 主题 | 你会看到什么 |
|---|---|---|
| `ex01-fd` | 文件描述符表 | 0/1/2 只是下标；`exec 3>` 是往表里插一项 |
| `ex02-pipe` | 匿名管道与进程树 | 管道两端是两个真进程，`$!`、`wait`、`pipefail` |
| `ex03-fifo` | 命名管道 | 管道是内核对象，可以不属于同一棵进程树；文件大小恒为 0 |
| `ex04-signal` | 信号与 trap | 信号打断 `sleep`；EXIT trap 一定会跑 |
| `ex05-exec` | exec 族 | `bash -c` 是 fork+exec，`exec` 是原地替换 |
| `ex06-subshell` | 子 shell 与花括号 | `( )` 换进程，`{ }` 不换；隔离从哪来 |
| `ex07-proc` | /proc 接口 | 内核把进程状态摊成文件，能自己写 `ps` |
| `ex08-stream` | 一切皆文件 | 小工具用字节流组合；`strace -c` 看系统调用分布 |

---

## 两周节奏

- **第 1 周**：`ex01` → `ex04`，一天一个。跑完别急着下一个，把脚本末尾"想一想"的问题回答一遍。
- **第 2 周**：`ex05` → `ex08`。然后自己改写 `ex07`：加一个 `--tree` 参数，按 PPID 把进程画成树。

## 结束时你应该能回答

1. `ls > out.txt` 里，打开 `out.txt` 的是 `ls` 还是 shell？**在什么时刻**打开的？
2. `a | b` 中间那根管子在内核里长什么样？谁创建、谁在什么时候关闭它？
3. 你在终端按 Ctrl-C，信号发给了谁？为什么管道两端都停了？
4. `/proc/<pid>/maps` 里那些段分别是什么？为什么很多段是 0 字节？
5. 进程 A 的 fd 3 和进程 B 的 fd 3，是同一个东西吗？

答不上来的，回对应练习重跑一遍——**别往下走**，这 5 个问题就是脚本阶段的门槛。

---

## 下一步（脚本阶段之后）

脚本只到**行为层**。当你的问题变成"为什么"——`fork` 后 fd 表是复制还是共享？
管道写满为什么会阻塞？信号为什么能打断 `read` 并产生 `EINTR`？——就该用 C 验证了：

```c
// 两周脚本的终点，是这一行的起点
pipe(fds);
if (fork() == 0) { dup2(fds[1], STDOUT_FILENO); execlp("ls", "ls", NULL); }
```

从 `mini shell`（fork + pipe + dup2）接着往下走。
