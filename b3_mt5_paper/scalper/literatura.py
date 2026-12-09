"""Estratégias intradiárias PUBLICADAS, com as regras dos artigos e SEM ajuste de parâmetros.

Como nada aqui foi escolhido olhando os nossos dados, o resultado é um teste fora da amostra legítimo.

A) Market Intraday Momentum — Gao, Han, Li & Zhou, Journal of Financial Economics 129(2), 2018.
   Sinal = retorno do fechamento anterior até o fim do 1º intervalo do dia; posição = sinal desse retorno,
   mantida só no ÚLTIMO intervalo do pregão. (Artigo: meias horas; aqui: barras de 1 h ou 30 min.)

B) Noise Area / "Beat the Market" — Zarattini, Aziz & Barbon, SFI Research Paper 24-97, 2024.
   σ_k = média, nos 14 pregões anteriores, de |preço no checkpoint k / abertura − 1|.
   Banda superior = max(abertura, fech. anterior) × (1 + σ_k); inferior = min(abertura, fech. anterior) × (1 − σ_k).
   Em cada checkpoint: acima da banda → comprado; abaixo → vendido. Stop móvel: comprado sai se preço < max(banda sup.,
   VWAP); vendido sai se preço > min(banda inf., VWAP). Zera no fechamento. (Artigo: checkpoints de 30 min; tamanho
   por volatilidade — aqui 1 contrato fixo para medir a vantagem por operação.)

Somente biblioteca padrão.
"""
from __future__ import annotations

import csv
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "dados_teste"


@dataclass(frozen=True)
class B:
    t: datetime
    o: float
    h: float
    l: float
    c: float


def load_days(path: Path) -> list[list[B]]:
    """Pregões completos, com barras no minuto predominante (descarta barras parciais tipo 10:43) e o último dia."""
    rows = []
    with open(path, newline="") as fh:
        rd = csv.reader(fh)
        next(rd)
        for r in rd:
            rows.append(B(datetime.strptime(r[0], "%Y-%m-%d %H:%M"), *map(float, r[1:5])))
    minutes = defaultdict(int)
    for b in rows:
        minutes[b.t.minute] += 1
    step_ok = {m for m, n in minutes.items() if n > len(rows) * 0.05}
    days: dict = defaultdict(list)
    for b in rows:
        if b.t.minute in step_ok:
            days[b.t.date()].append(b)
    out = [days[k] for k in sorted(days)][:-1]                 # último dia pode estar incompleto
    if not out:
        return out
    n_mode = max(set(len(d) for d in out), key=[len(d) for d in out].count)
    return [d for d in out if len(d) >= n_mode - 1]          # descarta pregões encurtados (feriado, falha)


@dataclass
class Result:
    rets: list[float]          # retorno líquido por operação (fração)
    days: list                 # data de cada operação
    n_days: int

    def summary(self, scale: float = 1e4) -> str:
        n = len(self.rets)
        if n < 2:
            return f"n={n}"
        m = sum(self.rets) / n
        sd = math.sqrt(sum((x - m) ** 2 for x in self.rets) / (n - 1))
        t = m / (sd / math.sqrt(n)) if sd else 0.0
        win = sum(x > 0 for x in self.rets) / n
        tot = sum(self.rets)
        return (f"n={n:<4} acerto={win:4.0%} média={m * scale:+6.2f} bp/op  t={t:+5.2f}  "
                f"soma={tot * 100:+7.2f}%  em {self.n_days} pregões")

    def t_stat(self) -> float:
        n = len(self.rets)
        m = sum(self.rets) / n
        sd = math.sqrt(sum((x - m) ** 2 for x in self.rets) / (n - 1))
        return m / (sd / math.sqrt(n)) if sd else 0.0

    def by_year(self) -> dict:
        y: dict = defaultdict(list)
        for d, r in zip(self.days, self.rets):
            y[d.year].append(r)
        return {k: (len(v), sum(v) / len(v) * 1e4, sum(v) * 100) for k, v in sorted(y.items())}


def intraday_momentum(days: list[list[B]], cost: float) -> Result:
    """Gao et al. (2018): sinal do 1º intervalo (desde o fechamento anterior) → posição no último intervalo."""
    rets, ds = [], []
    for prev, d in zip(days, days[1:]):
        r1 = d[0].c / prev[-1].c - 1
        if r1 == 0:
            continue
        last = d[-1]
        side = 1 if r1 > 0 else -1
        rets.append(side * (last.c / last.o - 1) - cost)
        ds.append(d[0].t.date())
    return Result(rets, ds, len(days) - 1)


