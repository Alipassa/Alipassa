"""Caça à vantagem no Ibovespa/WIN: HORÁRIO, OUTROS ATIVOS (lead-lag) e NOTÍCIAS (FOMC/Copom).

Protocolo fixado ANTES de ver resultados:
- Alvo: retorno da barra de 1 h do Ibovespa (abertura → fechamento), operável no WIN.
- Preditores só com informação disponível no INÍCIO da barra: o preço de outro ativo só vale depois que a barra
  dele FECHA (fim = início + 1 h, conservador), lido "as-of".
- Treino = 1ª metade dos pregões (escolhe só a DIREÇÃO do sinal); teste = 2ª metade, vista uma vez.
- Muitos testes ao mesmo tempo → só é "vantagem" se t ≥ 2,5 no teste, com o mesmo sinal do treino
  (≈ correção de Bonferroni para ~20 hipóteses).
- Custo por operação: 0,83 bp (12,5 pts de WIN sobre ~150 mil pts).

    python b3_mt5_paper/scalper/vantagem.py
"""
from __future__ import annotations

import bisect
import csv
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "dados_teste"
H1 = DATA / "h1_utc"
BRT = timezone(timedelta(hours=-3))
COST = 12.5 / 150_000
T_MIN = 2.5
ASSETS = {
    "es": "S&P 500 futuro", "ewz": "EWZ (Brasil em NY)", "usdbrl": "dólar/real", "vix": "VIX",
    "wti": "petróleo WTI", "brent": "petróleo Brent", "vale": "Vale ADR", "pbr": "Petrobras ADR",
    "itub": "Itaú ADR", "dxy": "índice dólar", "us10y": "juro 10 anos EUA",
}


def load(name: str) -> list[tuple[int, float, float, float, float]]:
    with open(H1 / f"{name}.csv") as fh:
        rd = csv.reader(fh)
        next(rd)
        return [(int(r[0]), *map(float, r[1:5])) for r in rd]


class AsOf:
    """Fechamento conhecido no instante t: última barra cujo FIM (início + 1 h) ≤ t."""

    def __init__(self, rows):
        self.ends = [r[0] + 3600 for r in rows]
        self.close = [r[4] for r in rows]

    def at(self, t: int, max_age: int = 2 * 3600) -> float | None:
        i = bisect.bisect_right(self.ends, t) - 1
        if i < 0 or t - self.ends[i] > max_age:
            return None
        return self.close[i]


def ret(a: AsOf, t: int) -> float | None:
    p1, p0 = a.at(t), a.at(t - 3600)
    return None if p1 is None or p0 is None or p0 == 0 else p1 / p0 - 1


def tstat(xs: list[float]) -> tuple[float, float]:
    n = len(xs)
    if n < 3:
        return 0.0, 0.0
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    return m, (m / (sd / math.sqrt(n)) if sd else 0.0)


def build_rows() -> tuple[list[dict], list]:
    ibov = load("ibov")
    feats = {k: AsOf(load(k)) for k in ASSETS}
    first_common = max(min(r[0] for r in load(k)) for k in ("es", "usdbrl", "wti"))
    rows = []
    prev_by_day: dict = {}
    for t, o, h, l, c in ibov:
        lt = datetime.fromtimestamp(t, BRT)
        if t < first_common or o <= 0:
            continue
        day = lt.date()
        r = {"t": t, "day": day, "hour": lt.hour, "y": c / o - 1, "px": o}
        for k, a in feats.items():
            r[k] = ret(a, t)
        pb = prev_by_day.get(day)
        r["ibov_prev"] = (pb[4] / pb[1] - 1) if pb else None
        prev_by_day[day] = (t, o, h, l, c)
        rows.append(r)
    days = sorted({r["day"] for r in rows})
    return rows, days


