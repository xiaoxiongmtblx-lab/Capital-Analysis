"""
flow_viz.py —— 资金流动网络可视化：导出布局好的数据 + 可交互网页 + 静态图

思路（见 06-工具与代码/notes/01-工具地图.md 第 7 节）：Python 负责算指标、定层级、排坐标，
前端只负责画。坐标固定写进数据，所以每次打开的图都一样；"动"只体现在按日回放和流动光点上。

用法：
  python flow_viz.py --file data/fraud_tx.csv --out viz --title 电诈资金链
输出（out 目录）：
  flow_anim.html   浏览器直接打开：播放/拖动日期、合并或展开源头、过滤小额边、点击节点看上下游；
                   编辑模式下可拖动节点、新增节点/资金流（可标为"假设"）、导出/导入编辑 JSON
  flow_data.js     网页用的数据（坐标、角色、每条边的逐日累计金额）
  flow_viz.js      网页用的绘图脚本
  network.png      静态图，可直接放进报告
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

import fundflow as ff

ROLE_COLOR = {
    "源头/付款方": "#9aa5b1", "收集端": "#f28e2b", "过账层": "#4e79a7", "中层/代理(向下返利)": "#b07aa1",
    "中层/代理(多进多出)": "#b07aa1", "归集户": "#59a14f", "出口(取现/虚拟币)": "#e15759", "混合/待定": "#bab0ac",
}
LEVEL_NAME = ["源头", "一级", "二级", "三级", "四级", "五级"]
COL_GAP = 2.0
ROW_GAP = 1.0


def _level_name(lv: int) -> str:
    return LEVEL_NAME[lv] if lv < len(LEVEL_NAME) else f"{lv + 1}级"


def build_views(tx: pd.DataFrame) -> dict:
    """返回 {dates, merged: {nodes, edges, cols}, detail: {...}}。"""
    G = ff.build_graph(tx)
    nt = ff.node_table(G, tx)
    edges = ff.directed_edges(tx)
    edges = edges[edges.apply(lambda r: G.has_edge(r.u, r.v), axis=1)]
    edges["day"] = edges.tx_time.dt.strftime("%Y-%m-%d")
    dates = sorted(edges.day.unique())
    # 每条边的逐日累计金额
    daily = edges.groupby(["u", "v", "day"]).amount.sum().unstack("day").reindex(columns=dates).fillna(0.0)
    series = {(u, v): np.cumsum(row.values).round(2).tolist() for (u, v), row in daily.iterrows()}

    level = {n: (int(lv) if pd.notna(lv) else None) for n, lv in zip(nt["节点"], nt["层级"])}
    role = dict(zip(nt["节点"], nt["角色"]))
    known = max([l for l in level.values() if l is not None], default=-1)
    other_col = known + 1
    for n, l in level.items():
        if l is None:
            level[n] = other_col  # 链条之外的生活往来对手，单独放一列

    def node_dict(n: str, nid: str, name: str, x: float, y: float, amt: float, size_amt: float, first_day: int) -> dict:
        r = role.get(n, "源头/付款方")
        return {"id": nid, "name": name, "x": round(x, 3), "y": round(y, 3), "role": r,
                "color": ROLE_COLOR.get(r, "#bab0ac"), "level": level.get(n, 0), "levelName": _level_name(level.get(n, 0)),
                "amount": round(float(amt), 2), "sizeAmt": round(float(size_amt), 2), "firstDay": first_day,
                "in": round(float(nt.set_index("节点").loc[n, "流入"]), 2) if n in set(nt["节点"]) else 0.0,
                "out": round(float(nt.set_index("节点").loc[n, "流出"]), 2) if n in set(nt["节点"]) else 0.0}

    first_day = {}
    for (u, v), row in daily.iterrows():
        nz = np.nonzero(row.values)[0]
        if len(nz):
            first_day[u] = min(first_day.get(u, len(dates)), int(nz[0]))
            first_day[v] = min(first_day.get(v, len(dates)), int(nz[0]))

    def layout(non_sources: list[str]) -> dict:
        """非源头节点按列（层级）、列内按金额排位；返回 {节点: (x, y)}。"""
        pos, ranks = {}, {}
        for lv in sorted({level[n] for n in non_sources}):
            col = sorted([n for n in non_sources if level[n] == lv],
                         key=lambda n: -(G.in_degree(n, weight="amt") + G.out_degree(n, weight="amt")))
            for i, n in enumerate(col):
                pos[n] = (lv * COL_GAP, -i * ROW_GAP)
                ranks[n] = i
        return pos

    def edge_list(mapping: dict[str, str]) -> list[dict]:
        grouped: dict[tuple[str, str], dict] = {}
        for (u, v), s in series.items():
            if u not in mapping or v not in mapping:
                continue
            key = (mapping[u], mapping[v])
            if key[0] == key[1]:
                continue
            if key in grouped:
                g = grouped[key]
                g["series"] = (np.array(g["series"]) + np.array(s)).tolist()
                g["n"] += int(G[u][v]["n"])
            else:
                grouped[key] = {"s": key[0], "t": key[1], "u": u, "v": v, "n": int(G[u][v]["n"]), "series": list(s)}
        for g in grouped.values():
            g["series"] = np.round(g["series"], 2).tolist()
            g["amt"] = g["series"][-1]
        return sorted(grouped.values(), key=lambda g: -g["amt"])

    amt_of = {n: G.in_degree(n, weight="amt") + G.out_degree(n, weight="amt") for n in G.nodes}
    size_of = {n: max(amt_of.get(n, 0.0),
                      float(nt.set_index("节点").loc[n, ["流入", "流出"]].sum()) if n in set(nt["节点"]) else 0.0)
               for n in G.nodes}
    sources = [n for n in G.nodes if level[n] == 0]
    non_sources = [n for n in G.nodes if level[n] != 0]
    pos = layout(non_sources)
    cols = [{"x": lv * COL_GAP, "name": "其他往来" if lv == other_col else _level_name(lv)}
            for lv in sorted({level[n] for n in G.nodes})]

    # ---- 合并视图：同一收款方的源头合并成一个"×× 的付款方 ×N"节点，与收款方同一行
    m_nodes, m_map = [], {}
    groups: dict[str, list[str]] = {}
    for s in sources:
        groups.setdefault(sorted(G.successors(s))[0], []).append(s)
    for tgt, members in groups.items():
        nid = f"SRC:{tgt}"
        m_map[tgt] = tgt
        x, y = pos[tgt]
        m_nodes.append({**node_dict(members[0], nid, f"付款方 ×{len(members)}", 0.0, y,
                                     sum(amt_of[m] for m in members), sum(size_of[m] for m in members),
                                     min(first_day.get(m, len(dates)) for m in members)),
                          "count": len(members), "recip": sum(1 for m in members if G.has_edge(tgt, m))})
        for m in members:
            m_map[m] = nid
    for n in non_sources:
        m_map[n] = n
        x, y = pos[n]
        m_nodes.append(node_dict(n, n, n, x, y, amt_of[n], size_of[n], first_day.get(n, len(dates))))
    # ---- 明细视图：源头逐个画出，围绕各自收款方上下排开
    d_nodes, d_map = [], {}
    for n in non_sources:
        d_map[n] = n
        x, y = pos[n]
        d_nodes.append(node_dict(n, n, n, x, y, amt_of[n], size_of[n], first_day.get(n, len(dates))))
    for tgt, members in groups.items():
        y0 = pos[tgt][1]
        for i, m in enumerate(members):
            d_map[m] = m
            spread = min(0.16 * len(members), 3.2)
            d_nodes.append(node_dict(m, m, m, 0.0, y0 + spread * (i / max(len(members) - 1, 1) - 0.5),
                                     amt_of[m], size_of[m], first_day.get(m, len(dates))))
    return {"dates": dates, "cols": cols, "roles": list(ROLE_COLOR), "levelNames": LEVEL_NAME + ["其他往来"],
            "merged": {"nodes": m_nodes, "edges": edge_list(m_map)}, "detail": {"nodes": d_nodes, "edges": edge_list(d_map)}}


def apply_edits(data: dict, edit: dict) -> dict:
    """把网页编辑器导出的 JSON（位置 / 节点修改 / 新增节点 / 新增边 / 删除）套到数据上，与 flow_viz.js 的 materialize 同规则。
    """
    nd = len(data["dates"])
    pos, meta = edit.get("pos", {}), edit.get("nodes", {})
    rm_n, rm_e = set(edit.get("removedNodes", [])), set(edit.get("removedEdges", []))
    for key in ("merged", "detail"):
        v = data[key]
        nodes = []
        for n in v["nodes"]:
            if n["id"] in rm_n:
                continue
            n = {**n, "hyp": False, **meta.get(n["id"], {})}
            if n["id"] in pos:
                n["x"], n["y"] = pos[n["id"]]
            nodes.append(n)
        for a in edit.get("addedNodes", []):
            if a["id"] in rm_n:
                continue
            n = {"firstDay": 0, "in": 0.0, "out": 0.0, "sizeAmt": 0.0, "hyp": True, "note": "", **a, **meta.get(a["id"], {})}
            if a["id"] in pos:
                n["x"], n["y"] = pos[a["id"]]
            nodes.append(n)
        by_id = {n["id"]: n for n in nodes}
        edges = []
        for e in v["edges"]:
            if f'{e["s"]}|{e["t"]}' in rm_e or e["s"] not in by_id or e["t"] not in by_id:
                continue
            edges.append({**e, "key": f'{e["s"]}|{e["t"]}', "hyp": False, "note": ""})
        for a in edit.get("addedEdges", []):
            if a["id"] in rm_e or a["s"] not in by_id or a["t"] not in by_id:
                continue
            day = max(0, min(int(a.get("day", 0)), nd - 1))
            edges.append({**a, "key": a["id"], "hyp": bool(a.get("hyp", True)),
                          "series": [a["amt"] if d >= day else 0.0 for d in range(nd)],
                          "u": by_id[a["s"]]["name"], "v": by_id[a["t"]]["name"]})
        for a in edit.get("addedNodes", []):
            n = by_id.get(a["id"])
            if n is None:
                continue
            inc = [e for e in edges if e["t"] == a["id"]]
            out = [e for e in edges if e["s"] == a["id"]]
            n["in"] = float(sum(e["amt"] for e in inc)); n["out"] = float(sum(e["amt"] for e in out))
            n["sizeAmt"] = n["in"] + n["out"]
            firsts = [next((i for i, x in enumerate(e["series"]) if x > 0), None) for e in inc + out]
            firsts = [f for f in firsts if f is not None]
            n["firstDay"] = min(firsts) if firsts else 0
        data[key] = {"nodes": nodes, "edges": edges}
    return data


def write_web(data: dict, title: str, out: Path, lib: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "flow_data.js").write_text("window.FLOW_DATA = " + json.dumps(data, ensure_ascii=False) + ";\n", encoding="utf-8")
    shutil.copy(Path(__file__).with_name("flow_viz.js"), out / "flow_viz.js")
    (out.parent / "lib").mkdir(parents=True, exist_ok=True)      # 多个场景共用一份图表库
    shutil.copy(lib, out.parent / "lib" / lib.name)
    html = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>__TITLE__ - 资金流动网络</title>
<style>
body{margin:0;font-family:"Microsoft YaHei",system-ui,sans-serif;background:#f5f6f8;color:#222}
header{display:flex;flex-wrap:wrap;gap:14px;align-items:center;padding:10px 16px;background:#fff;border-bottom:1px solid #e3e5e8}
header h1{font-size:16px;margin:0 12px 0 0}
label{font-size:13px;color:#444}
button,select{font-size:13px;padding:3px 10px}
#wrap{display:flex;height:calc(100vh - 142px)}
#chart{flex:1;min-width:240px}
#side{flex:0 0 320px;width:320px;min-width:0;overflow:auto;background:#fff;border-left:1px solid #e3e5e8;padding:10px 14px;font-size:13px}
@media (max-width:860px){#wrap{flex-direction:column;height:auto}#chart{flex:none;height:62vh}#side{flex:none;width:auto;border-left:none;border-top:1px solid #e3e5e8}}
#side h2{font-size:14px;margin:4px 0 8px}
#side table{border-collapse:collapse;width:100%}
#side td{padding:2px 4px;border-bottom:1px solid #f0f0f0;white-space:nowrap}
#side td:nth-child(2){text-align:right}
.hint{color:#888;font-size:12px}
#bar{padding:6px 16px;background:#fff;border-bottom:1px solid #e3e5e8;display:flex;gap:14px;align-items:center}
#tools{display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:6px 16px;background:#fff;border-bottom:1px solid #e3e5e8}
#tools label{display:flex;align-items:center;gap:4px}
.hyp{color:#b35c00;font-size:12px}
.form label{display:flex;gap:6px;align-items:center;margin:4px 0}
.form input[type=text],.form input:not([type]){width:150px}
.form input[type=number]{width:110px}
#date{font-weight:bold;min-width:96px}
input[type=range]{width:320px}
</style></head>
<body>
<header><h1>__TITLE__ · 资金流动网络</h1>
<label><input type="checkbox" id="merged" checked> 合并源头节点（取消则展开全部付款方）</label>
<label>最小边金额 <select id="minAmt">
<option value="0">不限</option><option value="1000">≥ 1 千</option><option value="10000" selected>≥ 1 万</option>
<option value="50000">≥ 5 万</option><option value="200000">≥ 20 万</option></select></label>
<button id="play">▶ 播放</button>
<label>速度 <select id="speed"><option value="1200">慢</option><option value="600" selected>中</option><option value="250">快</option></select></label>
<span class="hint">点击节点查看上下游；滚轮缩放；编辑模式下可拖动节点</span></header>
<div id="bar"><span id="date"></span><input type="range" id="day" min="0" value="0"></div>
<div id="tools">
<label><input type="checkbox" id="edit"> 编辑模式</label>
<button id="addNode" disabled>＋ 节点</button><button id="addEdge" disabled>＋ 资金流</button>
<label><input type="checkbox" id="showHyp" checked> 显示假设</label>
<button id="export">导出 JSON</button><button id="import">导入 JSON</button><button id="reset">还原</button>
<input type="file" id="file" accept=".json" hidden>
<span id="modeHint" class="hint"></span></div>
<div id="wrap"><div id="chart"></div><div id="side"><h2>节点详情</h2><div class="hint">尚未选择节点</div></div></div>
<script src="../lib/echarts.min.js"></script>
<script src="flow_data.js"></script>
<script src="flow_viz.js"></script>
</body></html>
"""
    (out / "flow_anim.html").write_text(html.replace("__TITLE__", title), encoding="utf-8")


