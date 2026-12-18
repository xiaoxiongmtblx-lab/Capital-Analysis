"""
network_roles.py —— 多账户网络：节点指标、角色、层级、社区（05-03）

用法：
  python network_roles.py --file data/fraud_tx.csv --suspect 嫌疑人
输出：终端打印节点表；out/ 下写 nodes.csv。网络图请用 Gephi / yEd 读 nodes.csv + 自行导出边表。
"""
from __future__ import annotations

import argparse
from pathlib import Path

import networkx as nx
import pandas as pd

import fundflow as ff

pd.set_option("display.width", 220)
pd.set_option("display.max_columns", 30)
pd.set_option("display.unicode.east_asian_width", True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--suspect", default=None)
    ap.add_argument("--out", default="out")
    ap.add_argument("--show-sources", action="store_true", help="显示源头/付款方节点")
    a = ap.parse_args()

    tx = ff.load_tx(a.file)
    G = ff.build_graph(tx)
    nodes = ff.node_table(G, tx)
    print(f"网络：{G.number_of_nodes()} 个节点（自然人账户持有人），{G.number_of_edges()} 条边")
    print("\n== 节点表 ==")
    show = nodes if a.show_sources else nodes[nodes["角色"] != "源头/付款方"]
    print(show.round(4).to_string(index=False))
    print(f"（另有 {(nodes['角色'] == '源头/付款方').sum()} 个源头/付款方节点未显示）")

    if a.suspect:
        s = [n for n in nodes["节点"] if a.suspect in n]
        for n in s:
            row = nodes[nodes["节点"] == n].iloc[0]
            ups = sorted(G.successors(n), key=lambda c: -G[n][c]["amt"])
            downs = sorted(G.predecessors(n), key=lambda c: -G[c][n]["amt"])
            print(f"\n== {n} ==  角色 {row['角色']}，层级 {row['层级']}，入度 {row['入度']}，出度 {row['出度']}")
            print("  资金下游（它把钱转给谁）：" + ", ".join(f"{c}({G[n][c]['amt']:,.0f})" for c in ups[:5]))
            print("  资金上游（谁把钱转给它）：" + f"{len(downs)} 个，前 5：" + ", ".join(f"{c}({G[c][n]['amt']:,.0f})" for c in downs[:5]))

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    nodes.to_csv(out / "nodes.csv", index=False, encoding="utf-8-sig")
    edges = nx.to_pandas_edgelist(G).sort_values("amt", ascending=False)
    edges.to_csv(out / "edges.csv", index=False, encoding="utf-8-sig")
    print(f"\n已写出 {out.resolve()}\\nodes.csv 与 edges.csv")


if __name__ == "__main__":
    main()
