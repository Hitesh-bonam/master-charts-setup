"""Base detection — the core of the screener.

THE MODEL (BananaPatterns-style)
--------------------------------
* A base starts on a day whose close is higher than every close after it; that close is the
  base's **pivot** (its "lid"). The base lasts until its **breakout**.
* A close above the pivot is the breakout when it is also above the highest price the base has seen, or
  when a later close is, or when the lid holds for 5 closes, before any close back under the lid.
  Otherwise it was a **failed poke**: the base carries on and its lid rises to the poke's close.
  (One rule for young and old bases; it explains 629 of 661 bases read from BananaPatterns' tables exactly.)
* Bases nest. At any moment the open bases form a stack of falling pivots: the bottom one
  started at the all-time high (level 1, "blue sky"), the ones above it are inner bases
  (level 2, 3, ...). A close that clears several pivots breaks out of all of them at once.
* A base counts once it is `bases.min_weeks` old (weeks = sessions / 5).

MEASURES (for a base that started on day s, judged on day t)
------------------------------------------------------------
* baseWk     (t - s) / 5
* baseDepth  deepest low inside the base below the pivot, %
* coil       Tightening: average true-range % in the 2nd half of the base ÷ the 1st half
* dry        Volume dry-up: average volume in the 2nd half ÷ the 1st half
* ud / net   up-day volume ÷ down-day volume in the base;  net = (up − down) / (up + down)
* dryDepth   the quietest 3-day stretch's volume ÷ the base's median volume; quietAgo = sessions since
* level      1 = at the all-time high; overhead = % to the next pivot above
* squats     days whose high went above the pivot but closed back under it
* shakeouts  a new base low that closed back above the old low and was never closed under again
* contractions  zigzag swings (bases.zigzag_pct) from swing high to swing low inside the base
* failed poke   a close above the pivot that closed back under it the next session (the base goes on); if the
                base then breaks down before any higher close, that poke was its breakout after all
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from types import SimpleNamespace

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


class RangeQuery:
    """O(1) range min / max (sparse table) over a float array; i..j inclusive."""

    def __init__(self, a: np.ndarray, fn):
        self.fn = fn
        self.t = [np.asarray(a, dtype=float)]
        j = 1
        n = len(a)
        while (1 << j) <= n:
            prev = self.t[-1]
            half = 1 << (j - 1)
            self.t.append(fn(prev[:-half], prev[half:]))
            j += 1

    def q(self, i: int, j: int) -> float:
        if j < i:
            return math.nan
        k = (j - i + 1).bit_length() - 1
        return float(self.fn(self.t[k][i], self.t[k][j - (1 << k) + 1]))


def zigzag_contractions(h: np.ndarray, l: np.ndarray, a: int, t: int, pct: float,
                        min_tail_pct: float = 1.0) -> list[dict]:
    """Swing-high -> swing-low pullbacks inside bars a..t (zigzag with `pct` % reversals).

    Starts at bar a assuming it is the swing high (the pivot day). The last, still-open
    pullback is included when it is at least `min_tail_pct` deep (often the tightest one)."""
    if t <= a:
        return []
    th = pct / 100.0
    out: list[dict] = []
    hi, hi_i = h[a], a
    lo, lo_i = math.inf, -1
    mode = "down"            # start at the pivot day, looking for the first pullback
    for i in range(a + 1, t + 1):
        if mode == "down":
            depth = (hi - lo) / hi * 100 if lo_i >= 0 else 0.0
            if h[i] > hi and depth < pct:
                # a higher high before any real pullback: the swing high moves up
                hi, hi_i, lo, lo_i = h[i], i, math.inf, -1
                continue
            if lo_i >= 0 and lo_i < i and depth >= pct and h[i] >= lo * (1 + th):
                out.append({"hi": hi_i, "lo": lo_i, "depth": depth})   # rally off the low confirms it
                mode = "up"
                hi, hi_i = h[i], i
                continue
            if l[i] < lo:
                lo, lo_i = l[i], i
        else:
            if h[i] > hi:
                hi, hi_i = h[i], i
            if l[i] <= hi * (1 - th):
                mode = "down"
                lo, lo_i = l[i], i
    # the open (unconfirmed) swing at the right edge — often the tightest one
    if mode == "down" and lo_i >= 0:
        depth = (hi - lo) / hi * 100
        if depth >= min_tail_pct:
            out.append({"hi": hi_i, "lo": lo_i, "depth": depth, "open": True})
    elif mode == "up" and hi_i < t:
        j = hi_i + 1 + int(np.argmin(l[hi_i + 1:t + 1]))
        depth = (hi - l[j]) / hi * 100
        if depth >= min_tail_pct:
            out.append({"hi": hi_i, "lo": j, "depth": depth, "open": True})
    return out


@dataclass
class Walk:
    """Result of running the base stack over a stock's history."""
    breakouts: list = field(default_factory=list)   # (s, pivot, b, level, overhead_pivot)
    crosses: list = field(default_factory=list)     # (d, s, pivot, level, overhead_pivot, closed_above)
    stack: list = field(default_factory=list)       # [(s, pivot)] open bases at the end, bottom first
    fpokes: list = field(default_factory=list)      # (d, s, old pivot): failed pokes of valid bases
    info: dict = field(default_factory=dict)        # (s, b) -> parent's low before the base began
    died: dict = field(default_factory=dict)        # (s, b) -> day the base broke down (a poke that stands as its breakout)
    orphans: dict = field(default_factory=dict)     # {(s, b): day its outer base broke down}: hidden from the lists, kept for backtests


