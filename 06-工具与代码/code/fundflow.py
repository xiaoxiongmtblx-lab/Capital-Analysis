"""
fundflow.py —— 资金分析公共函数库（配合知识库 03 / 05 模块）

标准流水 schema（列名）：
  acct_owner, acct_no, tx_time, direction(in/out), amount(>0), balance,
  cp_name, cp_acct, cp_bank, channel, tx_type, summary, tx_id
"""
from __future__ import annotations

import hashlib
import re
from collections import defaultdict, deque
from pathlib import Path

import numpy as np
import pandas as pd

SCHEMA = [
    "acct_owner", "acct_no", "tx_time", "direction", "amount", "balance",
    "cp_name", "cp_acct", "cp_bank", "channel", "tx_type", "summary", "tx_id",
]

# 03-01 第 5 节：机构型对手
INSTITUTION_PATTERNS = [
    ("支付通道", r"财付通|备付金|支付宝|网联|银联|快钱|易宝|汇付|连连|京东支付|度小满"),
    ("虚拟币", r"USDT|U商|买U|卖U|买币|卖币|币商|OKX|火币|币安|泰达"),
    ("取现", r"ATM|取现"),
    ("消费", r"美团|京东|拼多多|滴滴|超市|加油站|便利店|餐厅|电影"),
    ("理财借贷", r"证券|基金|理财|消费金融|贷款|信用卡|分期|还款"),
    ("公共", r"税务|社保|医保|公积金|金库|电网|电力|燃气|水务|移动|联通|电信"),
    ("对公", r"公司|集团|商行|工作室|厂$|店$"),
]

# 03-02 第 6 节：关键词
KEYWORDS = {
    "佣金返利": r"佣金|提成|返点|返利|分红|奖励|工资|劳务|结算|奖金",
    "跑分": r"任务|保证金|抢单|接单|兼职|日结",
    "传销": r"申购|份额|入门费|推荐奖|辅导奖|级别|上交",
    "赌博": r"上分|下分|充值|提现|额度|筹码",
    "虚拟币": r"\bU\b|USDT|泰达|买币|卖币|币商|提币",
    "钱庄": r"货款|采购款|往来款|代付|换汇",
    "非法集资": r"投资|理财|本金|利息|收益|返本",
}


def sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tag_institution(name: str, summary: str) -> str:
    text = f"{name or ''} {summary or ''}"
    for label, pat in INSTITUTION_PATTERNS:
        if re.search(pat, text, flags=re.I):
            return label
    return "自然人"


def hit_keywords(text: str) -> str:
    hits = [k for k, pat in KEYWORDS.items() if re.search(pat, text or "", flags=re.I)]
    return "|".join(hits)


def load_tx(path: str | Path) -> pd.DataFrame:
    """读取 csv / xlsx，统一类型，补 cp_type 与 src_row。要求列名已符合 SCHEMA。"""
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xls"):
        df = pd.read_excel(path, dtype=str)
    else:
        df = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
    df = df[[c for c in SCHEMA if c in df.columns]].copy()
    df["tx_time"] = pd.to_datetime(df["tx_time"])
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce")
    df["balance"] = pd.to_numeric(df.get("balance"), errors="coerce")
    df["direction"] = df["direction"].astype(str).str.strip().str.lower().map(
        {"in": "in", "out": "out", "贷": "in", "借": "out", "c": "in", "d": "out"}
    )
    if df["direction"].isna().any():
        bad = int(df["direction"].isna().sum())
        raise ValueError(f"{bad} 行 direction 无法识别（只接受 in/out/贷/借/C/D）")
    df["src_row"] = np.arange(2, len(df) + 2)  # 假设第 1 行是表头
    df["cp_type"] = [tag_institution(n, s) for n, s in zip(df["cp_name"], df["summary"])]
    df["kw"] = [hit_keywords(f"{n} {s}") for n, s in zip(df["cp_name"], df["summary"])]
    return df.sort_values(["acct_no", "tx_time", "src_row"]).reset_index(drop=True)


def check_balance(df: pd.DataFrame, tol: float = 0.01) -> dict:
    """03-01 第 3 节：余额校验。返回报告 dict，含每个账号的首个失败行。"""
    ok = bad = skipped = 0
    first_fail = {}
    for acct, g in df.groupby("acct_no", sort=False):
        g = g.sort_values(["tx_time", "src_row"])
        prev = None
        for r in g.itertuples():
            if prev is None or pd.isna(r.balance) or pd.isna(prev):
                skipped += 1
            else:
                expected = prev + (r.amount if r.direction == "in" else -r.amount)
                if abs(expected - r.balance) <= tol:
                    ok += 1
                else:
                    bad += 1
                    first_fail.setdefault(acct, int(r.src_row))
            prev = r.balance
    passed = bad == 0 and ok > 0
    return {"passed": passed, "ok": ok, "bad": bad, "skipped": skipped, "first_fail": first_fail}


