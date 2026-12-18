"""
make_demo_data.py —— 生成合成流水（全部为虚构人物与金额），用于在没有真实数据时练习。

两个场景：
  fraud   电诈资金链：被害人 → 一级卡(嫌疑人陈某) → 二级卡/归集(刘某) → 取现/买U(孙某)
  pyramid 传销资金链：下线 → 中层(嫌疑人钱某) → 老总(吴某)，另有按月返利向下

用法：python make_demo_data.py --out data
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

BANKS = ["工商银行", "建设银行", "农业银行", "中国银行", "邮储银行", "招商银行"]


class World:
    def __init__(self, seed: int):
        self.rng = np.random.default_rng(seed)
        self.events: list[tuple] = []
        self.acct: dict[str, str] = {}
        self.bank: dict[str, str] = {}

    def account(self, owner: str) -> str:
        if owner not in self.acct:
            self.acct[owner] = f"62{self.rng.integers(10 ** 16, 10 ** 17)}"
            self.bank[owner] = self.rng.choice(BANKS)
        return self.acct[owner]

    def pay(self, t: datetime, payer: str, payee: str, amount: float, summary: str, channel: str = "手机银行"):
        self.events.append((t, payer, payee, float(round(amount, 2)), summary, channel))

    def export(self, path: Path) -> pd.DataFrame:
        rows = []
        for i, (t, p, q, amt, sm, ch) in enumerate(sorted(self.events, key=lambda e: e[0])):
            self.account(p), self.account(q)
            rows.append((p, t, "out", amt, q, sm, ch, f"E{i:06d}"))
            rows.append((q, t, "in", amt, p, sm, ch, f"E{i:06d}"))
        df = pd.DataFrame(rows, columns=["owner", "t", "dir", "amt", "cp", "summary", "channel", "eid"])
        out = []
        for owner, g in df.groupby("owner", sort=False):
            bal = float(self.rng.integers(0, 5000))
            seq = 0
            for r in g.sort_values(["t", "dir"]).itertuples():
                seq += 1
                bal += r.amt if r.dir == "in" else -r.amt
                out.append({
                    "acct_owner": owner, "acct_no": self.account(owner), "tx_time": r.t,
                    "direction": r.dir, "amount": r.amt, "balance": round(bal, 2),
                    "cp_name": r.cp, "cp_acct": self.account(r.cp) if r.cp in self.acct else "",
                    "cp_bank": self.bank.get(r.cp, ""), "channel": r.channel,
                    "tx_type": "转账" if r.channel != "ATM" else "取现", "summary": r.summary,
                    "tx_id": f"{self.account(owner)[-6:]}-{seq:05d}",
                })
        res = pd.DataFrame(out).sort_values(["acct_no", "tx_time"]).reset_index(drop=True)
        res["tx_time"] = res.tx_time.dt.strftime("%Y-%m-%d %H:%M:%S")
        res["amount"] = res.amount.map(lambda x: f"{x:.2f}")
        res["balance"] = res.balance.map(lambda x: f"{x:.2f}")
        path.parent.mkdir(parents=True, exist_ok=True)
        res.to_csv(path, index=False, encoding="utf-8-sig")
        return res


def _victim_times(rng, n, start, days):
    dates = pd.to_datetime((start + pd.to_timedelta(rng.integers(0, days, n), unit="D")).date)
    hour = np.clip(rng.normal(14, 4, n), 8, 23).astype(int)
    return dates + pd.to_timedelta(hour, unit="h") + pd.to_timedelta(rng.integers(0, 3600, n), unit="s")


def gen_fraud(seed=42):
    w = World(seed)
    rng = w.rng
    start = datetime(2026, 3, 1, 8)
    day0 = start.replace(hour=0, minute=0)
    S, C, D = "嫌疑人陈某", "刘某", "孙某"
    others = {"王某": 30, "赵某": 25}
    # 被害人 → 一级卡
    for name, nv in [(S, 60), *others.items()]:
        victims = [f"被害人{i:03d}" for i in range(nv)]
        times = _victim_times(rng, nv, start, 20)
        for v, t in zip(victims, times):
            amt = float(rng.choice([rng.integers(20, 400) * 100, rng.integers(3000, 80000)]))
            w.pay(t, v, name, amt, "转账")
            # 一级卡 → C：1~30 分钟内转出，>49500 拆成两笔
            delay = timedelta(minutes=int(rng.integers(1, 30)))
            if amt > 49500:
                w.pay(t + delay, name, C, 49500, "转账")
                w.pay(t + delay + timedelta(seconds=20), name, C, amt - 49500, "转账")
            else:
                w.pay(t + delay, name, C, amt, "转账")
    # 保证金 + 佣金回流
    for name, rate in [(S, 0.015), ("王某", 0.015), ("赵某", 0.02)]:
        w.pay(start, C, name, 5000, "保证金")
        for d in range(7, 21, 7):
            lo = start + timedelta(days=d - 7)
            out = sum(e[3] for e in w.events if e[1] == name and e[2] == C and lo <= e[0] < start + timedelta(days=d))
            w.pay(start + timedelta(days=d, hours=2), C, name, round(out * rate, 2), "工资")
    # C → D，快进快出
    for t, p, q, amt, sm, ch in [e for e in w.events if e[2] == C]:
        w.pay(t + timedelta(minutes=int(rng.integers(5, 40))), C, D, amt, "转账")
    # D 出口：取现 + 买U + 黄金
    for t, p, q, amt, sm, ch in [e for e in w.events if e[2] == D]:
        for k in range(int(amt // 20000)):
            w.pay(t + timedelta(minutes=10 + k), D, "ATM取现", 20000, "ATM取现", channel="ATM")
        rest = amt - int(amt // 20000) * 20000
        if rest > 0:
            w.pay(t + timedelta(minutes=30), D, "U商周某", rest, "买U")
    w.pay(datetime(2026, 3, 18, 15), D, "某某黄金珠宝有限公司", 300000, "货款")
    # 嫌疑人的生活往来（干扰项）
    w.pay(datetime(2026, 3, 1, 10), S, "房东郑某", 1800, "房租")
    w.pay(datetime(2026, 3, 5, 9), "陈母", S, 3000, "生活费")
    w.pay(datetime(2026, 3, 15, 20), S, "陈母", 2000, "转账")
    for d in range(1, 20, 2):
        w.pay(day0 + timedelta(days=d, hours=12, minutes=int(rng.integers(0, 50))), S, "美团", float(rng.integers(15, 60)), "消费", channel="快捷支付")
    w.pay(datetime(2026, 3, 10, 21), S, "京东", 699, "消费", channel="快捷支付")
    return w


def gen_pyramid(seed=7):
    w = World(seed)
    rng = w.rng
    start = datetime(2026, 1, 5, 0)
    S, UP = "嫌疑人钱某", "吴某"
    peers = ["冯某", "褚某"]
    down = [f"参与者{i:03d}" for i in range(40)]
    for d in down:
        t = start + timedelta(days=int(rng.integers(0, 60)), hours=int(rng.integers(8, 20)))
        shares = int(rng.choice([1, 1, 2, 3, 21]))
        amt = 3800 if shares == 1 else 3300 * shares
        w.pay(t, d, S, amt, "申购")
        w.pay(t + timedelta(minutes=int(rng.integers(2, 30))), S, UP, round(amt * 0.55, 2), "上交")
        if rng.random() < 0.6:
            w.pay(t + timedelta(days=30), S, d, round(amt * 0.08, 2), "返利")
    for p in peers:
        for i in range(8):
            t = start + timedelta(days=int(rng.integers(0, 60)), hours=int(rng.integers(8, 20)))
            w.pay(t, f"{p}下线{i}", p, 3800, "申购")
            w.pay(t + timedelta(minutes=10), p, UP, 2090, "上交")
    for m in range(3):
        w.pay(datetime(2026, 2 + m, 10, 11), UP, S, float(rng.integers(3000, 6000)), "奖金")
    for d in range(2, 60, 3):
        w.pay(start + timedelta(days=d, hours=12), S, "美团", float(rng.integers(15, 60)), "消费", channel="快捷支付")
    w.pay(datetime(2026, 1, 10, 10), S, "房东郑某", 1500, "房租")
    return w


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data")
    a = ap.parse_args()
    for name, fn in [("fraud", gen_fraud), ("pyramid", gen_pyramid)]:
        df = fn()
        p = Path(a.out) / f"{name}_tx.csv"
        df = fn().export(p)
        print(f"{name}: {len(df)} 行, {df.acct_owner.nunique()} 个账户 -> {p}")
