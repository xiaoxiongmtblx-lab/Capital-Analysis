"""
make_demo_data.py —— 生成合成流水（全部为虚构人物、账号与金额），用于在没有真实数据时练习。

两个场景：
  fraud   电诈资金链：被害人 →(银行转账 / 第三方支付)→ 一级卡(嫌疑人陈某两张卡之一 + 陈母的卡) → 刘某 → 孙某(取现/买U/黄金)
  pyramid 传销资金链：下线 → 中层(嫌疑人钱某) → 老总(吴某)，另有返利向下

为贴近真实调证数据，v2 做了这些处理：
  * 一个人多张卡：同户名不同账号；也有"卡主 ≠ 使用人"的卡（陈母的卡由陈某操作）
  * 多种交易方式：转账、代发、代扣、快捷支付、取现、退款、理财；第三方支付的对手只显示"备付金"
  * 犯罪资金与正常往来混在同一张卡里；犯罪转账的摘要多为"转账"等中性词
  * 付款方与收款方的入账时间不一致（跨行清算延迟）；每笔只落在被调证账户的流水里
  * 被害人的流水不在调证范围内，另给一份不完整的报案记录

用法：python make_demo_data.py --out data            # 生成 <out>/fraud_tx.csv 等合并文件
     python make_demo_data.py --out data --split    # 另按账户拆成 <out>/raw/<账号>.csv（模拟逐户调证）
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

BANKS = ["工商银行", "建设银行", "农业银行", "中国银行", "邮储银行", "招商银行"]
TEL = "中国移动通信集团"


class World:
    """账户 = key；holder 为户名（默认等于 key）。未注册的 key 视为机构对手，不生成流水。"""

    def __init__(self, seed: int):
        self.rng = np.random.default_rng(seed)
        self.events: list[dict] = []
        self.acct: dict[str, str] = {}
        self.bank: dict[str, str] = {}
        self.holder: dict[str, str] = {}
        self.opening: dict[str, float] = {}
        self.cp_ref: dict[tuple[str, str], str] = {}

    def account(self, key: str, bank: str | None = None, opening: float | None = None, holder: str | None = None) -> str:
        if key not in self.acct:
            self.acct[key] = f"62{self.rng.integers(10 ** 16, 10 ** 17)}"
            self.bank[key] = bank or str(self.rng.choice(BANKS))
            self.holder[key] = holder or key
            self.opening[key] = float(opening if opening is not None else self.rng.integers(0, 5000))
        return self.acct[key]

    def pay(self, t: datetime, payer: str, payee: str, amount: float, summary: str, channel: str = "手机银行",
            tx_type: str = "转账", t_recv: datetime | None = None):
        self.events.append({"t": t, "t_recv": t_recv or t, "p": payer, "q": payee,
                            "amt": float(round(amount, 2)), "sm": summary, "ch": channel, "tt": tx_type})

    def name(self, key: str) -> str:
        return self.holder.get(key, key)

    def export(self, path: Path, only: set[str] | None = None, split_dir: Path | None = None) -> pd.DataFrame:
        out = []
        for e in sorted(self.events, key=lambda e: (e["t"], e["p"], e["q"])):
            if e["p"] in self.acct and (only is None or e["p"] in only):
                out.append(self._row(e["p"], e["t"], "out", e["amt"], e["q"], e, self.cp_ref.get((e["p"], e["q"]), "")))
            if e["q"] in self.acct and (only is None or e["q"] in only):
                out.append(self._row(e["q"], e["t_recv"], "in", e["amt"], e["p"], e, ""))
        df = pd.DataFrame(out, columns=["acct_owner", "acct_no", "tx_time", "direction", "amount", "balance",
                                        "cp_name", "cp_acct", "cp_bank", "channel", "tx_type", "summary", "tx_id"])
        res = []
        no2key = {no: k for k, no in self.acct.items()}
        for key, g in df.assign(_k=df.acct_no.map(no2key)).groupby("_k", sort=False):
            g = g.sort_values(["tx_time", "direction"], kind="stable")
            bal, seq = self.opening[key], 0
            for r in g.itertuples():
                seq += 1
                bal += r.amount if r.direction == "in" else -r.amount
                res.append({**r._asdict(), "acct_owner": self.holder[key], "balance": round(bal, 2),
                            "tx_id": f"{key[-6:]}-{seq:05d}"})
            if bal < -0.01:
                raise RuntimeError(f"账户 {self.holder[key]}({key}) 余额为负，生成逻辑有误")
        res = pd.DataFrame(res).drop("Index", axis=1, errors="ignore")
        res = res[res.columns.dropna()]
        res = res.sort_values(["acct_no", "tx_time"]).reset_index(drop=True)
        res["tx_time"] = res.tx_time.dt.strftime("%Y-%m-%d %H:%M:%S")
        res["amount"] = res.amount.map(lambda x: f"{x:.2f}")
        res["balance"] = res.balance.map(lambda x: f"{x:.2f}")
        path.parent.mkdir(parents=True, exist_ok=True)
        res.to_csv(path, index=False, encoding="utf-8-sig")
        if split_dir is not None:
            split_dir.mkdir(parents=True, exist_ok=True)
            for no, g in res.groupby("acct_no"):
                g.to_csv(split_dir / f"{no}.csv", index=False, encoding="utf-8-sig")
        return res

    def _row(self, key, t, d, amt, cp, e, cp_acct):
        return {"acct_owner": self.holder[key], "acct_no": self.acct[key], "tx_time": t, "direction": d,
                "amount": amt, "balance": np.nan, "cp_name": self.name(cp),
                "cp_acct": cp_acct or self.acct.get(cp, ""), "cp_bank": self.bank.get(cp, ""),
                "channel": e["ch"], "tx_type": e["tt"], "summary": e["sm"]}


def _victim_times(rng, n, start, days):
    dates = pd.to_datetime((start + pd.to_timedelta(rng.integers(0, days, n), unit="D")).date)
    hour = np.clip(rng.normal(14, 4, n), 8, 23).astype(int)
    return dates + pd.to_timedelta(hour, unit="h") + pd.to_timedelta(rng.integers(0, 3600, n), unit="s")


def _delay(rng, lo_sec: int, hi_sec: int) -> timedelta:
    return timedelta(seconds=int(rng.integers(lo_sec, hi_sec)))


def _lumps(rng, total: float, cap: float = 49500) -> list[float]:
    """超过大额报告线的金额拆成多笔（单笔 < 5 万）。"""
    parts = []
    while total > cap:
        x = float(rng.integers(20000, cap))
        parts.append(x)
        total = round(total - x, 2)
    if total > 0:
        parts.append(round(total, 2))
    return parts


class _Collector:
    """一级卡：被害人入账后转给刘某。三种节奏：即时单笔、凑单合并、日终合并。"""

    def __init__(self, w: World, key: str, dest: str, mode_p=(0.5, 0.3, 0.2)):
        self.w, self.key, self.dest, self.mode_p = w, key, dest, mode_p
        self.buf: list[tuple[datetime, float]] = []
        self.eod: dict[str, list[float]] = {}

    def feed(self, t: datetime, amt: float):
        rng = self.w.rng
        mode = rng.choice(["即时", "凑单", "日终"], p=self.mode_p)
        if mode == "即时":
            self._send(t + _delay(rng, 60, 1800), np.floor(amt))  # 只转整数，截留角分
        elif mode == "凑单":
            self.buf.append((t, amt))
            if len(self.buf) >= 3 or sum(a for _, a in self.buf) >= 100000:
                self._send(self.buf[-1][0] + _delay(rng, 120, 900), sum(a for _, a in self.buf))
                self.buf = []
        else:
            self.eod.setdefault(t.strftime("%Y-%m-%d"), []).append(amt)

    def _send(self, t: datetime, total: float):
        for k, x in enumerate(_lumps(self.w.rng, total)):
            ch = self.w.rng.choice(["手机银行", "网银", "手机银行"], p=[0.6, 0.2, 0.2])
            self.w.pay(t + timedelta(seconds=20 * k), self.key, self.dest, x,
                       str(self.w.rng.choice(["转账", "跨行转账", "转账", "网银互联", "货款"], p=[0.4, 0.2, 0.2, 0.1, 0.1])),
                       channel=ch, t_recv=t + timedelta(seconds=20 * k) + _delay(self.w.rng, 3, 90))

    def close(self):
        for day, amts in self.eod.items():
            self._send(datetime.strptime(day, "%Y-%m-%d") + timedelta(minutes=int(self.w.rng.integers(23 * 60, 23 * 60 + 40))), sum(amts))
        if self.buf:
            self._send(self.buf[-1][0] + timedelta(hours=2), sum(a for _, a in self.buf))


def add_life(w: World, key: str, start: datetime, days: int, salary: float | None, mortgage: float | None,
             cc: float | None, phone_ref: str | None = None, intensity: float = 1.0):
    """正常生活往来：工资、房贷、信用卡、消费、话费、水电、退款、理财、朋友互转。"""
    rng, tel = w.rng, "财付通备付金"
    for d in range(9, days, 30):
        if salary:
            w.pay(start + timedelta(days=d, hours=9, minutes=int(rng.integers(0, 30))), "某某科技有限公司", key, salary,
                  "代发工资", channel="代发", tx_type="代发")
        if mortgage:
            w.pay(start + timedelta(days=d + 5, hours=6), key, "某某银行股份有限公司", mortgage, "个人贷款还款",
                  channel="代扣", tx_type="代扣")
        if cc:
            w.pay(start + timedelta(days=d + 12, hours=10), key, "某某银行信用卡中心", cc, "信用卡还款", channel="手机银行", tx_type="转账")
    for d in range(1, days):
        if rng.random() < 0.5 * intensity:
            w.pay(start + timedelta(days=d, hours=int(rng.integers(11, 21)), minutes=int(rng.integers(0, 60))), key, tel,
                  float(rng.integers(12, 80)), f"消费-{rng.choice(['美团外卖', '美团买菜', '滴滴出行'])}", channel="快捷支付", tx_type="消费")
        if rng.random() < 0.08 * intensity:
            amt = float(rng.integers(100, 3000))
            t = start + timedelta(days=d, hours=20, minutes=int(rng.integers(0, 60)))
            w.pay(t, key, "支付宝备付金", amt, f"消费-{rng.choice(['京东', '淘宝', '拼多多'])}", channel="快捷支付", tx_type="消费")
            if rng.random() < 0.3:
                tr = t + timedelta(days=int(rng.integers(2, 6)))
                w.pay(tr, "支付宝备付金", key, amt, "退款", channel="快捷支付", tx_type="退款")
    for d in range(5, days, 30):
        w.pay(start + timedelta(days=d, hours=7), key, TEL, float(rng.integers(30, 120)), "话费代扣", channel="代扣", tx_type="代扣")
        w.pay(start + timedelta(days=d + 2, hours=7), key, "国家电网", float(rng.integers(80, 400)), "电费代扣", channel="代扣", tx_type="代扣")
    if phone_ref:
        w.cp_ref[(key, TEL)] = phone_ref
    if salary and intensity >= 1:
        t0 = start + timedelta(days=6, hours=14)
        buy = float(rng.integers(3, 9) * 10000)
        w.pay(t0, key, "某某基金管理有限公司", buy, "基金申购", channel="手机银行", tx_type="理财")
        w.pay(t0 + timedelta(days=12), "某某基金管理有限公司", key, buy + float(rng.integers(50, 400)), "基金赎回",
              channel="手机银行", tx_type="理财", t_recv=t0 + timedelta(days=12, minutes=1))
        t1 = start + timedelta(days=11, hours=21)
        w.pay(t1, key, "同事李某", 2000, "转账")
        w.pay(t1 + timedelta(days=4, hours=13), "同事李某", key, 1500, "转账")


def gen_fraud(seed=42) -> tuple[World, set[str]]:
    """返回 World 与"调证范围"内的账户 key 集合。"""
    w = World(seed)
    rng = w.rng
    start = datetime(2026, 3, 1, 0)
    days = 20
    SA, SB = "SA", "SB"          # 陈某：犯罪用卡、工资卡
    MOM, C, CB, D, U = "MOM", "C", "CB", "D", "U"
    WA, ZA = "WA", "ZA"
    w.account(SA, "工商银行", 1500, "嫌疑人陈某")
    w.account(SB, "招商银行", 120000, "嫌疑人陈某")
    w.account(MOM, "邮储银行", 8000, "陈母")
    w.account(C, "建设银行", 80000, "刘某")
    w.account(CB, "中国银行", 20000, "刘某")
    w.account(D, "工商银行", 20000, "孙某")
    w.account(U, "农业银行", 5000, "周某")
    w.account(WA, "建设银行", 3000, "王某")
    w.account(ZA, "农业银行", 2000, "赵某")
    scope = {SA, SB, MOM, C, CB, D, U, WA, ZA}

    # 1) 被害人 → 一级卡：70% 银行转账（可见户名），30% 走第三方支付（一级卡流水里只见备付金）
    # 不同卡手的节奏不同：王某即时单笔（典型过账卡），赵某日终合并，陈母凑单
    cols = {k: _Collector(w, k, C, p) for k, p in [(SA, (0.6, 0.2, 0.2)), (MOM, (0.2, 0.6, 0.2)), (WA, (0.9, 0.1, 0.0)), (ZA, (0.2, 0.1, 0.7))]}   # noqa: C400
    reports = []
    n = 0
    for key, nv in [(SA, 60), (MOM, 20), (WA, 30), (ZA, 25)]:
        for t in _victim_times(rng, nv, start + timedelta(hours=8), days):
            n += 1
            v = f"被害人{n:03d}"
            amt = float(np.round(rng.choice([rng.uniform(800, 20000), rng.uniform(2000, 90000), rng.integers(1, 40) * 1000]), 2))
            if rng.random() < 0.7:
                tr = t + _delay(rng, 1, 40)
                w.pay(t, v, key, amt, str(rng.choice(["转账", "跨行转账", "手机银行转账"])), channel="手机银行", t_recv=tr)
                route = "银行转账"
            else:
                cp = str(rng.choice(["财付通备付金", "支付宝备付金"]))
                tr = t + _delay(rng, 60, 900)
                w.pay(t, cp, key, amt, str(rng.choice(["快捷支付", "网联转账", "第三方支付入账"])), channel="快捷支付",
                      tx_type="快捷支付", t_recv=tr)
                route = "第三方支付"
            cols[key].feed(tr, amt)
            reports.append((v, t, amt, w.name(key), w.acct[key], route))
    for c in cols.values():
        c.close()

    # 2) 刘某：保证金 + 每周佣金（佣金打到陈某的工资卡，而不是犯罪用卡）；另有 5 张小卡手
    for key in (SA, MOM, WA, ZA):
        w.pay(start + timedelta(hours=10), C, key, 5000, "转账", t_recv=start + timedelta(hours=10, minutes=1))
    w.pay(start + timedelta(hours=10, minutes=2), C, SB, 5000, "转账")
    for d in range(7, 21, 7):
        lo, hi = start + timedelta(days=d - 7), start + timedelta(days=d)
        for src, dst, rate in [(SA, SB, 0.015), (MOM, SB, 0.015), (WA, WA, 0.015), (ZA, ZA, 0.02)]:
            out = sum(e["amt"] for e in w.events if e["p"] == src and e["q"] == C and lo <= e["t"] < hi)
            w.pay(start + timedelta(days=d, hours=int(rng.integers(10, 16)), minutes=int(rng.integers(0, 60))), C, dst,
                  round(out * rate, 2), str(rng.choice(["劳务费", "代发", "工资"])), channel="网银", tx_type="代发")
    for i, nm in enumerate("甲乙丙丁戊"):
        k = f"K{i}"
        w.account(k, None, 1000, f"卡手{nm}")
        col = _Collector(w, k, C)
        for t in _victim_times(rng, 8, start + timedelta(days=3), days - 3):
            n += 1
            amt = float(np.round(rng.uniform(1000, 40000), 2))
            tr = t + _delay(rng, 1, 40)
            w.pay(t, f"被害人{n:03d}", k, amt, "转账", channel="手机银行", t_recv=tr)
            col.feed(tr, amt)
            reports.append((f"被害人{n:03d}", t, 0.0, f"卡手{nm}", w.acct[k], "银行转账"))  # 金额见卡手流水（未调证）
        col.close()

    # 3) 刘某 → 出口：97% 转给孙某，其余走"贸易公司"（地下钱庄）
    for e in [e for e in w.events if e["q"] == C]:
        t = e["t_recv"] + _delay(rng, 300, 2400)
        keep = round(e["amt"] * rng.uniform(0.02, 0.05), 2)
        if rng.random() < 0.85:
            for x in _lumps(rng, e["amt"] - keep):
                w.pay(t, C, D, x, "转账", channel="手机银行", t_recv=t + _delay(rng, 5, 60))
        else:
            w.pay(t, C, "某某贸易有限公司", e["amt"] - keep, "货款", channel="网银")
    w.pay(datetime(2026, 3, 4, 11), C, CB, 8000, "转账")
    w.pay(datetime(2026, 3, 16, 15), C, CB, 8000, "转账")

    # 4) 孙某：ATM 取现（2 万一笔）/ 转给周某（买 USDT，摘要中性）/ 黄金
    for e in [e for e in w.events if e["q"] == D]:
        amt = e["amt"]
        t = e["t_recv"] + _delay(rng, 300, 2400)
        r = rng.random()
        if r < 0.6:
            cash_amt = round(amt * 0.85, 2)
            pieces = [20000.0] * int(cash_amt // 20000) + ([cash_amt - int(cash_amt // 20000) * 20000] if cash_amt % 20000 else [])
            for k, x in enumerate(pieces):
                w.pay(t + timedelta(minutes=k + 1), D, "ATM取现", x, "ATM取现", channel="ATM", tx_type="取现")
        elif r < 0.95:
            w.pay(t, D, U, float(int(amt // 1000) * 1000), "转账", channel="手机银行", tx_type="转账", t_recv=t + _delay(rng, 5, 60))
    w.pay(datetime(2026, 3, 18, 15), D, "某某黄金珠宝有限公司", 200000, "货款", channel="柜面")

    # 5) 周某（U 商）：多进多出，整数金额，快进快出
    for i in range(40):
        t = start + timedelta(days=int(rng.integers(0, days)), hours=int(rng.integers(8, 23)), minutes=int(rng.integers(0, 60)))
        buyer = f"客户{i:02d}"
        amt = float(rng.integers(1, 30) * 1000)
        w.pay(t, buyer, U, amt, "转账", channel="手机银行")
        w.pay(t + _delay(rng, 120, 1800), U, "某某信息科技有限公司", amt * 0.98, "往来款", channel="网银")

    # 6) 正常往来
    add_life(w, SB, start, days, salary=12800, mortgage=4520, cc=3200, phone_ref="13800138000")
    add_life(w, MOM, start, days, salary=None, mortgage=None, cc=None, phone_ref="13800138000", intensity=0.4)
    add_life(w, WA, start, days, salary=9000, mortgage=None, cc=None, intensity=0.5)
    add_life(w, ZA, start, days, salary=None, mortgage=None, cc=None, intensity=0.5)
    add_life(w, CB, start, days, salary=None, mortgage=3800, cc=1500, intensity=0.6)
    add_life(w, U, start, days, salary=6000, mortgage=None, cc=None, intensity=0.4)
    for d in (1, 31):
        w.pay(start + timedelta(days=d, hours=10), SB, MOM, 3000, "转账")
        w.pay(start + timedelta(days=d, hours=11), SB, SA, 5000, "转账")
    w.pay(datetime(2026, 3, 1, 10), SB, "房东郑某", 1800, "房租")
    w.account(D, "工商银行", 20000, "孙某")
    add_life(w, D, start, days, salary=None, mortgage=None, cc=None, intensity=0.3)

    w.reports = pd.DataFrame(reports, columns=["报案人", "转账时间", "金额", "收款户名", "收款账号", "支付方式"])
    w.reports = w.reports[w.reports["金额"] > 0].sample(frac=0.6, random_state=seed)  # 并非所有被害人都报案
    w.reports.insert(0, "报案编号", [f"A2026-{i:04d}" for i in range(1, len(w.reports) + 1)])
    w.truth = pd.DataFrame([
        (w.acct[SA], "嫌疑人陈某", "嫌疑人陈某", "一级卡（犯罪用）", "接收被害人资金后转给刘某"),
        (w.acct[SB], "嫌疑人陈某", "嫌疑人陈某", "工资卡（正常为主）", "工资、房贷、消费；接收刘某的保证金与佣金"),
        (w.acct[MOM], "陈母", "嫌疑人陈某", "一级卡（卡主≠使用人）", "与陈某犯罪卡同一天话费账号、同一上级刘某"),
        (w.acct[C], "刘某", "刘某", "归集（二级）", "向各一级卡发保证金与佣金"),
        (w.acct[CB], "刘某", "刘某", "生活卡", "房贷、信用卡"),
        (w.acct[D], "孙某", "孙某", "出口", "ATM 取现、向周某买 USDT、购黄金"),
        (w.acct[U], "周某", "周某", "U 商", "低买高卖 USDT，摘要中性"),
        (w.acct[WA], "王某", "王某", "一级卡", ""),
        (w.acct[ZA], "赵某", "赵某", "一级卡", ""),
    ], columns=["acct_no", "户名", "实际使用人", "角色", "说明"])
    return w, scope


def gen_pyramid(seed=7) -> tuple[World, set[str]]:
    w = World(seed)
    rng = w.rng
    start = datetime(2026, 1, 5, 0)
    S, SB, UP = "S", "SB", "UP"
    w.account(S, "建设银行", 3000, "嫌疑人钱某")
    w.account(SB, "招商银行", 40000, "嫌疑人钱某")
    w.account(UP, "工商银行", 50000, "吴某")
    peers = ["冯某", "褚某"]
    w.account("冯某", None, 1000, "冯某")
    w.account("褚某", None, 1000, "褚某")
    scope = {S, SB, UP, "冯某", "褚某"}
    down = [f"参与者{i:03d}" for i in range(40)]
    for d in down:
        t = start + timedelta(days=int(rng.integers(0, 60)), hours=int(rng.integers(8, 20)), minutes=int(rng.integers(0, 60)))
        shares = int(rng.choice([1, 1, 2, 3, 21]))
        amt = 3800 if shares == 1 else 3300 * shares
        w.pay(t, d, S, amt, str(rng.choice(["申购", "申购", "转账"])), t_recv=t + _delay(rng, 1, 30))
        w.pay(t + _delay(rng, 120, 1800), S, UP, round(amt * 0.55, 2), str(rng.choice(["上交", "转账", "转账"])),
              t_recv=t + _delay(rng, 120, 1830))
        if rng.random() < 0.6:
            w.pay(t + timedelta(days=30, hours=int(rng.integers(9, 18))), S, d, round(amt * 0.08, 2), "返利")
    for p in peers:
        for i in range(8):
            t = start + timedelta(days=int(rng.integers(0, 60)), hours=int(rng.integers(8, 20)))
            w.pay(t, f"{p}下线{i}", p, 3800, "申购", t_recv=t + _delay(rng, 1, 30))
            w.pay(t + timedelta(minutes=10), p, UP, 2090, "上交")
    for m in range(3):
        w.pay(datetime(2026, 2 + m, 10, 11), UP, SB, float(rng.integers(3000, 6000)), "奖金", tx_type="代发")
    add_life(w, S, start, 65, salary=None, mortgage=None, cc=None, intensity=0.5)
    add_life(w, SB, start, 65, salary=11000, mortgage=4100, cc=2000)
    add_life(w, UP, start, 65, salary=18000, mortgage=6000, cc=5000, intensity=0.8)
    w.pay(datetime(2026, 1, 10, 10), SB, "房东郑某", 1500, "房租")
    return w, scope


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data")
    ap.add_argument("--split", action="store_true", help="另按账户拆成 raw/<账号>.csv")
    a = ap.parse_args()
    for name, fn in [("fraud", gen_fraud), ("pyramid", gen_pyramid)]:
        w, scope = fn()
        p = Path(a.out) / f"{name}_tx.csv"
        df = w.export(p, scope, Path(a.out) / "raw" if a.split else None)
        print(f"{name}: {len(df)} 行, {df.acct_no.nunique()} 个账户（{df.acct_owner.nunique()} 个户名） -> {p}")
        if hasattr(w, "truth"):
            w.truth.to_csv(Path(a.out) / "fraud_truth.csv", index=False, encoding="utf-8-sig")
            w.reports.to_csv(Path(a.out) / "fraud_reports.csv", index=False, encoding="utf-8-sig")
            print(f"  另写出 fraud_truth.csv（{len(w.truth)} 行，答案）与 fraud_reports.csv（{len(w.reports)} 行，报案记录）")
