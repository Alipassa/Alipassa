"""Backtester honesto de scalpers intraday para WIN (mini índice B3).

Princípios (para não se enganar):
- Execução só na ABERTURA da barra seguinte ao sinal (sem olhar o fechamento do futuro).
- Stop e alvo tocados na mesma barra → conta o STOP (pior caso).
- Custos por operação: atrito em pontos (spread + slippage, ida e volta) + R$ por contrato (corretagem/emolumentos).
- Zeragem obrigatória no fim do pregão; nada abre na última meia hora.
- Seleção de parâmetros SÓ no treino (primeiros 60 % dos pregões); o teste (últimos 40 %) é visto uma única vez.

Somente biblioteca padrão.
"""
from __future__ import annotations

import csv
import itertools
import math
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

POINT_VALUE = 0.20   # R$ por ponto por contrato (WIN)
TICK = 5.0


@dataclass(frozen=True)
class Bar:
    t: datetime
    o: float
    h: float
    l: float
    c: float


@dataclass
class Costs:
    friction_pts: float = 10.0    # spread + slippage, ida e volta (2 ticks)
    brl_per_contract: float = 0.50  # corretagem + emolumentos + registro, ida e volta

    def pts(self) -> float:
        return self.friction_pts + self.brl_per_contract / POINT_VALUE


@dataclass
class Trade:
    day: str
    side: int          # +1 compra, −1 venda
    entry: float
    exit: float
    risk_pts: float
    reason: str
    market_sides: int = 2   # lados executados a mercado (pagam meio atrito cada); ordem limitada = 0

    def gross_pts(self) -> float:
        return (self.exit - self.entry) * self.side

    def net_pts(self, costs: Costs) -> float:
        return self.gross_pts() - costs.friction_pts / 2 * self.market_sides - costs.brl_per_contract / POINT_VALUE