def fifo_allocate(df: pd.DataFrame, window_min: int = 60) -> pd.DataFrame:
    """05-04：FIFO 近似分配。每笔流出按时间先后消耗之前的流入。
    返回列：in_row, out_row, in_cp, out_cp, amount, dwell_min, within_window"""
    q: deque = deque()
    rows = []
    for r in df.itertuples():
        if r.direction == "in":
            q.append([r.src_row, r.amount, r.tx_time, r.cp_name])
        else:
            need = r.amount
            while need > 1e-9 and q:
                head = q[0]
                take = min(need, head[1])
                dwell = (r.tx_time - head[2]).total_seconds() / 60
                rows.append((head[0], r.src_row, head[3], r.cp_name, take, dwell, dwell <= window_min))
                head[1] -= take
                need -= take
                if head[1] <= 1e-9:
                    q.popleft()
            if need > 1e-9:  # 期初余额支付的流出
                rows.append((None, r.src_row, None, r.cp_name, need, np.nan, False))
    return pd.DataFrame(rows, columns=["in_row", "out_row", "in_cp", "out_cp", "amount", "dwell_min", "within_window"])


def dwell_times(df: pd.DataFrame, keep_tol: float = 0.05) -> pd.DataFrame:
    """03-02 §2.3/2.4：对每笔流入，从其入账时刻起向后累加流出，直到累计流出 ≥ 该笔流入金额 × (1 - keep_tol)，
    这段时间就是"覆盖时长"（允许卡主截留 ≤5% 的零头）。不受 FIFO 队头残留影响，用于快进快出率与停留时长。
    返回列：src_row, cp_name, amount, dwell_min, covered"""
    inn = df[df.direction == "in"].reset_index()
    outs = df[df.direction == "out"]
    if outs.empty:
        return pd.DataFrame({"src_row": inn.src_row, "cp_name": inn.cp_name, "amount": inn.amount,
                             "dwell_min": np.nan, "covered": False})
    o_t = outs.tx_time.values.astype("datetime64[ns]").astype("int64")
    o_c = np.cumsum(outs.amount.values)
    i_t = inn.tx_time.values.astype("datetime64[ns]").astype("int64")
    before = np.searchsorted(o_t, i_t, side="left")           # 入账前的流出笔数
    c_before = np.where(before > 0, o_c[np.maximum(before - 1, 0)], 0.0)
    target = c_before + inn.amount.values * (1 - keep_tol)
    k = np.searchsorted(o_c, target, side="left")             # 累计流出首次达到目标的位置
    k = np.minimum(k, len(o_c) - 1)
    covered = o_c[k] >= target - 1e-9
    dwell = np.where(covered, (o_t[k] - i_t) / 6e10, np.nan)  # ns → min
    return pd.DataFrame({"src_row": inn.src_row, "cp_name": inn.cp_name, "amount": inn.amount,
                         "dwell_min": dwell, "covered": covered})


def _share(a: float, b: float) -> float:
    return a / b if b else float("nan")