def draw_static(data: dict, title: str, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False
    v = data["merged"]
    nodes = {n["id"]: n for n in v["nodes"]}
    amts = np.array([e["amt"] for e in v["edges"]]) / 2
    fig, ax = plt.subplots(figsize=(14, 8), dpi=150)
    for e in v["edges"]:
        a, b = nodes[e["s"]], nodes[e["t"]]
        hyp = e.get("hyp")
        ax.plot([a["x"], b["x"]], [a["y"], b["y"]], color="#d9822b" if hyp else "#4e79a7",
                lw=0.6 + 4 * math.sqrt(e["amt"] / amts.max()), alpha=0.8 if hyp else 0.35, zorder=1,
                linestyle="--" if hyp else "-")
    for n in v["nodes"]:
        ax.scatter(n["x"], n["y"], s=40 + 900 * math.sqrt(n["sizeAmt"] / max(m["sizeAmt"] for m in v["nodes"])),
                   color=n.get("color") or "#9aa5b1", edgecolor="#d9822b" if n.get("hyp") else "white",
                   linewidth=1.8 if n.get("hyp") else 1, zorder=3)
        if n["id"].startswith("SRC:") or not n["role"].startswith("源头") or n.get("hyp"):
            left = n["x"] == 0 and not n.get("hyp")
            ax.annotate(n["name"], (n["x"], n["y"]), xytext=(-14, 0) if left else (0, 13), textcoords="offset points",
                        ha="right" if left else "center", va="center", fontsize=9,
                        bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.85))
    for c in data["cols"]:
        ax.text(c["x"], 0.6, c["name"], ha="center", fontsize=11, color="#555")
    ax.set_xticks([]); ax.set_yticks([])
    ax.margins(x=0.08, y=0.12)
    ax.set_title(f"{title}：资金流动网络（边宽 ∝ 金额，合并源头节点）", fontsize=13)
    handles = [plt.Line2D([], [], marker="o", linestyle="none", markerfacecolor=c, markersize=9, label=r)
               for r, c in ROLE_COLOR.items() if any(n["role"] == r for n in v["nodes"])]
    if any(n.get("hyp") for n in v["nodes"]) or any(e.get("hyp") for e in v["edges"]):
        handles.append(plt.Line2D([], [], marker="o", linestyle="none", markerfacecolor="#9aa5b1", markeredgecolor="#d9822b",
                                  markersize=9, label="假设节点"))
        handles.append(plt.Line2D([], [], color="#d9822b", linestyle="--", label="假设资金流"))
    ax.legend(handles=handles, loc="lower right", fontsize=9, frameon=False)
    for s in ("top", "right", "left", "bottom"):
        ax.spines[s].set_visible(False)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--out", default="viz")
    ap.add_argument("--title", default="资金流动网络")
    ap.add_argument("--name", default="", help="输出文件名前缀（默认按场景）")
    ap.add_argument("--only", default="", help="只用这些户名的流水（逗号分隔），模拟只调证到个别人的情况")
    ap.add_argument("--edits", default="", help="网页编辑器导出的 JSON，套用后重新出图")
    a = ap.parse_args()
    tx = ff.load_tx(a.file)
    if a.only:
        keep = [s.strip() for s in a.only.split(",") if s.strip()]
        tx = tx[tx.acct_owner.isin(keep)].reset_index(drop=True)
        print(f"只用 {len(keep)} 个户名的流水：{len(tx)} 行")
    data = build_views(tx)
    if a.edits:
        apply_edits(data, json.loads(Path(a.edits).read_text(encoding="utf-8")))
    tag = a.name or Path(a.file).stem.replace("_tx", "")
    if a.only:
        tag += "_partial"
    out = Path(a.out) / tag
    write_web(data, a.title, out, Path(__file__).with_name("lib") / "echarts.min.js")
    draw_static(data, a.title, out / "network.png")
    (out / "flow_data.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    v = data["merged"]
    print(f"{len(data['dates'])} 天，合并视图 {len(v['nodes'])} 个节点 / {len(v['edges'])} 条边；"
          f"明细视图 {len(data['detail']['nodes'])} 个节点")
    print(f"已写出 {out.resolve()} 下的 flow_anim.html（浏览器打开）、network.png、flow_data.json")
