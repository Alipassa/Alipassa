"""Dias parecidos com hoje: os pregões do histórico diário (~7 anos) com a abertura mais parecida com a de hoje, e o que o
mini índice fez depois da abertura nesses dias.

Parecido = mesma "cara" na abertura: tamanho e lado do gap, se abriu fora da faixa de ontem, como foi o pregão de ontem,
a tendência de 20 pregões e se a volatilidade está acima ou abaixo do normal. Só se usa o que já se sabe na abertura.

O método é conferido como os outros: em cada pregão da 2ª metade do histórico, busca os vizinhos só no passado, aposta no
lado da maioria e mede o acerto e o ganho líquido. Se não passar no teste, o painel mostra como CARA OU COROA.
"""

from __future__ import annotations

import math
from typing import Optional

from . import simulate as SIM, stats as st
from .model import bar_date

K = 15
PESOS = (2.0, 1.0, 1.0, 1.0, 0.5)
NOMES = ("gap", "abriu fora da faixa de ontem", "pregão de ontem", "tendência de 20 pregões", "volatilidade")


def _feat(bars: list[tuple], i: int, op: float) -> Optional[tuple]:
    """Características do pregão i conhecidas na abertura `op` (usa só os pregões anteriores)."""
    if i < 130:
        return None
    prev = bars[i - 1]
    rets = [bars[j][4] / bars[j - 1][4] - 1 for j in range(i - 120, i)]
    gaps = [bars[j][1] / bars[j - 1][4] - 1 for j in range(i - 40, i)]
    dsd, dsd20, gsd = st.std(rets) or 1e-9, st.std(rets[-20:]) or 1e-9, st.std(gaps) or 1e-9
    gap = op / prev[4] - 1
    fora = 1.0 if op > prev[2] else -1.0 if op < prev[3] else 0.0
    ontem = (prev[4] / bars[i - 2][4] - 1) / dsd
    mm20 = st.mean([bars[j][4] for j in range(i - 20, i)])
    return (gap / gsd, fora, ontem, (prev[4] / mm20 - 1) / dsd, math.log(dsd20 / dsd))


def build(bars: list[tuple], skip: Optional[set[str]] = None) -> list[dict]:
    rows = []
    for i in range(130, len(bars)):
        d = bar_date(bars[i][0])
        if skip and d in skip:
            continue
        f = _feat(bars, i, bars[i][1])
        if f:
            rows.append({"data": d, "f": f, "oc": bars[i][4] / bars[i][1] - 1, "cc": bars[i][4] / bars[i - 1][4] - 1,
                         "gap": bars[i][1] / bars[i - 1][4] - 1, "pts": bars[i][4] - bars[i][1]})
    return rows


def _scale(rows: list[dict]) -> list[float]:
    return [st.std([r["f"][j] for r in rows]) or 1.0 for j in range(len(PESOS))]


def neighbors(rows: list[dict], f: tuple, k: int = K, sc: Optional[list[float]] = None) -> list[dict]:
    sc = sc or _scale(rows)
    dist = lambda r: math.sqrt(sum(w * ((a - b) / s) ** 2 for w, a, b, s in zip(PESOS, r["f"], f, sc)))  # noqa: E731
    return sorted(rows, key=dist)[:k]


def validate(rows: list[dict], asset: str = "WIN", k: int = K) -> dict:
    """Walk-forward na 2ª metade: vizinhos só no passado, aposta no lado da maioria (fechamento × abertura)."""
    half = len(rows) // 2
    sc = _scale(rows[:half])
    hits = n = hc = nc = 0
    pnl, pnl_c = [], []
    for i in range(half, len(rows)):
        nb = neighbors(rows[:i], rows[i]["f"], k, sc)
        up = sum(1 for r in nb if r["oc"] > 0)
        if up * 2 == len(nb) or rows[i]["oc"] == 0:
            continue
        side = 1 if up * 2 > len(nb) else -1
        ok = side * rows[i]["oc"] > 0
        n += 1
        hits += ok
        g = side * rows[i]["pts"] * SIM.POINT[asset] - SIM.cost(asset)
        pnl.append(g)
        if max(up, len(nb) - up) >= round(0.7 * len(nb)):        # maioria clara (≥ 70 % dos vizinhos)
            nc += 1
            hc += ok
            pnl_c.append(g)
    return {"n": n, "acerto": hits / n if n else None, "liq": st.mean(pnl) if pnl else None,
            "n_consenso": nc, "acerto_consenso": hc / nc if nc else None, "liq_consenso": st.mean(pnl_c) if pnl_c else None}


def today(bars: list[tuple], op: float, rows: list[dict], valid: dict, hipotetico: bool = False) -> Optional[dict]:
    """Vizinhos da abertura `op` (a de hoje, ou a esperada pelo exterior antes do pregão)."""
    i = len(bars) if hipotetico else len(bars) - 1
    f = _feat(bars + [(bars[-1][0] + 86400, op, op, op, op, 0)] if hipotetico else bars, i, op)
    if not f or len(rows) < 200:
        return None
    nb = neighbors(rows, f)
    up = sum(1 for r in nb if r["oc"] > 0)
    acc = valid.get("acerto_consenso") if max(up, len(nb) - up) >= round(0.7 * len(nb)) else valid.get("acerto")
    return {"n": len(nb), "acima_abertura": up, "p_alta": up / len(nb), "media_oc_pct": st.mean([r["oc"] for r in nb]) * 100,
            "acima_anterior": sum(1 for r in nb if r["cc"] > 0), "media_cc_pct": st.mean([r["cc"] for r in nb]) * 100,
            "hipotetico": hipotetico, "gap_pct": (op / bars[-1 if hipotetico else -2][4] - 1) * 100,
            "hoje": dict(zip(NOMES, [round(x, 2) for x in f])),
            "lista": [{"data": r["data"], "gap_pct": r["gap"] * 100, "oc_pct": r["oc"] * 100, "cc_pct": r["cc"] * 100} for r in nb[:10]],
            "valid": valid, "oos_acerto": acc, "anos": round(len(rows) / 250, 1)}