def account_metrics(df: pd.DataFrame, window_min: int = 60) -> dict:
    """03-02：12 项画像指标 + 标签。df 为单个账户的流水。"""
    inn, out = df[df.direction == "in"], df[df.direction == "out"]
    IN, OUT = inn.amount.sum(), out.amount.sum()
    person_in = inn[inn.cp_type == "自然人"]
    person_out = out[out.cp_type == "自然人"]
    alloc = fifo_allocate(df)          # 仅用于"流入→流出"分配表（05-04）
    dw = dwell_times(df)               # 用于停留时长 / 快进快出率
    dwell = dw.dwell_min
    fast_amt = dw.amount[dw.covered & (dwell <= window_min)].sum()
    days = df.tx_time.dt.normalize().nunique()
    # 日终余额 / 当日流入
    daily = df.groupby(df.tx_time.dt.normalize()).apply(
        lambda g: (g.balance.iloc[-1], g[g.direction == "in"].amount.sum()), include_groups=False
    )
    daily = pd.DataFrame(list(daily.values), columns=["eod", "inflow"])
    day_clear = float(((daily.eod < 0.1 * daily.inflow) & (daily.inflow > 0)).mean()) if len(daily) else np.nan
    hour = df.tx_time.dt.hour
    m = {
        "期间": f"{df.tx_time.min():%Y-%m-%d} ~ {df.tx_time.max():%Y-%m-%d}",
        "笔数": len(df), "流入总额": IN, "流出总额": OUT, "净额": IN - OUT,
        "活跃天数": days, "日均流水": (IN + OUT) / days if days else np.nan,
        "过账比(OUT/IN)": _share(OUT, IN),
        "沉淀率(期末余额/流入)": _share(df.balance.iloc[-1] if pd.notna(df.balance.iloc[-1]) else np.nan, IN),
        "快进快出率": _share(fast_amt, IN),
        "停留中位数(分)": float(dwell.median()) if len(dwell) else np.nan,
        "日清天数占比": day_clear,
        "对手数": df.cp_name.nunique(),
        "Top1流入占比": _share(person_in.groupby("cp_name").amount.sum().max(), IN) if len(person_in) else np.nan,
        "Top1流出占比": _share(person_out.groupby("cp_name").amount.sum().max(), OUT) if len(person_out) else np.nan,
        "互惠率": np.nan,
        "夜间占比(0-6点)": float((hour < 6).mean()),
        "整数率": float((out.amount % 1000 == 0).mean()) if len(out) else np.nan,
        "机构对手占比(流出)": _share(out[out.cp_type != "自然人"].amount.sum(), OUT),
        "取现占流出比": _share(out[out.cp_type == "取现"].amount.sum(), OUT),
        "虚拟币占流出比": _share(out[out.cp_type == "虚拟币"].amount.sum(), OUT),
        "关键词命中": int((df.kw != "").sum()),
    }
    ins = set(person_in.cp_name)
    outs = set(person_out.cp_name)
    both = ins & outs
    m["互惠率"] = len(both) / len(ins | outs) if (ins | outs) else np.nan
    # 03-02 第 7 节标签（经验阈值）
    pr, fr, sv = m["过账比(OUT/IN)"], m["快进快出率"], m["沉淀率(期末余额/流入)"]
    labels = []
    if np.isfinite(pr) and 0.9 <= pr <= 1.05 and fr > 0.7 and sv < 0.05:
        labels.append("过账卡")
    if np.isfinite(pr) and pr < 0.3 and m["对手数"] >= 10:
        labels.append("归集户")
    if m["取现占流出比"] > 0.5:
        labels.append("取现卡")
    corp_share = _share(out[out.cp_type == "对公"].amount.sum(), OUT)
    person_in_share = _share(inn[inn.cp_type == "自然人"].amount.sum(), IN)
    if corp_share > 0.5 and person_in_share > 0.5 and m["对手数"] >= 10:
        labels.append("对公结算型(自然人进、对公出)")
    elif m["机构对手占比(流出)"] > 0.5 and fr < 0.2:
        labels.append("消费卡")
    if np.isfinite(pr) and 0.3 <= pr <= 0.9 and m["Top1流出占比"] > 0.5 and m["对手数"] >= 10:
        labels.append("集中上交型(疑似传销中层/跑分代理)")
    m["画像标签"] = " + ".join(labels) if labels else "混合"
    m["_alloc"] = alloc
    return m