def split(rows, days):
    cut = days[len(days) // 2]
    return [r for r in rows if r["day"] < cut], [r for r in rows if r["day"] >= cut], cut


def evaluate_signal(train, test, key) -> dict:
    tr = [(r[key], r["y"]) for r in train if r.get(key) not in (None, 0)]
    te = [(r[key], r["y"]) for r in test if r.get(key) not in (None, 0)]
    if len(tr) < 30 or len(te) < 30:
        return {}
    gross_tr = [math.copysign(1, f) * y for f, y in tr]
    direction = 1 if sum(gross_tr) > 0 else -1                       # ÚNICA escolha feita no treino
    net_tr = [direction * math.copysign(1, f) * y - COST for f, y in tr]
    net_te = [direction * math.copysign(1, f) * y - COST for f, y in te]
    m_tr, t_tr = tstat(net_tr)
    m_te, t_te = tstat(net_te)
    return {"dir": direction, "n_te": len(net_te), "m_tr": m_tr, "t_tr": t_tr, "m_te": m_te, "t_te": t_te}


def ols(X: list[list[float]], y: list[float]) -> list[float]:
    k = len(X[0])
    A = [[sum(x[i] * x[j] for x in X) for j in range(k)] for i in range(k)]
    b = [sum(x[i] * yy for x, yy in zip(X, y)) for i in range(k)]
    for i in range(k):
        A[i][i] += 1e-12
    for i in range(k):                                                 # eliminação de Gauss
        p = max(range(i, k), key=lambda r: abs(A[r][i]))
        A[i], A[p], b[i], b[p] = A[p], A[i], b[p], b[i]
        for r in range(i + 1, k):
            f = A[r][i] / A[i][i]
            for c in range(i, k):
                A[r][c] -= f * A[i][c]
            b[r] -= f * b[i]
    w = [0.0] * k
    for i in reversed(range(k)):
        w[i] = (b[i] - sum(A[i][c] * w[c] for c in range(i + 1, k))) / A[i][i]
    return w


def combined_model(train, test, keys) -> dict:
    def xy(rows):
        X, Y = [], []
        for r in rows:
            if all(r.get(k) is not None for k in keys):
                X.append([1.0] + [r[k] for k in keys])
                Y.append(r["y"])
        return X, Y
    Xtr, Ytr = xy(train)
    Xte, Yte = xy(test)
    w = ols(Xtr, Ytr)
    pred = lambda x: sum(a * b for a, b in zip(w, x))                  # noqa: E731
    net_te = [math.copysign(1, pred(x)) * y - COST for x, y in zip(Xte, Yte) if pred(x) != 0]
    net_tr = [math.copysign(1, pred(x)) * y - COST for x, y in zip(Xtr, Ytr) if pred(x) != 0]
    return {"w": w, "tr": tstat(net_tr), "te": tstat(net_te), "n_te": len(net_te)}


def events() -> dict[str, set]:
    ev = defaultdict(set)
    with open(DATA / "eventos_politica_monetaria.csv") as fh:
        for r in csv.DictReader(fh):
            d = datetime.strptime(r["data"], "%Y-%m-%d").date()
            if r["evento"] == "FOMC" and d == datetime(2025, 8, 22).date():
                continue                                             # votação por escrito, não é reunião agendada
            ev[r["evento"]].add(d)
    return ev


def news_study(rows, days) -> list[str]:
    out = []
    ev = events()
    by_day = defaultdict(list)
    for r in rows:
        by_day[r["day"]].append(r)
    day_ret = {d: sum(x["y"] for x in rs) for d, rs in by_day.items()}
    # FOMC: anúncio às 14:00 ET = 15:00 ou 16:00 BRT (última barra do Ibovespa).
    # Hipótese: o movimento do S&P na hora do anúncio continua no Ibovespa no DIA SEGUINTE (drift pós-FOMC).
    es = AsOf(load("es"))
    cont = []
    for d in sorted(ev["FOMC"]):
        nxt = [x for x in days if x > d][:1]
        if not nxt or nxt[0] not in day_ret:
            continue
        t_ann = int(datetime(d.year, d.month, d.day, 21, 0, tzinfo=timezone.utc).timestamp())   # ~fim da reação (16 ET)
        p1, p0 = es.at(t_ann, max_age=6 * 3600), es.at(t_ann - 3 * 3600, max_age=6 * 3600)
        if p1 and p0:
            cont.append(math.copysign(1, p1 / p0 - 1) * day_ret[nxt[0]] - COST)
    m, t = tstat(cont)
    out.append(f"FOMC → Ibovespa no dia seguinte, a favor da reação do S&P: n={len(cont)}  média {m * 1e4:+.1f} bp  t={t:+.2f}")
    # Copom: anúncio após o fechamento. Hipótese: o dia seguinte tem direção (abertura→fechamento) explorável?
    cop = []
    for d in sorted(ev["COPOM"]):
        nxt = [x for x in days if x > d][:1]
        if nxt and nxt[0] in day_ret:
            cop.append(day_ret[nxt[0]])
    m, t = tstat(cop)
    out.append(f"Copom → Ibovespa no dia seguinte (direção média): n={len(cop)}  média {m * 1e4:+.1f} bp  t={t:+.2f}")
    # Volatilidade em dia de evento (útil para risco, não para direção)
    norm = [abs(x["y"]) for x in rows if x["day"] not in ev["FOMC"]]
    fomc_last = [abs(x["y"]) for x in rows if x["day"] in ev["FOMC"] and x["hour"] >= 15]
    norm_last = [abs(x["y"]) for x in rows if x["day"] not in ev["FOMC"] and x["hour"] >= 15]
    out.append(f"Volatilidade: |retorno| médio nas 2 últimas horas em dia de FOMC {sum(fomc_last) / max(1, len(fomc_last)) * 1e4:.1f} bp "
               f"× dias normais {sum(norm_last) / max(1, len(norm_last)) * 1e4:.1f} bp (média geral {sum(norm) / len(norm) * 1e4:.1f} bp)")
    return out


def main() -> None:
    rows, days = build_rows()
    train, test, cut = split(rows, days)
    print(f"Ibovespa 1 h: {len(rows)} barras, {len(days)} pregões ({days[0]} a {days[-1]}); treino até {cut}, teste depois.")
    print(f"Custo {COST * 1e4:.2f} bp/op · vantagem só se t_teste ≥ {T_MIN} e mesmo sinal no treino\n")

    print("1) OUTROS ATIVOS — retorno da hora anterior → próxima hora do Ibovespa")
    found = []
    for k, label in list(ASSETS.items()) + [("ibov_prev", "o próprio Ibovespa (hora anterior)")]:
        e = evaluate_signal(train, test, k)
        if not e:
            continue
        ok = e["t_te"] >= T_MIN and e["t_tr"] > 0
        found += [label] if ok else []
        pts = e["m_te"] * 150_000
        print(f"  {label:34s} {'segue' if e['dir'] > 0 else 'inverte'}  treino {e['m_tr'] * 1e4:+5.2f} bp t={e['t_tr']:+5.2f} | "
              f"teste {e['m_te'] * 1e4:+5.2f} bp t={e['t_te']:+5.2f} n={e['n_te']} (≈ {pts:+.1f} pts/op)  {'VANTAGEM' if ok else '—'}")

    print("\n2) MODELO COMBINADO (regressão linear com todos os ativos, treinada só no treino)")
    keys = ["es", "usdbrl", "wti", "dxy", "vix", "ibov_prev"]
    cm = combined_model(train, test, keys)
    (mtr, ttr), (mte, tte) = cm["tr"], cm["te"]
    print(f"  treino {mtr * 1e4:+.2f} bp t={ttr:+.2f} | teste {mte * 1e4:+.2f} bp t={tte:+.2f} n={cm['n_te']}  "
          f"{'VANTAGEM' if tte >= T_MIN and ttr > 0 else '—'}")

    print("\n3) HORÁRIO — direção média de cada hora do pregão (BRT)")
    for h in sorted({r["hour"] for r in rows}):
        tr = [r["y"] for r in train if r["hour"] == h]
        te = [r["y"] for r in test if r["hour"] == h]
        d = 1 if sum(tr) > 0 else -1
        m_tr, t_tr = tstat([d * y - COST for y in tr])
        m_te, t_te = tstat([d * y - COST for y in te])
        ok = t_te >= T_MIN and t_tr > 0
        print(f"  {h:02d}h {'compra' if d > 0 else 'venda '}  treino {m_tr * 1e4:+6.2f} bp t={t_tr:+5.2f} | teste {m_te * 1e4:+6.2f} bp "
              f"t={t_te:+5.2f} n={len(te)}  {'VANTAGEM' if ok else '—'}")
        found += [f"hora {h}h"] if ok else []

    print("\n4) NOTÍCIAS — decisões de juros (FOMC e Copom)")
    for line in news_study(rows, days):
        print("  " + line)

    print("\nRESULTADO:", ("vantagens que passaram: " + ", ".join(found)) if found else
          "nenhuma vantagem passou no critério fora da amostra.")


if __name__ == "__main__":
    main()