def last_interval_drift(days: list[list[B]], cost: float) -> Result:
    """Controle: comprar SEMPRE o último intervalo (mede o drift, para não confundir com momentum)."""
    rets = [d[-1].c / d[-1].o - 1 - cost for d in days[1:]]
    return Result(rets, [d[0].t.date() for d in days[1:]], len(days) - 1)


def noise_area(days: list[list[B]], cost: float, lookback: int = 14, intrabar_stop: bool = False) -> Result:
    """Zarattini, Aziz & Barbon (2024): rompimento da 'área de ruído' com stop móvel em max/min(banda, VWAP).
    Decisão e execução no fechamento de cada barra (checkpoint); custo cobrado por operação (ida e volta).
    intrabar_stop=True reproduz o EA: o stop móvel fica no servidor e executa DENTRO da barra seguinte."""
    n = min(len(d) for d in days)
    moves: list[list[float]] = []      # |c_k / open − 1| por pregão e checkpoint
    rets, ds = [], []
    for idx, d in enumerate(days):
        o = d[0].o
        mv = [abs(b.c / o - 1) for b in d[:n]]
        if idx >= lookback and idx >= 1:
            sig = [sum(moves[j][k] for j in range(idx - lookback, idx)) / lookback for k in range(n)]
            pc = days[idx - 1][-1].c
            up_ref, dn_ref = max(o, pc), min(o, pc)
            pos, entry, srv_stop = 0, 0.0, 0.0
            num = 0.0
            for k, b in enumerate(d):
                num += (b.h + b.l + b.c) / 3
                vwap = num / (k + 1)
                kk = min(k, n - 1)
                ub, lb = up_ref * (1 + sig[kk]), dn_ref * (1 - sig[kk])
                px = b.c
                last = k == len(d) - 1
                if pos != 0 and intrabar_stop:
                    hit_i = (b.l <= srv_stop) if pos > 0 else (b.h >= srv_stop)
                    if hit_i:
                        fill = min(b.o, srv_stop) if pos > 0 else max(b.o, srv_stop)   # gap: pior preço
                        rets.append(pos * (fill / entry - 1) - cost)
                        ds.append(b.t.date())
                        pos = 0
                if pos != 0:
                    stop = max(ub, vwap) if pos > 0 else min(lb, vwap)
                    srv_stop = max(srv_stop, stop) if pos > 0 else min(srv_stop, stop)   # só aperta
                    hit = (px < stop) if pos > 0 else (px > stop)
                    if hit or last:
                        rets.append(pos * (px / entry - 1) - cost)
                        ds.append(b.t.date())
                        pos = 0
                if pos == 0 and not last:
                    if px > ub:
                        pos, entry, srv_stop = 1, px, max(ub, vwap)
                    elif px < lb:
                        pos, entry, srv_stop = -1, px, min(lb, vwap)
        moves.append(mv)
    return Result(rets, ds, len(days) - lookback)


def main() -> None:
    # custo por operação (ida+volta), em fração do preço:
    #   WIN: 10 pts de atrito + R$0,50/contrato (= 2,5 pts) ≈ 12,5 pts sobre ~150 mil pts ≈ 0,8 bp
    #   SPY: ~1 bp (spread de 1 centavo em ~US$ 550 + slippage), como nos artigos
    cfg = {"bvsp": 12.5 / 150000, "spy": 1e-4}
    for sym, cost in cfg.items():
        for tf in ("h1", "m30"):
            f = DATA / f"{sym}_{tf}.csv"
            days = load_days(f)
            print(f"\n=== {sym.upper()} {tf}  ({len(days)} pregões, {len(days[0])} barras/dia, custo {cost * 1e4:.2f} bp/op)")
            for name, fn in (("A momentum intradiário (Gao+ 2018)", intraday_momentum),
                             ("  controle: comprar sempre o último intervalo", last_interval_drift),
                             ("B noise area (Zarattini+ 2024)", noise_area)):
                r = fn(days, cost)
                print(f"{name:46s} {r.summary()}")
                if tf == "h1" and not name.startswith("  "):
                    print("      por ano: " + "  ".join(f"{y}: n={n} {m:+.2f}bp soma {s:+.1f}%" for y, (n, m, s) in r.by_year().items()))


if __name__ == "__main__":
    main()