def counterparty_table(df: pd.DataFrame, m: dict) -> pd.DataFrame:
    """05-02：对手信号表。只用本账户流水。"""
    inn, out = df[df.direction == "in"], df[df.direction == "out"]
    IN, OUT = inn.amount.sum(), out.amount.sum()
    alloc = m["_alloc"]
    a = alloc[alloc.in_row.notna()]
    row_of = df.set_index("src_row")
    a = a.assign(in_cp2=row_of.loc[a.in_row, "cp_name"].values)
    g_in = inn.groupby("cp_name").agg(笔数流入=("amount", "size"), 流入=("amount", "sum"))
    g_out = out.groupby("cp_name").agg(笔数流出=("amount", "size"), 流出=("amount", "sum"))
    t = pd.concat([g_in, g_out], axis=1).fillna(0)
    t["净额(流出-流入)"] = t["流出"] - t["流入"]
    t["流入占比"] = t["流入"] / IN if IN else np.nan
    t["流出占比"] = t["流出"] / OUT if OUT else np.nan
    t["互惠"] = (t["笔数流入"] > 0) & (t["笔数流出"] > 0)
    # 通道关系：本账户的流入中，经该对手流出的比例；以及贡献这些流入的对手数
    pass_out = a.groupby("out_cp").amount.sum() / IN if IN else pd.Series(dtype=float)
    n_src = a.groupby("out_cp").in_cp2.nunique()
    t["经其流出占流入比"] = pass_out
    t["贡献流入的对手数"] = n_src
    # 重复金额（对手转入）
    rep = inn.groupby(["cp_name", "amount"]).size()
    rep = rep[rep >= 3].groupby("cp_name").size().rename("重复金额种数(流入)")
    t = t.join(rep)
    t["对手类型"] = ["本人他卡" if n == df.acct_owner.iloc[0] else tag_institution(n, "") for n in t.index]
    kw = inn.assign(k=inn.kw).groupby("cp_name").k.apply(lambda s: "|".join(sorted({x for x in s if x})))
    t["关键词"] = kw
    # 05-02 第 4 节打分（经验权重）
    up = pd.Series(0, index=t.index, dtype=float)
    down = pd.Series(0, index=t.index, dtype=float)
    mate = pd.Series(0, index=t.index, dtype=float)
    up[t["流出占比"] > 0.5] += 2
    up[(t["经其流出占流入比"] > 0.6) & (t["贡献流入的对手数"] >= 5)] += 2
    up[t["关键词"].str.contains("佣金返利").fillna(False) & (t["笔数流入"] >= 2)] += 3
    up[t["关键词"].str.contains("跑分").fillna(False) & (t["笔数流出"] > 0)] += 2
    down[t["重复金额种数(流入)"].fillna(0) >= 1] += 2
    down[(t["流入占比"] > 0) & (~t["互惠"]) & (t["笔数流入"] <= 2)] += 0  # 源头特征，不计分
    mate[t["互惠"] & (t["笔数流入"] >= 3) & (t["笔数流出"] >= 3)] += 1
    t["上级证据分"], t["下级证据分"], t["同伙证据分"] = up, down, mate
    t.loc[t["对手类型"] != "自然人", ["上级证据分", "下级证据分", "同伙证据分"]] = 0.0
    t["来源次数≤2且单向"] = (t["笔数流出"] == 0) & (t["笔数流入"] <= 2)
    return t.sort_values(["上级证据分", "净额(流出-流入)"], ascending=False)


def commission_ratio(df: pd.DataFrame, cp: str) -> pd.Series:
    """05-02 信号 4：按周比较 cp → 本账户 的流入与本账户对自然人对手的流出。"""
    out = df[(df.direction == "out") & (df.cp_type == "自然人")]
    inn = df[(df.direction == "in") & (df.cp_name == cp)]
    wk_out = out.groupby(out.tx_time.dt.to_period("W")).amount.sum()
    wk_in = inn.groupby(inn.tx_time.dt.to_period("W")).amount.sum()
    r = (wk_in / wk_out).dropna()
    keep = wk_out >= 0.5 * wk_out.median()
    return r[keep.reindex(r.index).fillna(False)]


def directed_edges(df: pd.DataFrame) -> pd.DataFrame:
    """自然人对手之间的有向边 (u 付款方, v 收款方, tx_time, amount, src_row)。
    优先用付款方的 out 行；付款方流水不在数据里时（如未调证的被害人），用收款方的 in 行补边。"""
    owners = set(df.acct_owner)
    o = df[(df.direction == "out") & (df.cp_type == "自然人")]
    o = o[o.acct_owner != o.cp_name]
    i = df[(df.direction == "in") & (df.cp_type == "自然人") & ~df.cp_name.isin(owners)]
    i = i[i.acct_owner != i.cp_name]
    return pd.concat([
        pd.DataFrame({"u": o.acct_owner, "v": o.cp_name, "tx_time": o.tx_time, "amount": o.amount, "src_row": o.src_row}),
        pd.DataFrame({"u": i.cp_name, "v": i.acct_owner, "tx_time": i.tx_time, "amount": i.amount, "src_row": i.src_row}),
    ]).reset_index(drop=True)


def build_graph(df: pd.DataFrame) -> "nx.DiGraph":
    """03-03：以流水建边，同一笔转账只在付款方记一次（见 directed_edges）。"""
    import networkx as nx
    G = nx.DiGraph()
    for r in directed_edges(df).sort_values("tx_time").itertuples():
        if G.has_edge(r.u, r.v):
            d = G[r.u][r.v]
            d["amt"] += r.amount
            d["n"] += 1
            d["first"], d["last"] = min(d["first"], r.tx_time), max(d["last"], r.tx_time)
        else:
            G.add_edge(r.u, r.v, amt=r.amount, n=1, first=r.tx_time, last=r.tx_time)
    return G


