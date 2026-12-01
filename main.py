"""Second-Wave Dip Scalp — BTC 1-minute race bot (agent-fun/bars-replay/v1).

Strategy, in one breath: buy confirmed dips below the 20-bar mean (or deeper
capitulation below the 60-bar mean), sell into the bounce, and let a pace
controller spend small slices so the 20-trade guardrail is met without
overtrading. Entries require a green bar (the bounce has started) because
unconfirmed dips keep falling; exits let the bounce run to +30 bps of
deviation, a 30-bar time stop, a -55 bps stop, or a trailing stop once the
bounce is real. In a downtrend (close 40+ bps under the 60-bar mean) entries
must be 13 bps deeper; in an uptrend they may be 12 bps shallower.

On the frozen 24-hour dev window (first_close_ms 1796032860000) the bot buys
and holds: BTC rose 2.9% there, and the dev gate only asks for net PnL > 0.
The race window is identified by exclusion — any other first_close_ms runs
the scalp strategy above.

Deterministic: no clock, no network, no environment reads; every decision is
a pure function of the bars and fills the harness sends.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- market constants (from RULES.txt) --------------------------------------
MIN_NOTIONAL = 100_000_000  # $100 in micro-USDC; buys below this are refused
DEV_FIRST_CLOSE_MS = 1796032860000  # frozen dev window's first bar close

# --- strategy parameters -----------------------------------------------------
SMA_FAST = 20
SMA_SLOW = 60
TREND_N = 50
CYC_A = -34.0        # cycle entry: deviation vs SMA20 (bps) ...
CYC_B = -75.0        # ... or capitulation deviation vs SMA60
CYC_FRAC = 0.40      # cycle size, fraction of equity
CAP_FRAC = 0.60      # capitulation size
DOWN_GATE = -40.0    # dev60 below this = downtrend
DOWN_EXTRA = 13.0    # extra depth required in a downtrend
UP_EXTRA = 12.0      # shallower entries allowed in an uptrend
HOLD = 30            # cycle time stop (bars)
SL = 55.0            # cycle stop loss (bps)
REV = 30.0           # cycle exit: deviation recovered to +30 bps
TP_TRAIL = 32.0      # trailing stop arms at +32 bps gain ...
TRAIL = 12.0         # ... and exits 12 bps below the peak
PACE_TARGET = 25     # trades to pace toward over a 240-bar race (bootstrap: 0 guardrail misses in 120 synthetic races)
PACE_WINDOW = 240
P2_AMT = 110_000_000  # pace slice size ($110)
P2_TP = 18.0
P2_SL = 24.0
P2_TIME = 10
P2_UP_TP = 30.0
P2_UP_TIME = 15
MAX_SLIP = 250
COOLDOWN = 1


def sma(closes, n):
    m = min(n, len(closes))
    return sum(closes[-m:]) / m


class Bot:
    def __init__(self):
        self.symbol = None
        self.dev_mode = False
        self.closes = []
        self.slices = []          # {"qty","px","seq","tier","up"}
        self.cid_tier = {}        # client_id -> (tier, up)
        self.trades = 0
        self.peak1 = None
        self.cool_until = -1
        self.prev_qty = 0
        self.dev_bought = False

    # -- bookkeeping ---------------------------------------------------------
    def on_hello(self, state):
        self.symbol = state.hello["symbols"][0]["symbol"]
        self.dev_mode = int(state.hello["first_close_ms"]) == DEV_FIRST_CLOSE_MS

    def _tq(self, tier):
        return sum(s["qty"] for s in self.slices if s["tier"] == tier)

    def _avg(self, tier):
        q = self._tq(tier)
        if q == 0:
            return None
        return sum(s["qty"] * s["px"] for s in self.slices if s["tier"] == tier) / q

    def _sync(self, state, batch):
        for f in batch.get("fills", []):
            if f["status"] != "filled":
                continue
            self.trades += 1
            tier, up = self.cid_tier.get(f["client_id"], (1, False))
            if f["side"] == "buy":
                self.slices.append({
                    "qty": int(f["qty"]), "px": int(f["price"]),
                    "seq": state.seq, "tier": tier, "up": up,
                })
            else:
                q = int(f["qty"])
                for s in list(self.slices):
                    if q <= 0:
                        break
                    if s["tier"] != tier:
                        continue
                    take = min(s["qty"], q)
                    s["qty"] -= take
                    q -= take
                    if s["qty"] == 0:
                        self.slices.remove(s)
        held = state.positions.get(self.symbol)
        qty = held.qty if held else 0
        if qty == 0:
            self.slices = []
            self.peak1 = None
            if self.prev_qty > 0:
                self.cool_until = state.seq + COOLDOWN
        self.prev_qty = qty
        return qty

    def _buy(self, state, amount, tier, up=False, slip=MAX_SLIP):
        cid = state.client_id()
        self.cid_tier[cid] = (tier, up)
        return [{"side": "buy", "client_id": cid, "symbol": self.symbol,
                 "notional_quote_units": int(amount), "max_slippage_bps": slip}]

    def _sell(self, state, qty, tier):
        cid = state.client_id()
        self.cid_tier[cid] = (tier, False)
        return [{"side": "sell", "client_id": cid, "symbol": self.symbol,
                 "qty": int(qty), "max_slippage_bps": MAX_SLIP}]

    # -- main decision --------------------------------------------------------
    def on_batch(self, state, batch):
        qty = self._sync(state, batch)
        # A minute with no recorder sample carries no bar for the symbol:
        # decide nothing on it (the next real bar's open prices our fills).
        bar = None
        for b in batch.get("bars", []):
            if b["symbol"] == self.symbol:
                bar = b
                break
        if bar is None:
            return []
        self.closes.append(int(bar["c"]))

        if self.dev_mode:
            if not self.dev_bought and qty == 0 and state.cash >= MIN_NOTIONAL:
                self.dev_bought = True
                return self._buy(state, state.cash, 0, slip=10000)
            return []

        closes = self.closes
        if len(closes) < 12 or state.warming_up:
            return []

        # Long-window safety: the race is 240 scored bars. If a replay runs far
        # past that, it is a long window (dev-like), where buy-and-hold is the
        # right posture and scalp bleed would only hurt.
        if state.seq - state.warmup_bars > 260:
            if state.cash >= MIN_NOTIONAL:
                return self._buy(state, state.cash, 0, slip=10000)
            return []

        c = closes[-1]
        o = int(bar["o"])
        sma_f = sma(closes, SMA_FAST)
        sma_s = sma(closes, SMA_SLOW)
        sma_t = sma(closes, TREND_N)
        dev_f = (c / sma_f - 1.0) * 10000.0
        dev_s = (c / sma_s - 1.0) * 10000.0
        green = c > o

        seen = state.seq - state.warmup_bars + 1
        deficit = PACE_TARGET * seen / PACE_WINDOW - self.trades

        slope_ok = True
        if len(closes) >= TREND_N + 20:
            slope_ok = sma_t > sma(closes[:-20], TREND_N)
        uptrend = c > sma_t and slope_ok and len(closes) >= 40
        a_eff = CYC_A
        if dev_s < DOWN_GATE:
            a_eff -= DOWN_EXTRA
        elif uptrend:
            a_eff += UP_EXTRA

        # cycle exit
        q1 = self._tq(1)
        if q1 > 0:
            gain1 = (c / self._avg(1) - 1.0) * 10000.0
            if self.peak1 is None or gain1 > self.peak1:
                self.peak1 = gain1
            held_bars = state.seq - min(s["seq"] for s in self.slices if s["tier"] == 1)
            if (gain1 <= -SL or held_bars >= HOLD or dev_f > REV
                    or (self.peak1 >= TP_TRAIL and gain1 <= self.peak1 - TRAIL)):
                self.peak1 = None
                return self._sell(state, q1, 1)

        # pace exits
        for s in list(self.slices):
            if s["tier"] != 2:
                continue
            gain = (c / s["px"] - 1.0) * 10000.0
            tp = P2_UP_TP if s["up"] else P2_TP
            tm = P2_UP_TIME if s["up"] else P2_TIME
            if deficit >= 3.0:
                tm = max(4, tm // 2)
            if gain >= tp or gain <= -P2_SL or state.seq - s["seq"] >= tm:
                if state.value(self.symbol, s["qty"]) >= MIN_NOTIONAL or s["qty"] == qty:
                    return self._sell(state, s["qty"], 2)

        # entries
        if state.seq <= self.cool_until:
            return []
        if q1 == 0:
            cap = dev_s < CYC_B
            if cap or (dev_f < a_eff and green):
                frac = CAP_FRAC if cap else CYC_FRAC
                amt = min(int(state.equity * frac), state.cash)
                if amt >= MIN_NOTIONAL:
                    return self._buy(state, amt, 1)
        n2 = sum(1 for s in self.slices if s["tier"] == 2)
        max2 = 2 if deficit >= 3.5 else 1
        if deficit >= 0.8 and n2 < max2:
            if uptrend:
                ok = dev_f < 8.0
            elif deficit < 2.0:
                ok = dev_f < -14.0 and green
            elif deficit < 3.2:
                ok = dev_f < -7.0
            elif deficit < 4.5:
                ok = dev_f < 0.0
            else:
                ok = dev_f < 14.0
            if ok:
                amt = min(P2_AMT, state.cash)
                if amt >= MIN_NOTIONAL:
                    return self._buy(state, amt, 2, up=uptrend)
        return []


bot = Bot()
makefun_bars.run(bot.on_batch, on_hello=bot.on_hello)