def load_csv(path: str | Path, start: str | None = None, end: str | None = None) -> list[Bar]:
    """start/end "HH:MM" (opcional) recortam a sessão: com o WIN exportado do MT5 (abre às 9h) use
    start="10:00", end="17:00" para casar com a janela padrão do EA (VWAP ancorada em InpInicio)."""
    lo = datetime.strptime(start, "%H:%M").time() if start else None
    hi = datetime.strptime(end, "%H:%M").time() if end else None
    out = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            if not (r.get("time_brt") or "").strip():
                continue                      # linha em branco (p.ex. fim de arquivo do Windows)
            t = datetime.strptime(r["time_brt"].strip()[:16].replace(".", "-"), "%Y-%m-%d %H:%M")
            if (lo and t.time() < lo) or (hi and t.time() >= hi):
                continue
            out.append(Bar(t, float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"])))
    return out


def by_day(bars: Iterable[Bar]) -> list[list[Bar]]:
    days: dict = {}
    for b in bars:
        days.setdefault(b.t.date(), []).append(b)
    return [days[k] for k in sorted(days)]


def rnd_tick(x: float) -> float:
    return max(TICK, round(x / TICK) * TICK)


# --------------------------------------------------------------------------- indicadores (sem look-ahead)

def ema_series(vals: list[float], n: int) -> list[float]:
    k, out, e = 2 / (n + 1), [], None
    for v in vals:
        e = v if e is None else e + k * (v - e)
        out.append(e)
    return out


def atr_series(bars: list[Bar], n: int = 14) -> list[float]:
    out, a, prev = [], None, None
    for b in bars:
        tr = b.h - b.l if prev is None else max(b.h - b.l, abs(b.h - prev), abs(b.l - prev))
        a = tr if a is None else a + (tr - a) / n
        out.append(a)
        prev = b.c
    return out


def vwap_series(day: list[Bar]) -> list[float]:
    """Índice à vista não tem volume no Yahoo: VWAP aproximada pela média do preço típico (TWAP)."""
    out, s = [], 0.0
    for i, b in enumerate(day, 1):
        s += (b.h + b.l + b.c) / 3
        out.append(s / i)
    return out


# --------------------------------------------------------------------------- motor de simulação

Signal = tuple[int, float, float]   # (lado, distância do stop em pts, alvo em R)
Strategy = Callable[[list[Bar], int, dict], "Signal | None"]


def simulate_day(day: list[Bar], strat: Strategy, p: dict, atr_carry: list[float]) -> list[Trade]:
    """Uma posição por vez; sinal na barra i → entrada na abertura de i+1."""
    trades: list[Trade] = []
    max_trades = p.get("max_trades", 4)
    daily_stop_r = p.get("daily_stop_r", -2.0)
    time_exit = p.get("time_exit", 6)
    last_entry_idx = len(day) - p.get("no_entry_last", 6)
    ctx = {"atr": atr_carry, "vwap": vwap_series(day), "ema_fast": ema_series([b.c for b in day], p.get("ema_f", 9)),
           "ema_slow": ema_series([b.c for b in day], p.get("ema_s", 21))}
    sided = p.get("cost_model") == "sides"       # custo por lado: alvo (TP) e entrada limitada não pagam atrito
    limit_entry = p.get("entry") == "limit"
    vwap_target = p.get("tgt_mode") == "vwap"
    skip_min = p.get("skip_min", 0)
    be_at_r = p.get("be_at_r", 0.0)              # move o stop para a entrada quando o lucro atinge be_at_r × risco
    loss_brl = p.get("daily_loss_brl", 0.0)       # trava do modo REAL (0 = desligada)
    lots = p.get("lots", 1.0)
    pos = None
    day_r = 0.0
    day_brl = 0.0
    i = 0
    while i < len(day):
        b = day[i]
        if pos is not None:
            side, entry, stop, target, risk, opened, entry_mkt = pos
            hit_stop = (b.l <= stop) if side > 0 else (b.h >= stop)
            hit_tgt = (b.h >= target) if side > 0 else (b.l <= target)
            if limit_entry and i == opened:
                hit_tgt = False        # na barra do preenchimento a ordem dos eventos é desconhecida: sem alvo
            px, why = None, ""
            if hit_stop:                                   # pior caso primeiro
                px = stop if (side > 0 and b.o > stop) or (side < 0 and b.o < stop) else b.o
                why = "stop"
            elif hit_tgt:
                px, why = target, "alvo"
            elif i - opened >= time_exit or i == len(day) - 1:
                px, why = b.c, "tempo" if i < len(day) - 1 else "fim"
            if px is None and be_at_r > 0:
                # avaliado só no FIM da barra: o stop novo vale a partir da próxima (sem olhar ordem intrabarra)
                fav = (b.h - entry) if side > 0 else (entry - b.l)
                if fav >= be_at_r * risk and (stop - entry) * side < 0:
                    pos = (side, entry, entry, target, risk, opened, entry_mkt)
            if px is not None:
                sides = 2 if not sided else entry_mkt + (0 if why == "alvo" else 1)
                t = Trade(str(b.t.date()), side, entry, px, risk, why, sides)
                trades.append(t)
                day_r += t.gross_pts() / risk
                day_brl += t.gross_pts() * POINT_VALUE * lots
                pos = None
        if pos is None and i + 1 < len(day) and i + 1 < last_entry_idx and len(trades) < max_trades and day_r > daily_stop_r \
                and not (loss_brl > 0 and day_brl <= -loss_brl):
            too_early = skip_min and (b.t - day[0].t).total_seconds() < skip_min * 60
            sig = None if too_early else strat(day, i, {**p, **ctx})
            if sig:
                side, stop_pts, tgt_r = sig
                stop_pts = rnd_tick(stop_pts)
                if loss_brl > 0 and day_brl - stop_pts * POINT_VALUE * lots < -loss_brl:
                    i += 1               # o stop desta operação estouraria o limite do dia: não entra
                    continue
                nb = day[i + 1]
                if limit_entry:   # limitada no fechamento do sinal; só conta se o preço ATRAVESSAR 1 tick
                    entry = round(b.c / TICK) * TICK
                    filled = (nb.l <= entry - TICK) if side > 0 else (nb.h >= entry + TICK)
                    if not filled:
                        i += 1
                        continue
                    if (side > 0 and nb.o < entry) or (side < 0 and nb.o > entry):
                        entry = nb.o          # abriu além do limite: executa na abertura (melhor preço)
                    entry_mkt = 0
                else:
                    entry, entry_mkt = nb.o, 1
                if vwap_target:
                    target = round(ctx["vwap"][i] / TICK) * TICK
                    if (target - entry) * side < TICK:
                        i += 1
                        continue
                else:
                    target = entry + side * rnd_tick(stop_pts * tgt_r)
                pos = (side, entry, entry - side * stop_pts, target, stop_pts, i + 1, entry_mkt)
                i += 1
                continue      # a barra de entrada ainda é avaliada para stop/alvo
        i += 1
    return trades


def run(days: list[list[Bar]], strat: Strategy, p: dict) -> list[Trade]:
    out: list[Trade] = []
    flat = [b for d in days for b in d]
    atr = atr_series(flat, p.get("atr_n", 14))
    k = 0
    for d in days:
        out += simulate_day(d, strat, p, atr[k:k + len(d)])
        k += len(d)
    return out


# --------------------------------------------------------------------------- estratégias scalper

def s_orb(day, i, p):
    """Rompimento da faixa de abertura (n barras): compra acima da máxima / vende abaixo da mínima."""
    n = p["or_bars"]
    if i < n or i > n + p.get("or_window", 12):
        return None
    hi = max(b.h for b in day[:n]); lo = min(b.l for b in day[:n])
    prev_c = day[i - 1].c if i > n else day[n - 1].c
    stop = max(p["stop_atr"] * p["atr"][i], 50)
    if day[i].c > hi and prev_c <= hi:
        return (1, stop, p["tgt_r"])
    if day[i].c < lo and prev_c >= lo:
        return (-1, stop, p["tgt_r"])
    return None


def s_vwap_revert(day, i, p):
    """Afastou k×ATR da VWAP da sessão e a barra virou → aposta na volta."""
    if i < p.get("warm", 6):
        return None
    a, v, b, pb = p["atr"][i], p["vwap"][i], day[i], day[i - 1]
    stop = max(p["stop_atr"] * a, 50)
    if b.c > v + p["dev"] * a and b.c < pb.c:
        return (-1, stop, p["tgt_r"])
    if b.c < v - p["dev"] * a and b.c > pb.c:
        return (1, stop, p["tgt_r"])
    return None


def s_vwap_revert_trend(day, i, p):
    """Reversão à VWAP com filtro pela direção do dia (fechamento atual × abertura do dia).
    p["trend_filter"] = "a_favor" (só opera na direção do dia) ou "contra" (só contra)."""
    sig = s_vwap_revert(day, i, p)
    if not sig:
        return None
    move = day[i].c - day[0].o
    want = 1 if p.get("trend_filter") == "a_favor" else -1
    return sig if sig[0] * move * want > 0 else None


# Variantes pré-declaradas (hipóteses fixadas ANTES de ver o resultado; ver SCALPER.md §7)
VARIANTS: dict[str, tuple[Strategy, dict]] = {
    "sem_filtro":        (s_vwap_revert, {"cost_model": "sides"}),            # EA até a v1.20
    "alvo_vwap":         (s_vwap_revert, {"cost_model": "sides", "tgt_mode": "vwap"}),
    "entrada_limitada":  (s_vwap_revert, {"cost_model": "sides", "entry": "limit"}),
    "sem_30min":         (s_vwap_revert, {"cost_model": "sides", "skip_min": 30}),
    "a_favor_do_dia":    (s_vwap_revert_trend, {"cost_model": "sides", "trend_filter": "a_favor"}),
    "contra_o_dia":      (s_vwap_revert_trend, {"cost_model": "sides", "trend_filter": "contra"}),   # padrão do EA v1.30 (pós-hoc)
}


def s_ema_pullback(day, i, p):
    """Tendência (EMA rápida × lenta e inclinação) + recuo até a EMA rápida que fecha a favor."""
    if i < p.get("ema_s", 21) // 2:
        return None
    ef, es, a, b = p["ema_fast"], p["ema_slow"], p["atr"][i], day[i]
    stop = max(p["stop_atr"] * a, 50)
    up = ef[i] > es[i] and es[i] > es[i - 3]
    dn = ef[i] < es[i] and es[i] < es[i - 3]
    if up and b.l <= ef[i] and b.c > ef[i] and b.c > b.o:
        return (1, stop, p["tgt_r"])
    if dn and b.h >= ef[i] and b.c < ef[i] and b.c < b.o:
        return (-1, stop, p["tgt_r"])
    return None


def s_donchian(day, i, p):
    """Rompimento da máxima/mínima das últimas n barras do dia (momentum)."""
    n = p["n"]
    if i < n:
        return None
    hi = max(b.h for b in day[i - n:i]); lo = min(b.l for b in day[i - n:i])
    stop = max(p["stop_atr"] * p["atr"][i], 50)
    if day[i].c > hi:
        return (1, stop, p["tgt_r"])
    if day[i].c < lo:
        return (-1, stop, p["tgt_r"])
    return None


def s_exhaustion(day, i, p):
    """Barra de exaustão (range > k×ATR) → aposta na correção."""
    if i < 3:
        return None
    b, a = day[i], p["atr"][i - 1]
    if b.h - b.l < p["k"] * a:
        return None
    stop = max(p["stop_atr"] * a, 50)
    return (-1 if b.c > b.o else 1, stop, p["tgt_r"])


STRATEGIES: dict[str, tuple[Strategy, dict]] = {
    "orb": (s_orb, {"or_bars": [3, 6], "stop_atr": [1.0, 1.5, 2.0], "tgt_r": [1.0, 1.5, 2.0], "time_exit": [6, 12]}),
    "vwap_revert": (s_vwap_revert, {"dev": [1.5, 2.5, 3.5], "stop_atr": [1.0, 1.5], "tgt_r": [0.75, 1.0, 1.5], "time_exit": [3, 6]}),
    "ema_pullback": (s_ema_pullback, {"ema_f": [9], "ema_s": [21, 34], "stop_atr": [1.0, 1.5], "tgt_r": [1.0, 1.5, 2.0], "time_exit": [6, 12]}),
    "donchian": (s_donchian, {"n": [6, 12, 24], "stop_atr": [1.0, 1.5], "tgt_r": [1.0, 1.5, 2.0], "time_exit": [6, 12]}),
    "exhaustion": (s_exhaustion, {"k": [2.0, 2.5, 3.0], "stop_atr": [1.0, 1.5], "tgt_r": [0.75, 1.0, 1.5], "time_exit": [3, 6]}),
}


def grid(space: dict) -> list[dict]:
    keys = list(space)
    return [dict(zip(keys, v)) for v in itertools.product(*(space[k] for k in keys))]


# --------------------------------------------------------------------------- métricas

@dataclass
class Stats:
    n: int = 0
    days: int = 0
    win: float = 0.0
    exp_pts: float = 0.0
    exp_r: float = 0.0
    total_brl: float = 0.0
    pf: float = float("nan")
    max_dd_brl: float = 0.0
    t_stat: float = 0.0
    by_reason: dict = field(default_factory=dict)

    def line(self) -> str:
        pf = "∞" if self.pf == float("inf") else f"{self.pf:.2f}"
        return (f"n={self.n:<4} acerto={self.win:4.0%} E={self.exp_pts:+7.1f} pts ({self.exp_r:+.3f}R) "
                f"PF={pf:<5} total=R$ {self.total_brl:+9.2f}/contrato DD=R$ {self.max_dd_brl:8.2f} t={self.t_stat:+.2f}")


def stats(trades: list[Trade], costs: Costs) -> Stats:
    s = Stats(n=len(trades))
    if not trades:
        return s
    net = [t.net_pts(costs) for t in trades]
    s.days = len({t.day for t in trades})
    s.win = sum(x > 0 for x in net) / len(net)
    s.exp_pts = sum(net) / len(net)
    s.exp_r = sum(x / t.risk_pts for x, t in zip(net, trades)) / len(net)
    s.total_brl = sum(net) * POINT_VALUE
    g, l = sum(x for x in net if x > 0), -sum(x for x in net if x <= 0)
    s.pf = g / l if l > 0 else float("inf")
    eq = pk = 0.0
    for x in net:
        eq += x * POINT_VALUE
        pk = max(pk, eq)
        s.max_dd_brl = max(s.max_dd_brl, pk - eq)
    if len(net) > 1:
        sd = math.sqrt(sum((x - s.exp_pts) ** 2 for x in net) / (len(net) - 1))
        s.t_stat = s.exp_pts / (sd / math.sqrt(len(net))) if sd > 0 else 0.0
    for t in trades:
        s.by_reason[t.reason] = s.by_reason.get(t.reason, 0) + 1
    return s