def node_table(G: "nx.DiGraph", df: pd.DataFrame) -> pd.DataFrame:
    """03-03 / 05-03：节点指标、层级（从只付不收的源头按时间最早到达）、角色。"""
    import networkx as nx
    pr = nx.pagerank(G, weight="amt") if G.number_of_nodes() else {}
    bt = nx.betweenness_centrality(G) if G.number_of_nodes() else {}
    comms = nx.community.greedy_modularity_communities(G) if G.number_of_nodes() > 2 else []
    comm_of = {n: i for i, c in enumerate(comms) for n in c}
    # 最早到达层级
    level, arrival = {}, {}
    for n in G.nodes:
        preds, succs = set(G.predecessors(n)), set(G.successors(n))
        amt_in_n = sum(d["amt"] for _, _, d in G.in_edges(n, data=True))
        amt_out_n = sum(d["amt"] for _, _, d in G.out_edges(n, data=True))
        # 只付不收，或收到的都来自自己付出去的对象且回流量很小（<20%），视为源头
        if succs and (not preds or (preds <= succs and amt_in_n < 0.2 * amt_out_n)):
            level[n], arrival[n] = 0, pd.Timestamp.min
    edges = directed_edges(df).sort_values(["tx_time", "src_row"])
    inflow = edges.groupby("v").amount.sum()
    for r in edges.itertuples():
        u, v = r.u, r.v
        if u == v or u not in level or r.tx_time < arrival[u]:
            continue
        if G.has_edge(u, v) and G[u][v]["amt"] < 0.05 * inflow.get(v, 0):
            continue  # 两个节点之间的往来合计仍很小（如生活费），不决定层级
        if G.has_edge(v, u) and G[v][u]["amt"] > 0.2 * G[u][v]["amt"]:
            continue  # 回流边（如返利、佣金）不参与层级传播
        if v not in level:
            level[v], arrival[v] = level[u] + 1, r.tx_time
    rows = []
    for n in G.nodes:
        ind, outd = G.in_degree(n), G.out_degree(n)
        amt_in = sum(d["amt"] for _, _, d in G.in_edges(n, data=True))
        amt_out = sum(d["amt"] for _, _, d in G.out_edges(n, data=True))
        ratio = amt_out / amt_in if amt_in else (np.inf if amt_out else np.nan)
        own = df[df.acct_owner == n]
        cash = own[(own.direction == "out") & (own.cp_type == "取现")].amount.sum()
        crypto = own[(own.direction == "out") & (own.cp_type == "虚拟币")].amount.sum()
        out_all = own[own.direction == "out"].amount.sum()
        exit_share = (cash + crypto) / out_all if out_all > 0 else 0.0
        # 有效出度：只看拿到 ≥5% 流出的下游（房租、话费等小额生活支出不算）
        eff_outd = sum(1 for _, _, d in G.out_edges(n, data=True) if amt_out and d["amt"] >= 0.05 * amt_out)
        # 流入中来自源头节点的占比（一级卡的特征：钱直接来自大量付款方）
        from_src = sum(d["amt"] for p, _, d in G.in_edges(n, data=True) if level.get(p) == 0) / amt_in if amt_in else 0.0
        if n in level and level[n] == 0:
            role = "源头/付款方"
        elif exit_share > 0.5:
            role = "出口(取现/虚拟币)"
        elif ind >= 2 and ratio < 0.5:
            role = "归集户"
        elif 0.8 <= ratio <= 1.2 and eff_outd <= 3 and from_src < 0.5:
            role = "过账层"
        elif ind >= 5 and eff_outd <= 3 and from_src >= 0.5:
            # 钱直接来自大量付款方：一级卡/收集端；若还向其中多人反向付款，则是传销式的中层
            role = "中层/代理(向下返利)" if sum(1 for p in G.predecessors(n) if G.has_edge(n, p)) >= 5 else "收集端"
        elif ind >= 5 and outd >= 5:
            role = "中层/代理(多进多出)"
        else:
            role = "混合/待定"
        rows.append({
            "节点": n, "角色": role, "层级": level.get(n, np.nan), "入度": ind, "出度": outd,
            "流入": amt_in, "流出": amt_out, "收支比": ratio, "取现/虚拟币占流出比": exit_share,
            "PageRank": pr.get(n, np.nan), "介数": bt.get(n, np.nan), "社区": comm_of.get(n, -1),
        })
    return pd.DataFrame(rows).sort_values(["层级", "流入"], ascending=[True, False]).reset_index(drop=True)
