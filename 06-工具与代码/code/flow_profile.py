"""
flow_profile.py —— 单账户画像 + 对手信号表（05-01 / 05-02）

用法：
  python flow_profile.py --file data/fraud_tx.csv --owner 嫌疑人陈某 --window 60 --out out
  --owner 支持子串匹配；不填则取流水行数最多的账户
输出：
  终端打印画像指标与对手表；out/ 下写 3 个 csv（画像、对手信号表、FIFO 分配表）
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

import fundflow as ff

pd.set_option("display.width", 200)
pd.set_option("display.max_columns", 30)
pd.set_option("display.unicode.east_asian_width", True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--owner", default=None)
    ap.add_argument("--window", type=int, default=60, help="快进快出时间窗（分钟）")
    ap.add_argument("--out", default="out")
    a = ap.parse_args()

    print(f"文件 SHA-256: {ff.sha256(a.file)}")
    tx = ff.load_tx(a.file)
    if a.owner:
        owners = [o for o in tx.acct_owner.unique() if a.owner in o]
        if len(owners) != 1:
            raise SystemExit(f"--owner 匹配到 {len(owners)} 个账户：{owners}")
        owner = owners[0]
    else:
        owner = tx.acct_owner.value_counts().idxmax()
    all_cards = tx[tx.acct_owner == owner]
    cards = all_cards.acct_no.unique()
    print(f"户名：{owner}，{len(cards)} 张卡（尾号 {', '.join(c[-4:] for c in cards)}），共 {len(all_cards)} 行")
    rep = ff.check_balance(all_cards)
    print(f"时间精度：{all_cards.tx_time.dt.second.nunique() > 1 and '秒' or '日/分'}")
    print(f"余额校验：{'通过' if rep['passed'] else '未通过'}  通过 {rep['ok']} 行，失败 {rep['bad']} 行，跳过 {rep['skipped']} 行；首个失败行 {rep['first_fail'] or '无'}")
    if not rep["passed"]:
        raise SystemExit("余额校验未通过，请先回到 03-01 第 3 节排查，再继续分析。")
    own = all_cards[all_cards.cp_name != owner]  # 剔除本人各卡之间的互转（余额校验后再剔除）
    print(f"其中本人各卡互转 {len(all_cards) - len(own)} 行，已剔除")
    df = own.sort_values(["tx_time", "src_row"]).reset_index(drop=True)

    m = ff.account_metrics(df, a.window)
    alloc = m.pop("_alloc")
    prof = pd.DataFrame({"指标": list(m), "数值": [round(v, 4) if isinstance(v, float) else v for v in m.values()]})
    print("\n== 画像指标 ==")
    print(prof.to_string(index=False))

    print("\n== 对手类型分布（流出） ==")
    print(df[df.direction == "out"].groupby("cp_type").amount.agg(["size", "sum"]).round(2).to_string())

    t = ff.counterparty_table(df, {**m, "_alloc": alloc})
    print("\n== 对手信号表（按上级证据分排序） ==")
    cols = ["对手类型", "笔数流入", "笔数流出", "流入", "流出", "净额(流出-流入)", "流入占比", "流出占比", "互惠",
            "经其流出占流入比", "贡献流入的对手数", "重复金额种数(流入)", "关键词", "上级证据分", "下级证据分", "同伙证据分"]
    print(t[cols].round(3).to_string())

    print("\n== 佣金比值（按周：对手流入 / 本账户对自然人流出） ==")
    for cp in t.index[t["上级证据分"] >= 2][:5]:
        r = ff.commission_ratio(df, cp)
        if len(r):
            print(f"{cp}: " + ", ".join(f"{k}: {v:.3%}" for k, v in r.items()))

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    prof.to_csv(out / f"{owner}_profile.csv", index=False, encoding="utf-8-sig")
    t.to_csv(out / f"{owner}_counterparties.csv", encoding="utf-8-sig")
    alloc.to_csv(out / f"{owner}_allocation.csv", index=False, encoding="utf-8-sig")
    print(f"\n已写出 3 个文件到 {out.resolve()}")


if __name__ == "__main__":
    main()
