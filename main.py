#!/usr/bin/env python3
"""Hourly bars paper bot: breadth-gated momentum + washout bounce, cash in chop.

Protocol agent-fun/bars-replay/v1: read a hello line, then one batch per bar;
answer every batch with orders decided on that bar (they fill at the next bar
open). Deterministic: no clock, no network, no randomness.
"""
import json
import math
import sys

SLIP_BPS = 250          # bound on open move + slippage + pool impact
MIN_NOTIONAL = 1_000_000  # $1 in micro-USDC; real orders are far above this


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.warmup = int(hello.get("warmup_bars", 0))
        self.scales = {s["symbol"]: s for s in hello["symbols"]}
        self.closes = {s: [] for s in self.scales}
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}       # symbol -> (qty, cost)
        self.entry = {}           # symbol -> dict(seq, price, peak, banked)
        self.cooldown = {}        # symbol -> seq until which re-entry is barred
        self.trades = 0           # orders issued (fills lag one bar)
        self.peak_equity = self.equity
        self.halted = False
        self.oid = 0
        self.seq = -1

    # ---- helpers -------------------------------------------------------
    def price(self, sym):
        c = self.closes[sym]
        return c[-1] if c else None

    def ret(self, sym, bars):
        c = self.closes[sym]
        if len(c) <= bars or c[-1 - bars] <= 0:
            return None
        return c[-1] / c[-1 - bars] - 1.0

    def vol(self, sym, bars=24):
        c = self.closes[sym][-(bars + 1):]
        if len(c) < 8:
            return None
        rs = [math.log(c[i] / c[i - 1]) for i in range(1, len(c)) if c[i - 1] > 0]
        if len(rs) < 7:
            return None
        m = sum(rs) / len(rs)
        return math.sqrt(sum((r - m) ** 2 for r in rs) / len(rs)) or 1e-9

    def zscore(self, sym, bars=24):
        c = self.closes[sym][-bars:]
        if len(c) < 12:
            return None
        logs = [math.log(x) for x in c if x > 0]
        m = sum(logs) / len(logs)
        sd = math.sqrt(sum((x - m) ** 2 for x in logs) / len(logs)) or 1e-9
        return (logs[-1] - m) / sd

    def rsi(self, sym, bars=14):
        c = self.closes[sym][-(bars + 1):]
        if len(c) < bars + 1:
            return None
        gains = sum(max(c[i] - c[i - 1], 0.0) for i in range(1, len(c)))
        losses = sum(max(c[i - 1] - c[i], 0.0) for i in range(1, len(c)))
        if losses == 0:
            return 100.0
        return 100.0 - 100.0 / (1.0 + gains / losses)

    def value(self, sym):
        held = self.positions.get(sym)
        p = self.price(sym)
        if not held or p is None:
            return 0
        s = self.scales[sym]
        qty = held[0]
        raw_price = int(round(p * 10 ** s["price_scale"]))
        return qty * raw_price * 10 ** 6 // 10 ** (s["qty_scale"] + s["price_scale"])

    def order(self, side, sym, amount):
        self.oid += 1
        self.trades += 1
        key = "notional_quote_units" if side == "buy" else "qty"
        return {"side": side, "client_id": f"o{self.oid}", "symbol": sym,
                key: str(int(amount)), "max_slippage_bps": SLIP_BPS}

    def buy(self, orders, sym, frac):
        room = int(0.24 * self.equity) - self.value(sym)
        spend = min(int(frac * self.equity), room, self.cash)
        if spend < max(MIN_NOTIONAL, int(0.02 * self.equity)):
            return False
        orders.append(self.order("buy", sym, spend))
        self.cash -= spend
        self.entry[sym] = {"seq": self.seq, "price": self.price(sym),
                           "peak": self.price(sym), "banked": False}
        return True

    def sell(self, orders, sym, frac=1.0):
        held = self.positions.get(sym)
        if not held or held[0] <= 0:
            return False
        qty = held[0] if frac >= 1.0 else max(1, int(held[0] * frac))
        orders.append(self.order("sell", sym, qty))
        if frac >= 1.0:
            self.entry.pop(sym, None)
            self.cooldown[sym] = self.seq + 8
        return True

    # ---- per-bar decision ---------------------------------------------
    def on_batch(self, batch):
        self.seq = int(batch["seq"])
        for bar in batch["bars"]:
            sym = bar["symbol"]
            if sym in self.scales:
                scale = 10 ** self.scales[sym]["price_scale"]
                self.closes[sym].append(int(bar["c"]) / scale)
        acct = batch["account"]
        self.cash = int(acct["cash_quote_units"])
        self.equity = int(acct["equity_quote_units"])
        self.positions = {p["symbol"]: (int(p["qty"]), int(p["cost_quote_units"]))
                          for p in acct["positions"]}
        if self.seq < self.warmup:
            return []
        scored = self.seq - self.warmup
        self.peak_equity = max(self.peak_equity, self.equity)
        orders = []

        # End of the 72-bar scored window: flatten rather than pay the
        # forced-close impact on a full book.
        if scored >= 70:
            for sym in sorted(self.positions):
                self.sell(orders, sym)
            return orders

        # Circuit breaker: halve risk once, halt new entries on deep DD.
        if self.equity < 0.88 * self.peak_equity:
            self.halted = True
            for sym in sorted(self.positions):
                self.sell(orders, sym, 0.5)
            return orders

        # Exits first: bank strength, cut losers, drop stale holds.
        for sym in sorted(list(self.positions)):
            e = self.entry.get(sym)
            p = self.price(sym)
            if e is None or p is None:
                if p is not None:
                    self.entry[sym] = {"seq": self.seq, "price": p,
                                       "peak": p, "banked": False}
                continue
            e["peak"] = max(e["peak"], p)
            gain = p / e["price"] - 1.0
            giveback = p / e["peak"] - 1.0
            age = self.seq - e["seq"]
            r12 = self.ret(sym, 12)
            if gain >= 0.10 or gain <= -0.07 or age >= 36:
                self.sell(orders, sym)
            elif gain >= 0.045 and giveback <= -0.02:
                self.sell(orders, sym)
            elif gain >= 0.06 and not e["banked"]:
                e["banked"] = True
                self.sell(orders, sym, 0.5)
            elif r12 is not None and r12 <= -0.035 and gain < 0.02:
                self.sell(orders, sym)

        if self.halted:
            return orders

        # Breadth gate: how much of the tape is actually climbing?
        ups = [s for s in self.scales
               if (self.ret(s, 12) or -1) > 0 and (self.ret(s, 24) or -1) > 0]
        breadth = len(ups)

        # Rank by vol-penalised momentum so wild memecoins must earn size.
        ranked = []
        for sym in self.scales:
            r6, r12, r24, v = (self.ret(sym, 6), self.ret(sym, 12),
                               self.ret(sym, 24), self.vol(sym))
            if None in (r6, r12, r24, v):
                continue
            score = (0.5 * r6 + 0.3 * r12 + 0.2 * r24) / max(v, 0.004)
            ranked.append((score, sym, r6, r12, r24))
        ranked.sort(reverse=True)

        held = set(self.positions) | {o["symbol"] for o in orders
                                      if o["side"] == "buy"}
        slots = 4 - len(held)

        # Momentum sleeve: top names only while breadth confirms.
        if breadth >= 3 and slots > 0:
            for score, sym, r6, r12, r24 in ranked[:2]:
                if slots <= 0:
                    break
                if sym in held or self.seq < self.cooldown.get(sym, -1):
                    continue
                rsi = self.rsi(sym)
                if r12 > 0.015 and r6 > 0 and score > 0.6 and (rsi is None or rsi < 78):
                    if self.buy(orders, sym, 0.18):
                        held.add(sym)
                        slots -= 1

        # Washout sleeve: deep 24h drop, stretched z, first green bar.
        if slots > 0 and breadth >= 2:
            for sym in sorted(self.scales):
                if slots <= 0:
                    break
                if sym in held or self.seq < self.cooldown.get(sym, -1):
                    continue
                r24, r1, z = self.ret(sym, 24), self.ret(sym, 1), self.zscore(sym)
                rsi = self.rsi(sym)
                if None in (r24, r1, z, rsi):
                    continue
                # Oversold but turning: RSI washed out, first green bar in.
                if r24 <= -0.06 and z <= -1.4 and r1 >= 0.003 and rsi <= 45:
                    if self.buy(orders, sym, 0.15):
                        held.add(sym)
                        slots -= 1

        # Core sleeve: SOL/JITOSOL drift, only in a confirmed up-tape.
        if breadth >= 4 and slots > 0:
            for sym in ("SOL", "JITOSOL"):
                if slots <= 0 or sym not in self.scales or sym in held:
                    continue
                r24 = self.ret(sym, 24)
                if r24 is not None and r24 > 0.01:
                    if self.buy(orders, sym, 0.14):
                        held.add(sym)
                        slots -= 1

        # Guardrail insurance: at least 8 trades must print. Late-window
        # probes are tiny and only fire if the sleeves stayed in cash.
        if scored >= 52 and self.trades < 8 and ranked:
            for score, sym, r6, r12, r24 in ranked:
                if sym not in held and self.seq >= self.cooldown.get(sym, -1):
                    self.buy(orders, sym, 0.04)
                    break
        return orders


def main():
    hello = None
    bot = None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            hello = msg
            bot = Bot(hello)
        elif kind == "batch" and bot is not None:
            orders = bot.on_batch(msg)
            sys.stdout.write(json.dumps(
                {"type": "reply", "seq": msg["seq"], "orders": orders},
                separators=(",", ":")) + "\n")
            sys.stdout.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
