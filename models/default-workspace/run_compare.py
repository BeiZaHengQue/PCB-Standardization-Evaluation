# -*- coding: utf-8 -*-
"""两天跑步数据对比图"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import Patch
from matplotlib.lines import Line2D
import numpy as np

for name in ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC"]:
    if any(f.name == name for f in font_manager.fontManager.ttflist):
        plt.rcParams["font.sans-serif"] = [name]
        break
plt.rcParams["axes.unicode_minus"] = False

# ---------------- 原始数据 ----------------
A = dict(label="记录 A", dist=4.48, t=1252, splits=[264, 269, 289, 292], last=(138, 0.48),
         steps=3763, stride=1.19, kcal=230)
B = dict(label="记录 B", dist=4.62, t=1319, splits=[307, 270, 284, 293], last=(165, 0.62),
         steps=3902, stride=1.18, kcal=238)

for r in (A, B):
    r["pace"] = r["t"] / r["dist"]
    r["cad"] = r["steps"] / (r["t"] / 60)
    r["lastpace"] = r["last"][0] / r["last"][1]

def mmss(s):
    s = int(round(s))
    return f"{s//60}:{s%60:02d}"

C_A, C_B = "#0FB3A3", "#F0A044"
BASE = 330.0

fig = plt.figure(figsize=(12.6, 9.0), facecolor="white")
gs = fig.add_gridspec(2, 1, height_ratios=[2.0, 1.0], hspace=0.5,
                      left=0.08, right=0.965, top=0.845, bottom=0.075)

# ---------------- 上：分段配速 ----------------
ax = fig.add_subplot(gs[0])
labels = ["第 1 公里", "第 2 公里", "第 3 公里", "第 4 公里", "末段\n（不足 1 公里）"]
pa = A["splits"] + [A["lastpace"]]
pb = B["splits"] + [B["lastpace"]]
x = np.arange(len(labels)); w = 0.34

ax.bar(x - w/2, [BASE - v for v in pa], w, bottom=pa, color=C_A, zorder=3)
ax.bar(x + w/2, [BASE - v for v in pb], w, bottom=pb, color=C_B, zorder=3)
for xi, v in zip(x - w/2, pa):
    ax.text(xi, v + 6, mmss(v), ha="center", va="top", fontsize=11.5,
            color="white", fontweight="bold", zorder=5)
for xi, v in zip(x + w/2, pb):
    ax.text(xi, v + 6, mmss(v), ha="center", va="top", fontsize=11.5,
            color="white", fontweight="bold", zorder=5)

ax.axhline(A["pace"], color="#333333", lw=1.1, ls=(0, (5, 5)), alpha=0.45, zorder=4)
ax.axhline(B["pace"], color="#333333", lw=1.1, ls=(0, (1.2, 2.2)), alpha=0.45, zorder=4)


ax.set_xticks(x); ax.set_xticklabels(labels, fontsize=11)
ax.set_xlim(-0.62, len(labels) - 0.38)
ax.set_ylim(330, 200)          # 反转：越靠上越快
ticks = [240, 255, 270, 285, 300, 315]
ax.set_yticks(ticks); ax.set_yticklabels([mmss(t) for t in ticks], fontsize=10)
ax.set_ylabel("配速（分钟/公里）", fontsize=10.5, labelpad=8)
ax.grid(axis="y", color="#E9EEF3", lw=0.9, zorder=0)
for s in ("top", "right", "left"):
    ax.spines[s].set_visible(False)
ax.spines["bottom"].set_color("#CDD8E1")
ax.tick_params(axis="both", length=0)
ax.set_title("分段配速对比（柱越高越快）", fontsize=15, fontweight="bold", pad=14, loc="left")

handles = [Patch(color=C_A, label=f"记录 A　4.48 km　平均 4'39\""),
           Patch(color=C_B, label=f"记录 B　4.62 km　平均 4'45\""),
           Line2D([], [], color="#333333", lw=1.1, ls=(0, (5, 5)), alpha=0.5,
                  label="两次的平均配速线")]
ax.legend(handles=handles, loc="upper right", frameon=False, fontsize=10.5,
          handlelength=1.3, handleheight=1.0, borderaxespad=0.2)

ax.annotate("A：第 1 公里最快\n之后一路掉速 28 秒", xy=(3.16, 288), xytext=(2.62, 214),
            fontsize=9.5, color="#5C6C7B", ha="left", va="center",
            arrowprops=dict(arrowstyle="-", color="#B9C6D2", lw=1,
                            connectionstyle="arc3,rad=-0.15"))
ax.annotate("B：5:07 慢开局\n最后一程冲到 4:26", xy=(0.2, 302), xytext=(0.62, 214),
            fontsize=9.5, color="#5C6C7B", ha="left", va="center",
            arrowprops=dict(arrowstyle="-", color="#B9C6D2", lw=1,
                            connectionstyle="arc3,rad=0.15"))

# ---------------- 下：关键指标 ----------------
ax2 = fig.add_subplot(gs[1])
ax2.set_xlim(0, 1); ax2.set_ylim(0, 1); ax2.axis("off")
ax2.set_title("关键指标", fontsize=14, fontweight="bold", loc="left", pad=10)
rows = [
    ("距离",     f"{A['dist']:.2f} km",              f"{B['dist']:.2f} km",              "B 多 0.14 km"),
    ("用时",     "20:52",                            "21:59",                            "B 多 1:07"),
    ("平均配速", "4'39\" /km",                       "4'45\" /km",                       "A 快 6 秒/km"),
    ("平均步频", f"{A['cad']:.0f} 步/分",            f"{B['cad']:.0f} 步/分",            "A 高 3 步/分"),
    ("平均步幅", f"{A['stride']:.2f} m",             f"{B['stride']:.2f} m",             "基本相同"),
    ("热量",     f"{A['kcal']} kcal（{A['kcal']/A['dist']:.0f}/km）", f"{B['kcal']} kcal（{B['kcal']/B['dist']:.0f}/km）", "基本相同"),
]
cx = [0.0, 0.19, 0.44, 0.68]
for j, hh in enumerate(["指标", "记录 A", "记录 B", "对比"]):
    ax2.text(cx[j], 0.94, hh, fontsize=10.8, fontweight="bold", color="#33475B", va="center")
ax2.plot([0, 0.99], [0.875, 0.875], color="#D8E1E9", lw=1.1)
for i, (k, a, b, d) in enumerate(rows):
    y = 0.79 - i * 0.132
    ax2.text(cx[0], y, k, fontsize=10.8, color="#5C6C7B", va="center")
    ax2.text(cx[1], y, a, fontsize=11.2, color=C_A, fontweight="bold", va="center")
    ax2.text(cx[2], y, b, fontsize=11.2, color=C_B, fontweight="bold", va="center")
    ax2.text(cx[3], y, d, fontsize=10.2, color="#7C8B99", va="center")

fig.suptitle("两天跑步数据对比 · 4.5 公里节奏跑", fontsize=19, fontweight="bold",
             x=0.08, ha="left", y=0.965)
fig.text(0.08, 0.917,
         "两次的距离、时长、配速都很接近，差别主要在配速分布和步频上",
         fontsize=10.8, color="#7C8B99", ha="left")
fig.text(0.08, 0.022,
         f"两天合计：{A['dist']+B['dist']:.2f} km · 42:51 · {A['kcal']+B['kcal']} kcal · {A['steps']+B['steps']} 步",
         fontsize=10.5, color="#95A3B0", ha="left")

fig.savefig("run_compare.png", dpi=170, facecolor="white")
print("saved")