class Engine:
    """Base engine for one stock. `arr` holds aligned numpy arrays (see indicators.stock_arrays)."""

    def __init__(self, arr: dict, cfg: dict, pre_ath: tuple | None = None):
        self.cfg = cfg
        self.dates: pd.DatetimeIndex = pd.DatetimeIndex(arr["dates"])
        self.o = np.asarray(arr["o"], float)
        self.h = np.asarray(arr["h"], float)
        self.l = np.asarray(arr["l"], float)
        self.c = np.asarray(arr["c"], float)
        self.v = np.asarray(arr["v"], float)
        self.arr = arr
        self.n = len(self.c)
        n = self.n
        bcfg = cfg["bases"]
        self.min_weeks = float(bcfg.get("min_weeks", 2.2))
        self.min_sess = int(math.floor(self.min_weeks * 5)) + 1
        # a base is 'young' (a close over its lid may just raise it) for this many sessions; from then on such a
        # close ends it, listed or not (default: until it is old enough to break out)
        self.young_n = int(bcfg.get("young_sessions", self.min_sess))
        self.inner_ends = bool(bcfg.get("outer_breakout_ends_young", False))
        self.confirm = bool(bcfg.get("confirm_breakout", True))
        self.confirm_skip = 1 + float(bcfg.get("confirm_skip_pct", 3.0)) / 100
        self.young_absorb = bool(bcfg.get("young_base_absorbs", True))
        self.higher_low = bool(bcfg.get("inner_needs_higher_low", True))
        self.hl_tol = 1 - float(bcfg.get("higher_low_tolerance_pct", 0)) / 100
        self.hl_basis = str(bcfg.get("higher_low_basis", "low"))
        self.cfg_b = bcfg
        self.peak_n = int(bcfg.get("peak_lookback", 2))
        self.trace = None                                   # set to {} to record every base's life
        self.lid_high = str(bcfg.get("lid_mode", "close")) == "high"
        self.confirm_n = int(bcfg.get("confirm_sessions", 1))   # the breakout must hold this many closes
        self.young_pct = 1 + float(bcfg.get("young_absorb_pct", 2.0)) / 100
        self.poke_age = int(bcfg.get("poke_min_sessions", 2))   # a failed poke needs a base at least this old
        self.m_from_pivot = bool(bcfg.get("measure_from_pivot_day", False))
        self.ud_from_pivot = bool(bcfg.get("updown_from_pivot_day", False))
        self.mid_ceil = bool(bcfg.get("half_split_ceil", False))
        self.ud_skip_first = bool(bcfg.get("updown_skip_first_day", False))
        self.young_dip = 1 - float(bcfg.get("young_absorb_dip_pct", 0.0)) / 100
        self.young_atr = float(bcfg.get("young_absorb_atr", 0.0))
        self.skip_old_only = bool(bcfg.get("confirm_skip_old_only", False))   # >0: absorb closes within k x ATR% of the lid   # the pivot close tops the previous (n-1) closes
        self.hl_dynamic = bool(bcfg.get("higher_low_dynamic", False))
        # >0: the shakeout allowance is this many x the stock's 14-day average range % (instead of a flat %)
        self.hl_atr = float(bcfg.get("higher_low_atr_mult", 0.0))
        self.hl_atr_n = int(bcfg.get("higher_low_atr_sessions", 14))
        self.hl_atr_max = float(bcfg.get("higher_low_atr_max_pct", 100.0))
        # a shakeout is short: this many closes in a row under the outer base's low end the inner base (0 = off)
        self.hl_run = int(bcfg.get("higher_low_max_closes_under", 0))
        self.hl_run_pct = 1 - float(bcfg.get("higher_low_under_pct", 0.0)) / 100
        self.zz = float(bcfg.get("zigzag_pct", 4))
        self.zz_atr = float(bcfg.get("zigzag_atr_mult", 2.0))
        self.fp_n = int(bcfg.get("failed_poke_sessions", 10))
        # a young base whose lid rises: does its start move to the new lid's day? (sessions; 0 = never)
        # young bases (too young to break out): a close above the lid but not above the pivot day's
        # intraday high just raises the lid; a close above that high ends the base
        self.young_high = bool(bcfg.get("young_base_high_line", False))
        self.young_high_hold = str(bcfg.get("young_high_after", "end"))
        self.yh_age = int(bcfg.get("young_high_min_sessions", 2))
        # ...or a close over the lid that then holds: this many closes in a row at / above the old lid (0 = off)
        self.young_hold = int(bcfg.get("young_hold_sessions", 0))
        self.young_hold_open = bool(bcfg.get("young_hold_unproven", False))   # count it while the closes so far hold?
        # base: highest high in the base; nonpoke: ... leaving out days that closed above the lid;
        # afterlid: highest high since the lid was last set (exclusive); pivot: the pivot day's high
        self.yh_mode = str(bcfg.get("young_high_line", "base"))
        self.conf_tol = 1 - float(bcfg.get("confirm_tolerance_pct", 0)) / 100   # a close this far under the lid still holds
        self.ft_n = int(bcfg.get("followthrough_sessions", 0))
        self.ft_up = 1 + float(bcfg.get("followthrough_pct", 0.5)) / 100
        self.tie = bool(bcfg.get("tie_moves_start", False))
        self.tie_poke = bool(bcfg.get("tie_is_poke", False))
        self.tie_max = int(bcfg.get("tie_max_sessions", 10 ** 6))
        self.spawn = str(bcfg.get("poke_spawns_base", "none"))   # none | pokes | old | all
        self.same_keep = str(bcfg.get("same_pivot_keeps", "older"))   # older | younger
        self.line_all = bool(bcfg.get("line_rule_all_bases", False))
        # a breakout whose next close is higher still is confirmed at once (no hold / follow-through checks)
        self.next_higher = bool(bcfg.get("confirm_next_higher", False))
        self.nh_mode = str(bcfg.get("confirm_next_higher_mode", "all"))   # all | inner (innermost base only) | line   # old bases too: lid rises under the line
        # a close above the base's highest intraday high within this many sessions, with no close back under the lid
        # before it, confirms the breakout (0 = only the next close can, see confirm_next_higher)
        self.clear_n = int(bcfg.get("confirm_clears_high_sessions", 0))
        # a failed poke counts as the breakout after all when the base then breaks down before a higher close
        self.dead_poke = bool(bcfg.get("poke_stands_if_base_dies", False))
        self.dead_clean = float(bcfg.get("dead_poke_clean_pct", -100.0))   # ...a base whose closes stayed this % over the outer base's low
        self.dead_lvl = int(bcfg.get("dead_poke_max_level", 99))           # ...and that is nested at most this deep
        # an inner base's breakout is dropped from the lists once its outer base breaks down without breaking out
        self.orphan = bool(bcfg.get("drop_if_outer_base_dies", False))
        self.orphan_gain = 1 + float(bcfg.get("drop_if_gain_under_pct", 10 ** 6)) / 100   # ...if no close got this far over its pivot
        # one rule for every close over a lid, young base or old (see is_breakout in walk)
        self.one_rule = bool(bcfg.get("one_breakout_rule", False))
        self.one_hold = int(bcfg.get("breakout_holds_sessions", 5))
        self.skip_mode = str(bcfg.get("confirm_skip_mode", "pct"))   # pct | line | either | both
        self.first_n = int(bcfg.get("young_high_first_days", 2))
        self.skip_line = str(bcfg.get("confirm_skip_line", self.yh_mode))   # which line (see young_high_line)
        self.confirm_young = int(bcfg.get("confirm_sessions_young", self.confirm_n))
        self.restart_young = int(bcfg.get("young_lid_restart_sessions", 0))
        self.restart_mode = str(bcfg.get("young_lid_restart_mode", "poke"))

        prev = np.r_[self.c[0], self.c[:-1]]
        tr = np.maximum(self.h - self.l, np.maximum(np.abs(self.h - prev), np.abs(self.l - prev)))
        basis = str(bcfg.get("range_basis", "tr_prev"))
        if basis == "tr_close":
            self.trp = tr / self.c * 100
        elif basis == "hl_close":
            self.trp = (self.h - self.l) / self.c * 100
        elif basis == "hl_prev":
            self.trp = (self.h - self.l) / prev * 100
        elif basis == "tr_abs":
            self.trp = tr.copy()
        else:
            self.trp = tr / prev * 100
        self.trp[0] = (self.h[0] - self.l[0]) / self.c[0] * 100
        ref = self.o if str(bcfg.get("updown_basis", "prev")) == "open" else prev
        up = np.where(self.c > ref, self.v, 0.0)
        dn = np.where(self.c < ref, self.v, 0.0)
        up[0] = dn[0] = 0.0
        z = np.zeros(1)
        self.P_trp = np.r_[z, np.cumsum(self.trp)]
        pct = tr / prev * 100                           # true range as % of the previous close
        pct[0] = (self.h[0] - self.l[0]) / self.c[0] * 100
        self.P_trpct = np.r_[z, np.cumsum(pct)]          # (the zigzag threshold always works in %)
        self.P_v = np.r_[z, np.cumsum(self.v)]
        self.P_up = np.r_[z, np.cumsum(up)]
        self.P_dn = np.r_[z, np.cumsum(dn)]
        self.P_nup = np.r_[z, np.cumsum(up > 0)]
        self.P_ndn = np.r_[z, np.cumsum(dn > 0)]
        self.ud_avg = str(bcfg.get("updown_mode", "sum")) == "avg"
        self.rq_low = RangeQuery(self.l, np.minimum)
        self.rq_high = RangeQuery(self.h, np.maximum)
        self.rq_close_min = RangeQuery(self.c, np.minimum)
        v3 = np.convolve(self.v, np.ones(3) / 3, mode="full")[:n]
        v3[:2] = np.inf
        self.v3 = v3
        self.rq_v3 = RangeQuery(v3, np.minimum)

        # A true all-time high from before the daily data begins sits at the bottom of the stack.
        self.pre = None
        if pre_ath and pre_ath[1] and n:
            pdate, pval = pd.Timestamp(pre_ath[0]), float(pre_ath[1])
            if pval > float(np.nanmax(self.c[: max(1, min(n, 5))])):
                n_pre = int(np.busday_count(pdate.date(), self.dates[0].date()))
                self.pre = (-max(n_pre, 1), pval, pdate)

    # ------------------------------------------------------------------ the walk
    def walk(self, record_crosses: bool = True) -> Walk:
        """Run the stack of open bases over the whole history.

        Every close that is lower than the one before sits on the stack, but only some are bases:
          * the pivot day must be a real peak (close above the day before), and
          * an inner base must sit on the right side of the base around it: its lows stay above
            the low the outer base had made before the inner one started (a higher low). Lower
            peaks on the way down are not bases of their own.
        Breakouts / crosses are recorded only for such bases."""
        c = self.c.tolist()
        h = self.h.tolist()
        ms, ya = self.min_sess, self.young_n
        rq = self.rq_close_min if self.hl_basis == "close" else self.rq_low
        # the outer base's low the inner one is held to (default: measured the same way)
        pb = str(self.cfg_b.get("higher_low_parent_basis", self.hl_basis))
        rqp = self.rq_close_min if pb == "close" else self.rq_low
        st_s: list[int] = []
        st_p: list[float] = []
        st_pl: list[float] = []      # parent's low before this base began (-inf for the bottom base)
        st_th: list[float] = []      # breakout line (lid_mode high: high of the day that set the lid)
        st_lh: list[float] = []      # young-base line so far (see young_high_line) ...
        st_lu: list[int] = []        # ... and the first day not yet folded into it
        st_lr: list[int] = []        # day the lid was last raised (-1: still the pivot day's close)
        if self.pre:
            st_s.append(self.pre[0])
            st_p.append(self.pre[1])
            st_pl.append(-math.inf)
            st_th.append(self.pre[1])
            st_lh.append(self.pre[1]); st_lu.append(0); st_lr.append(-1)
        res = Walk()
        bo, cr = res.breakouts, res.crosses

        def ok(k: int, e: int) -> bool:
            if self.hl_dynamic and self.higher_low and abs(st_pl[k]) != math.inf and st_s[k] + 1 <= e:
                return dyn_valid(e)[k]         # measure against the base that is below it now
            return holds(st_s[k], st_pl[k], e)

        def holds(s: int, pl: float, e: int) -> bool:
            """is a base that began on day s, with the outer base's low at pl, still a base on day e?"""
            if pl == math.inf:
                return False
            if not self.higher_low or pl == -math.inf or s + 1 > e:
                return True
            low = rq.q(max(s + 1, 0), e)
            if low <= pl * hl_tol(s):
                return False
            line = pl * self.hl_run_pct
            return not (self.hl_run and low < line and stays_under(max(s + 1, 0), e, line))

        def stays_under(a: int, e: int, line: float) -> bool:
            run = 0
            for x in c[a:e + 1]:
                run = run + 1 if x < line else 0
                if run >= self.hl_run:
                    return True
            return False

        def hl_tol(s: int) -> float:
            if self.hl_atr <= 0:
                return self.hl_tol
            a = max(0, s - self.hl_atr_n + 1)
            atrp = (self.P_trpct[s + 1] - self.P_trpct[a]) / max(1, s + 1 - a)
            return 1 - min(self.hl_atr * atrp, self.hl_atr_max) / 100

        dyn_cache = {}

        def dyn_valid(e: int) -> list:
            key = (e, tuple(st_s), tuple(st_pl))
            if dyn_cache.get("k") != key:
                val, near = [], None                     # bottom-up: each base against the nearest valid one below
                for k2 in range(len(st_s)):
                    s2 = st_s[k2]
                    if st_pl[k2] == math.inf:
                        val.append(False); continue
                    v = True
                    if near is not None and s2 + 1 <= e:
                        ps = max(st_s[near] + 1, 0)
                        if s2 - 1 >= ps:
                            v = rq.q(max(s2 + 1, 0), e) > rq.q(ps, s2 - 1) * self.hl_tol
                    val.append(v)
                    if v:
                        near = k2
                dyn_cache["k"], dyn_cache["v"] = key, val
            return dyn_cache["v"]

        def enclosing(k: int, e: int):
            """valid bases below stack position k: (count, nearest pivot)"""
            cnt, near = 0, None
            for j in range(k - 1, -1, -1):
                if ok(j, e):
                    cnt += 1
                    if near is None:
                        near = st_p[j]
            return cnt, near

        poked: list = []                       # failed pokes not settled yet: (poke's close, parent's low, breakout)
        inside: dict = {}                      # outer base still open: its start -> [breakouts of bases inside it]

        def outer_start(k: int, e: int):
            for j in range(k - 1, -1, -1):
                if ok(j, e):
                    return st_s[j]
            return None

        def settle(t: int) -> None:
            """outer bases that broke down today take the breakouts inside them along; ones that broke out keep them"""
            pos = {s_: j for j, s_ in enumerate(st_s)}
            for s_ in list(inside):
                j = pos.get(s_)
                if j is None:
                    del inside[s_]                    # broke out (or merged into another base): settled
                elif not ok(j, t):
                    for x in inside.pop(s_):
                        if max(c[x[2]:t + 1]) < x[1] * self.orphan_gain:
                            res.orphans[(x[0], x[2])] = t

        for t in range(self.n):
            ct, ht = c[t], h[t]
            spawn = False
            if poked:                          # a higher close: the base carried on; broken down: the poke was its breakout
                poked = [x for x in poked if ct <= x[0]]
                for x in [x for x in poked if not holds(x[2][0], x[1], t)]:
                    poked.remove(x)
                    bo.append(x[2])
                    res.info[(x[2][0], x[2][2])] = x[1]
                    res.died[(x[2][0], x[2][2])] = t
                    if self.orphan and x[3] is not None:
                        inside.setdefault(x[3], []).append(x[2])
                    res.fpokes = [f for f in res.fpokes if (f[1], f[0]) != (x[2][0], x[2][2])]   # no longer a failed poke
            if record_crosses and st_p and st_p[-1] < ht:
                k = len(st_p) - 1
                while k >= 0 and st_p[k] < ht:
                    if t - st_s[k] >= ms and ok(k, t - 1):
                        cnt, near = enclosing(k, t - 1)
                        cr.append((t, st_s[k], st_p[k], cnt + 1, near, ct > st_p[k]))
                    k -= 1
            # a close equal to the lid of the base on top moves its start to that later day (the pivot is the
            # LAST highest close); the base itself carries on
            if self.tie and st_p and st_p[-1] == ct and st_s[-1] >= 0 and t - st_s[-1] <= self.tie_max:
                if st_s[-1] in inside:
                    inside[t] = inside.pop(st_s[-1])
                st_s[-1] = t
            if self.tie_poke and st_p and st_p[-1] == ct and self.yh_mode == "nonpoke":
                k = len(st_p) - 1                     # a close equal to the lid counts as a poke day
                while k >= 0 and st_p[k] == ct:
                    if st_lu[k] <= t - 1:
                        st_lh[k] = max(st_lh[k], self.rq_high.q(max(st_lu[k], 0), t - 1))
                    st_lu[k] = t + 1
                    k -= 1
            tops = lambda k: st_p[k] < ct
            if st_p and tops(len(st_p) - 1):
                k0 = len(st_p) - 1
                while k0 >= 0 and tops(k0):
                    k0 -= 1
                seg = range(len(st_p) - 1, k0, -1)              # bases whose lid this close tops, top first
                # a base breaks only when the close also clears its breakout line (lid_mode high: the
                # intraday high of the day that set its highest close); otherwise its lid just rises
                def line_lp(k):
                    a0, lr = max(st_s[k], 0), st_lr[k]
                    if lr < 0 or lr > t - 1:
                        return self.rq_high.q(a0, t - 1)
                    x = self.rq_high.q(a0, lr - 1) if lr - 1 >= a0 else -math.inf
                    y = self.rq_high.q(lr + 1, t - 1) if t - 1 >= lr + 1 else -math.inf
                    return max(x, y)
                line = line_lp if self.yh_mode == "lastpoke" else \
                    (lambda k: self.rq_high.q(max(st_s[k], 0), min(t - 1, max(st_s[k], 0) + self.first_n - 1))) \
                    if self.yh_mode == "first" else \
                    (lambda k: self.rq_high.q(max(st_s[k], 0), t - 1)) if self.yh_mode == "base" else \
                    (lambda k: max(st_lh[k], self.rq_high.q(max(st_lu[k], 0), t - 1) if st_lu[k] <= t - 1 else -math.inf)) \
                    if self.yh_mode in ("nonpoke", "afterlid") else (lambda k: st_th[k])
                if self.young_high:
                    yn = self.young_hold
                    after = min(c[t + 1:t + 1 + yn]) if yn and t + 1 < self.n and (self.young_hold_open or t + yn < self.n) else -math.inf
                    crossed = [k for k in seg if (t - st_s[k] >= ya and not self.line_all) or t - st_s[k] < self.yh_age or line(k) < ct
                               or after >= st_p[k]]
                else:
                    crossed = [k for k in seg if not self.lid_high or st_th[k] < ct]
                raised = [k for k in seg if k not in crossed]
                nx = min(c[t + 1:t + 1 + self.confirm_n]) if (self.confirm and t + 1 < self.n) else None
                nx1 = min(c[t + 1:t + 1 + self.confirm_young]) if (self.confirm and t + 1 < self.n) else None
                nxk = lambda k: nx if t - st_s[k] >= ya else nx1
                # a strong close needs no confirmation — but only a base old enough to break out
                sline = line if self.skip_line == self.yh_mode else (
                    (lambda k: self.rq_high.q(max(st_s[k], 0), t - 1)) if self.skip_line == "base" else line_lp)
                if self.skip_mode == "line":           # a close above the base's line needs no confirmation
                    strong = lambda k: ct > sline(k)
                elif self.skip_mode == "either":
                    strong = lambda k: ct > line(k) or ct >= st_p[k] * self.confirm_skip
                elif self.skip_mode == "both":
                    strong = lambda k: ct > line(k) and ct >= st_p[k] * self.confirm_skip
                else:
                    strong = lambda k: ct >= st_p[k] * self.confirm_skip
                yend = self.young_high and self.young_high_hold == "end"
                # follow-through: a breakout that holds must also close higher within N sessions
                no_ft = False
                if self.ft_n and t + 1 < self.n:
                    no_ft = max(c[t + 1:t + 1 + self.ft_n]) < ct * self.ft_up and t + self.ft_n < self.n
                nh_ok = self.next_higher and t + 1 < self.n and c[t + 1] > ct
                nh_mode = self.nh_mode
                nh = lambda k: nh_ok and t - st_s[k] >= ya and (nh_mode == "all" or (nh_mode == "inner" and k == seg[0]) or (nh_mode == "line" and c[t + 1] > sline(k)))
                def clears(k):
                    top = sline(k)
                    for x in c[t + 1:t + 1 + self.clear_n]:
                        if x < st_p[k] or x > top:
                            return x > top
                    return False
                failed = [k for k in crossed if nx is not None and not nh(k) and not (t - st_s[k] >= ya and clears(k))
                          and (nxk(k) < st_p[k] * self.conf_tol or (no_ft and t - st_s[k] >= ya))
                          and t - st_s[k] >= self.poke_age
                          and not (yend and t - st_s[k] < ya)
                          and (not strong(k) or (self.skip_old_only and t - st_s[k] < ya))]
                if self.one_rule:
                    def is_breakout(k):
                        """a close over the lid breaks out when it is also above the highest price of the base, or when
                        that high is closed above, or the lid holds for `one_hold` closes, before a close back under
                        the lid. Otherwise it is a poke: the lid rises to it and the base goes on."""
                        if t - st_s[k] < self.yh_age:
                            return True                      # no pullback yet: the peak just moves up a day
                        top = self.rq_high.q(max(st_s[k], 0), t - 1)
                        if ct > top:
                            return True
                        for x in c[t + 1:t + 1 + self.one_hold]:
                            if x < st_p[k]:
                                return False
                            if x > top:
                                return True
                        return True
                    failed = [k for k in seg if not is_breakout(k)]
                    crossed, raised = list(seg), []
                pokes = set(failed)
                if self.young_absorb:          # a base too young to break out just raises its lid
                    # (only once it has had a pullback day: a straight run of higher closes is no base)
                    atrp = (self.P_trpct[t + 1] - self.P_trpct[max(0, t - 13)]) / (t + 1 - max(0, t - 13))
                    lim = (1 + self.young_atr * atrp / 100) if self.young_atr > 0 else self.young_pct
                    failed += [k for k in crossed if 2 <= t - st_s[k] < ya and k not in pokes
                               and ct < st_p[k] * lim
                               and self.rq_close_min.q(st_s[k] + 1, t - 1) <= st_p[k] * self.young_dip]
                if self.inner_ends:            # the outer base broke out today: young bases inside it end with it
                    out = [st_s[k] for k in crossed if k not in failed and t - st_s[k] >= ms and ok(k, t - 1)]
                    if out:
                        stays = lambda k: t - st_s[k] >= ya or st_s[k] <= min(out)
                        raised, failed = [k for k in raised if stays(k)], [k for k in failed if stays(k)]
                if self.dead_poke:
                    for k in pokes:
                        if t - st_s[k] >= ms and ok(k, t - 1):
                            cnt, near = enclosing(k, t - 1)
                            if cnt + 1 > self.dead_lvl or (abs(st_pl[k]) != math.inf and self.rq_close_min.q(
                                    max(st_s[k] + 1, 0), t - 1) < st_pl[k] * (1 + self.dead_clean / 100)):
                                continue
                            poked.append((ct, st_pl[k], (st_s[k], st_p[k], t, cnt + 1, near), outer_start(k, t - 1)))
                carry = [k for k in failed + raised if st_pl[k] != math.inf and ok(k, t - 1)]
                keep = min(carry) if carry else None           # the oldest real base carries on
                if keep is not None and keep in pokes and t - st_s[keep] >= ms:     # (a younger base only raises its lid)
                    res.fpokes.append((t, st_s[keep], st_p[keep]))
                tr = self.trace
                for k in seg:
                    gone = k in crossed and k not in failed
                    if tr is not None:
                        why = ("bo" if (t - st_s[k] >= ms and ok(k, t - 1)) else
                               ("young" if t - st_s[k] < ms else ("nonpeak" if st_pl[k] == math.inf else "hl-invalid"))) \
                            if gone else ("kept" if k == keep else "merged")
                        tr.setdefault(st_s[k], []).append((t, why, round(st_p[k], 2), round(ct, 2)))
                    if gone and t - st_s[k] >= ms and ok(k, t - 1):
                        cnt, near = enclosing(k, t - 1)
                        bo.append((st_s[k], st_p[k], t, cnt + 1, near))
                        res.info[(st_s[k], t)] = st_pl[k]
                        if self.orphan:
                            up_ = outer_start(k, t - 1)
                            if up_ is not None:
                                inside.setdefault(up_, []).append(bo[-1])
                if keep is not None:
                    ks, kpl, kth = st_s[keep], st_pl[keep], st_th[keep]
                    if self.yh_mode == "nonpoke":
                        klh = max(st_lh[keep], self.rq_high.q(max(st_lu[keep], 0), t - 1) if st_lu[keep] <= t - 1 else -math.inf)
                    else:
                        klh = -math.inf
                del st_s[k0 + 1:], st_p[k0 + 1:], st_pl[k0 + 1:], st_th[k0 + 1:], st_lh[k0 + 1:], st_lu[k0 + 1:], \
                    st_lr[k0 + 1:]
                if keep is not None:                            # lid rises to today's close
                    if kpl != math.inf:        # re-link to the base now below it (its old parent may be gone)
                        kpl = -math.inf
                        for j in range(len(st_p) - 1, -1, -1):
                            if st_pl[j] != math.inf and ok(j, t - 1):
                                ps = max(st_s[j] + 1, 0)
                                kpl = rqp.q(ps, ks - 1) if ks - 1 >= ps else math.inf
                                break
                    if self.restart_young and t - ks < self.restart_young and (
                            self.restart_mode == "all" or keep in pokes):
                        ks = t                         # the base starts again at its new lid
                    st_s.append(ks); st_p.append(ct); st_pl.append(kpl); st_th.append(max(kth, ht))
                    st_lh.append(klh); st_lu.append(t + 1); st_lr.append(t)
                    # the poke day also starts a base of its own, nested in the one whose lid it raised
                    spawn = self.spawn == "all" or (self.spawn == "pokes" and keep in pokes) or \
                        (self.spawn == "old" and keep in pokes and t - ks >= ms)
            if not st_p or st_p[-1] > ct or spawn:
                if (t > 0 and ct <= c[t - 1]) or any(c[j] > ct for j in range(max(0, t - self.peak_n + 1), t)):
                    pl = math.inf                      # not a peak: never a base of its own
                else:
                    pl = -math.inf
                    for j in range(len(st_p) - 1, -1, -1):
                        if st_pl[j] != math.inf and ok(j, t - 1):
                            ps = st_s[j]
                            pl = rqp.q(max(ps + 1, 0), t - 1) if t - 1 >= max(ps + 1, 0) else math.inf
                            break
                st_s.append(t)
                st_p.append(ct)
                st_pl.append(pl)
                st_th.append(ht if (self.lid_high or self.young_high) else ct)
                st_lh.append(-math.inf); st_lu.append(t); st_lr.append(-1)
                if self.trace is not None:
                    self.trace.setdefault(t, []).append((t, "push", round(ct, 2), pl))
            if inside:
                settle(t)
        if self.trace is not None:
            for k in range(len(st_s)):
                self.trace.setdefault(st_s[k], []).append((self.n - 1, "open" if ok(k, self.n - 1) else
                                                           ("open-nonpeak" if st_pl[k] == math.inf else "open-hl-invalid"),
                                                           round(st_p[k], 2), None))
        if self.dead_poke:
            bo.sort(key=lambda x: x[2])        # (stable: same-day breakouts keep their order)
        res.stack = [(s_, p_) for k, (s_, p_) in enumerate(zip(st_s, st_p)) if ok(k, self.n - 1)]
        if self.spawn != "none":
            # a base born on a failed poke shares its pivot with the base whose lid it raised; when both
            # break out together (or are both still open) only the older one counts
            first: dict = {}
            for x in res.breakouts:
                key = (x[2], round(x[1], 6))
                if key not in first or ((x[0] < first[key][0]) if self.same_keep == "older"
                                        else (x[0] > first[key][0])):
                    first[key] = x
            keep_ids = {id(x) for x in first.values()}
            res.breakouts = [x for x in res.breakouts if id(x) in keep_ids]
            seen, st2 = set(), []
            for s_, p_ in (res.stack if self.same_keep == "older" else res.stack[::-1]):
                if round(p_, 6) not in seen:
                    seen.add(round(p_, 6)); st2.append((s_, p_))
            res.stack = st2 if self.same_keep == "older" else st2[::-1]
            firstc: dict = {}
            for x in res.crosses:
                key = (x[0], round(x[2], 6))
                if key not in firstc or ((x[1] < firstc[key][1]) if self.same_keep == "older"
                                         else (x[1] > firstc[key][1])):
                    firstc[key] = x
            keep_c = {id(x) for x in firstc.values()}
            res.crosses = [x for x in res.crosses if id(x) in keep_c]
        return res

    # ------------------------------------------------------------------ measures
    def is_peak(self, s: int) -> bool:
        """A base can only start on a real peak: a close higher than the day before.
        (A falling close in a decline is in the stack but is not a base of its own.)"""
        return s <= 0 or self.c[s] > self.c[s - 1] or (self.tie and self.c[s] == self.c[s - 1])

    def start_date(self, s: int) -> pd.Timestamp:
        """The base's first day as shown on the site: the session after the pivot day."""
        if s < 0:
            return self.pre[2] if self.pre else self.dates[0]
        return self.dates[min(s + 1, self.n - 1)]

    def metrics(self, s: int, pivot: float, t: int, full: bool = True) -> dict:
        """Measures of the base that started on day s (pivot = its close), judged at day t."""
        a = max(s + 1, 0)
        sessions = t - s
        m = {"baseWk": round(sessions / 5, 1), "pivot": pivot}
        if a > t:
            m.update(baseDepth=0.0, coil=None, dry=None, ud=None, net=None, low=pivot, high=pivot)
            return m
        low = self.rq_low.q(a, t)
        hi = self.rq_high.q(max(s, 0), t)
        m["low"] = low
        m["high"] = hi
        m["baseDepth"] = round((pivot - low) / pivot * 100, 2)
        am = max(s, 0) if self.m_from_pivot else a          # window for tightening / dry-up
        nb = t - am + 1
        if nb >= 4:
            mid = am + ((nb + 1) // 2 if self.mid_ceil else nb // 2)
            t1 = (self.P_trp[mid] - self.P_trp[am]) / (mid - am)
            t2 = (self.P_trp[t + 1] - self.P_trp[mid]) / (t + 1 - mid)
            v1 = (self.P_v[mid] - self.P_v[am]) / (mid - am)
            v2 = (self.P_v[t + 1] - self.P_v[mid]) / (t + 1 - mid)
            m["coil"] = round(t2 / t1, 3) if t1 > 0 else None
            m["dry"] = round(v2 / v1, 3) if v1 > 0 else None
        else:
            m["coil"] = m["dry"] = None
        au = max(s, 0) if self.ud_from_pivot else (min(a + 1, t) if self.ud_skip_first else a)
        up = self.P_up[t + 1] - self.P_up[au]
        dn = self.P_dn[t + 1] - self.P_dn[au]
        if self.ud_avg:
            nu = self.P_nup[t + 1] - self.P_nup[au]
            nd = self.P_ndn[t + 1] - self.P_ndn[au]
            m["ud"] = round((up / nu) / (dn / nd), 3) if dn > 0 and nu > 0 and nd > 0 else None
        else:
            m["ud"] = round(up / dn, 3) if dn > 0 else None
        m["net"] = round((up - dn) / (up + dn), 3) if (up + dn) > 0 else None
        m["ext"] = round((self.c[t] / pivot - 1) * 100, 2)
        if not full:
            return m
        # squats, shakeouts, quiet day, contractions
        hh = self.h[a:t + 1]
        sq = np.nonzero(hh > pivot)[0] + a
        m["squatIdx"] = sq.tolist()
        m["squats"] = int(len(sq))
        m["shakeIdx"] = self.shakeouts(a, t)
        m["shakeouts"] = len(m["shakeIdx"])
        if t - a >= 3:
            lo3 = a + 2
            vmin = self.rq_v3.q(lo3, t)
            if math.isfinite(vmin):
                qi = lo3 + int(np.argmin(self.v3[lo3:t + 1]))
                med = float(np.median(self.v[a:t + 1]))
                m["dryDepth"] = round(vmin / med, 2) if med > 0 else None
                m["quietAgo"] = int(t - qi)
        # swings must beat both zigzag_pct and zigzag_atr_mult x the base's average daily range,
        # so a volatile stock's day-to-day noise is not counted as contractions
        thr = max(self.zz, self.zz_atr * (self.P_trpct[t + 1] - self.P_trpct[a]) / max(1, t + 1 - a))
        cons = zigzag_contractions(self.h, self.l, max(s, 0), t, thr)
        m["cons"] = [round(x["depth"], 1) for x in cons]
        m["consIdx"] = [(x["hi"], x["lo"]) for x in cons]
        m["tcount"] = len(cons)
        m["tdecr"] = int(len(cons) >= 2 and all(cons[i]["depth"] < cons[i - 1]["depth"] for i in range(1, len(cons))))
        m["tlast"] = round(cons[-1]["depth"], 1) if cons else None
        return m

    def shakeouts(self, a: int, t: int) -> list[int]:
        """Days that set a new base low, closed back above the old low, and were never closed under."""
        out = []
        if t - a < 2:
            return out
        run_min = self.l[a]
        for d in range(a + 1, t + 1):
            if self.l[d] < run_min:
                if self.c[d] > run_min and self.rq_close_min.q(d, t) >= self.l[d]:
                    out.append(d)
                run_min = self.l[d]
        return out

    def after_breakout(self, s: int, pivot: float, b: int, base_high: float) -> dict:
        """What the price did after a breakout on day b: played-out triggers, peak, failed poke."""
        c, n = self.c, self.n
        last = n - 1
        out = {
            "boClose": round(float(c[b]), 2),
            "boChg": round((c[b] / c[b - 1] - 1) * 100, 2) if b > 0 else None,
            "since": int(last - b),
            "ext": round((c[last] / pivot - 1) * 100, 2),
        }
        seg_h = self.h[b:]
        pk = int(np.argmax(seg_h))
        out["peak"] = round((seg_h[pk] / pivot - 1) * 100, 1)
        out["peakAgo"] = int(last - (b + pk))
        # failed poke: never cleared the base's highest high and closed back inside within N sessions
        end = min(last, b + self.fp_n)
        if end > b:
            cleared = self.rq_high.q(b, end) > base_high
            back = self.rq_close_min.q(b + 1, end) <= pivot
            out["fpoke"] = int((not cleared) and back)
        else:
            out["fpoke"] = 0
        cseg = c[b:]
        po = {}
        for k in (3, 5, 8, 10, 15):
            idx = np.nonzero(cseg < pivot * (1 - k / 100))[0]
            po[f"d{k}"] = [int(idx[0]), round(float(cseg[idx[0]]), 2)] if len(idx) else None
        for g in (20, 25, 30, 50):
            idx = np.nonzero(cseg >= pivot * (1 + g / 100))[0]
            po[f"g{g}"] = [int(idx[0]), round(float(cseg[idx[0]]), 2)] if len(idx) else None
        for name in ("sma10", "sma20", "sma50"):
            ma = self.arr.get(name)
            if ma is None:
                continue
            mseg = ma[b:]
            above = cseg > mseg
            armed = np.maximum.accumulate(above)
            below = (cseg < mseg) & np.r_[False, armed[:-1]]
            idx = np.nonzero(below)[0]
            po[f"m{name[3:]}"] = [int(idx[0]), round(float(cseg[idx[0]]), 2)] if len(idx) else None
        atr = self.arr.get("atr14")
        if atr is not None:
            hc = np.maximum.accumulate(cseg)
            for mult in (2.0, 2.5, 3.0):
                idx = np.nonzero(cseg < hc - mult * atr[b:])[0]
                po[f"a{mult}"] = [int(idx[0]), round(float(cseg[idx[0]]), 2)] if len(idx) else None
        out["po"] = po
        return out


# ---------------------------------------------------------------------------
# screens
# ---------------------------------------------------------------------------
LABEL_ABBR = {"VCP": "VCP", "Blue sky": "Sky", "Multi-year breakouts": "MYB", "IPO base": "IPO"}


# decimals each measure is shown with on BananaPatterns (rule_rounding: compare what is shown)
SHOWN_DP = {"coil": 2, "dry": 2, "ud": 2, "baseDepth": 2, "rs": 0, "baseWk": 1, "fromHigh": 2, "aboveLow": 2,
            "vs50": 2, "vs200": 2, "vs150": 2, "ext": 1}
RULE_ROUNDING = {"on": False}
MA_DAYS = {"vs50": 50, "vs150": 150, "vs200": 200}


def passes(m: dict, rules: dict) -> bool:
    for k, (lo, hi) in rules.items():
        x = m.get(k)
        if x is None or (isinstance(x, float) and not math.isfinite(x)):
            return False
        if RULE_ROUNDING["on"] and k in SHOWN_DP:
            x = round(float(x) + 1e-12, SHOWN_DP[k])
        if lo is not None and x < lo - 1e-9:
            return False
        if hi is not None and x > hi + 1e-9:
            return False
    return True


def screen_pass(m: dict, scfg: dict, cfg: dict) -> bool:
    RULE_ROUNDING["on"] = bool(cfg.get("screens_round_as_shown", False))
    """Liquidity floor + history floor + the screen's own rules."""
    if not m.get("liquid"):
        return False
    if not scfg.get("ignore_history_floor") and (m.get("listedSess") or 0) < cfg["universe"]["min_history_days"]:
        return False
    # a rule on a moving average needs that many days of trading: no 50-day average before day 50
    if cfg.get("ma_rules_need_full_days"):
        if any(k in scfg["rules"] and (m.get("listedSess") or 0) < d for k, d in MA_DAYS.items()):
            return False
    return passes(m, scfg["rules"])


def types_of(m: dict, cfg: dict) -> list[str]:
    out = []
    for name, abbr in LABEL_ABBR.items():
        sc = cfg["screens"].get(name)
        if sc and screen_pass(m, sc, cfg):
            out.append(abbr)
    return out


def base_label(types: list[str], num: int | None, wk: float) -> str:
    parts = []
    if types:
        parts.append("+".join(types))
    if num:
        parts.append(f"B{num}")
    parts.append(f"{int(round(wk))}w")
    return " · ".join(parts)


# ---------------------------------------------------------------------------
# full per-stock analysis for the daily scan
# ---------------------------------------------------------------------------
def analyze(arr: dict, cfg: dict, stock_at, pre_ath=None, window: int | None = None) -> dict:
    """Analyse one stock. `stock_at(t)` returns the stock-level measures for day t
    (rs, vs50, vs200, fromHigh, aboveLow, mcap, turn, liquid, listedSess, listedWk, tt, vol1050...).

    Returns forming bases, breakout episodes, chart bases and chart marks."""
    eng = Engine(arr, cfg, pre_ath)
    n = eng.n
    if n < 30:                                    # too young for a base: only its candles are shown
        return {"engine": eng, "walk": SimpleNamespace(breakouts=[], crosses=[]), "forming": [], "episodes": [],
                "chart": [], "marks": {}, "w0": max(0, n - int(window or cfg["bases"].get("history_sessions", 520))), "n": n}
    w = eng.walk(record_crosses=True)
    last = n - 1
    window = window or int(cfg["bases"].get("history_sessions", 520))
    w0 = max(0, n - window)

    # which breakouts are counted: those of the last 12 months (as BananaPatterns' base tables), or
    # those since the last close under the 200-day SMA
    sma200 = arr.get("sma200")
    reset = -10 ** 9
    if str(cfg["bases"].get("count_reset", "sma200")) == "12m":
        reset = int(np.searchsorted(eng.dates.values, np.datetime64(eng.dates[-1] - pd.DateOffset(years=1)))) - 1
    elif sma200 is not None:
        under = (arr["c"] < sma200) & np.isfinite(sma200)
        k = max(1, int(cfg["bases"].get("count_reset_closes", 1)))   # consecutive closes under it needed
        if k > 1:
            run = np.convolve(under.astype(int), np.ones(k, dtype=int), "full")[:len(under)] >= k
            under = run
        below = np.nonzero(under)[0]
        if len(below):
            reset = int(below[-1])

    # ---- every breakout from a real peak, judged the day before it broke out
    memo: dict = {}

    def judge(s, p, b, lvl, over, full):
        key = (s, b, full)
        if key not in memo:
            m = eng.metrics(s, p, b - 1, full=full)
            m.update(level=lvl, overhead=round((over / p - 1) * 100, 2) if over else 0.0)
            sm = stock_at(b - 1)
            memo[key] = (m, sm, types_of({**sm, **m}, cfg))
        return memo[key]

    # (a breakout whose outer base broke down is hidden here, not in the walk: a backtest must keep such losers)
    peak_bo = [x for x in w.breakouts if eng.is_peak(x[0]) and (x[0], x[2]) not in w.orphans]
    # ---- numbering (B1, B2 ...): every counted base that broke out (see `reset` above), by breakout
    # day, lower pivot first; then the open bases, outer first.
    counted = sorted([x for x in peak_bo if x[2] > reset], key=lambda x: (x[2], x[1]))
    num_of: dict[tuple, int] = {(x[0], x[2]): i for i, x in enumerate(counted, 1)}
    nxt = len(counted) + 1

    # ---- forming bases (judged today)
    # min_sess counts to the breakout day, and a breakout is judged on the day before: a base it can already
    # break out of tomorrow (exactly 2 weeks old) is on the forming list today, as on BananaPatterns
    forming_raw = [(s, p, k + 1, (w.stack[k - 1][1] if k > 0 else None))
                   for k, (s, p) in enumerate(w.stack) if (last - s) >= eng.min_sess - 1 and eng.is_peak(s)]
    forming = []
    sm_now = stock_at(last)
    for s, p, lvl, over in forming_raw:
        m = eng.metrics(s, p, last)
        m.update(level=lvl, overhead=round((over / p - 1) * 100, 2) if over else 0.0)
        m["nested"] = sum(1 for (s2, p2, l2, o2) in forming_raw if l2 > lvl)
        types = types_of({**sm_now, **m}, cfg)
        # this base's last failed poke: [day it closed over the lid, that lid, day it closed back under it]
        fp = max((x for x in w.fpokes if x[1] == s), default=None)
        back = next((i for i in range(fp[0] + 1, n) if eng.c[i] < fp[2]), None) if fp else None
        m["fp"] = None if back is None else [eng.dates[fp[0]].strftime("%Y-%m-%d"), round(float(fp[2]), 2),
                                             eng.dates[back].strftime("%Y-%m-%d")]
        num, nxt = nxt, nxt + 1
        forming.append({
            "s": s, "start": eng.start_date(s).strftime("%Y-%m-%d"), "num": num, "types": types,
            "label": base_label(types, num, m["baseWk"]), "m": m,
        })

    # ---- breakout episodes inside the window
    episodes = []
    for x in peak_bo:
        s, p, b, lvl, over = x
        if b < w0:
            continue
        m, sm, types = judge(*x, full=True)
        num = num_of.get((s, b))
        info = eng.after_breakout(s, p, b, m["high"])
        med = np.median(eng.v[max(0, b - 20):b]) if b >= 5 else 0
        info["boVolX"] = round(float(eng.v[b] / med), 2) if med > 0 else None
        episodes.append({
            "s": s, "b": b, "start": eng.start_date(s).strftime("%Y-%m-%d"),
            "bo": eng.dates[b].strftime("%Y-%m-%d"), "pivot": round(p, 2), "num": num, "types": types,
            "label": base_label(types, num, (b - s) / 5), "m": m, "sm": sm, **info,
        })

    # ---- chart bases & marks inside the window
    chart = []
    for e in episodes:
        chart.append({"a": max(e["s"], w0) - w0, "b": e["b"] - w0, "p": e["pivot"], "lo": round(e["m"]["low"], 2),
                      "lab": e["label"], "lvl": e["m"]["level"], "num": e["num"], "types": e["types"],
                      "clip": int(e["s"] < w0)})
    for f in forming:
        chart.append({"a": max(f["s"], w0) - w0, "b": last - w0, "p": round(f["m"]["pivot"], 2),
                      "lo": round(f["m"]["low"], 2), "lab": f["label"], "lvl": f["m"]["level"], "num": f["num"],
                      "types": f["types"], "forming": 1, "clip": int(f["s"] < w0)})
    squats = sorted({d for (d, s, p, lvl, over, above) in w.crosses
                      if not above and d >= w0 and eng.is_peak(s)})
    fpokes = sorted({d for (d, s, p) in w.fpokes if d >= w0 and eng.is_peak(s)})
    shake = set()
    for f in forming:
        shake.update(i for i in f["m"].get("shakeIdx", []) if i >= w0)
    for e in episodes:
        shake.update(i for i in e["m"].get("shakeIdx", []) if i >= w0)
    marks = {
        "sq": [d - w0 for d in squats],
        "fp": [d - w0 for d in fpokes],
        "so": sorted(d - w0 for d in shake),
    }
    return {"engine": eng, "walk": w, "forming": forming, "episodes": episodes, "chart": chart,
            "marks": marks, "w0": w0, "n": n, "reset": reset}


def hv_marks(v: np.ndarray, q: int = 63, y: int = 252) -> dict[int, str]:
    """Highest volume in a quarter / year / ever -> {bar index: 'HVQ' | 'HVY' | 'HVE'}."""
    out: dict[int, str] = {}
    s = pd.Series(v)
    mq = s.rolling(q, min_periods=q).max()
    my = s.rolling(y, min_periods=y).max()
    me = s.cummax()
    for i in range(len(v)):
        if v[i] <= 0:
            continue
        if i >= y and v[i] >= me.iloc[i]:
            out[i] = "HVE"
        elif i >= y and v[i] >= my.iloc[i]:
            out[i] = "HVY"
        elif i >= q and v[i] >= mq.iloc[i]:
            out[i] = "HVQ"
    return out
