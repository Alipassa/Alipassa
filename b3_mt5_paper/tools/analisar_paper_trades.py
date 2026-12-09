#!/usr/bin/env python3
"""Resultado LÍQUIDO dos negócios PAPER (B3AI_PAPER_TRADES.csv).

Desconta custos por contrato (corretagem + emolumentos + registro, ida e volta),
slippage por lado e mostra se a amostra já permite alguma conclusão.

Uso típico (WIN, mini índice: R$ 0,20 por ponto por contrato):
    python analisar_paper_trades.py B3AI_PAPER_TRADES.csv --custo-rt 1.00 --slippage 5

Colunas são detectadas pelo nome (pt/en). Se o seu CSV usar outro nome, informe:
    --col-pontos NOME  --col-r NOME  --col-risco NOME  --col-data NOME  --col-contratos NOME

Somente biblioteca padrão. Saída 0 = análise feita; 2 = erro de entrada.
"""
from __future__ import annotations

import argparse
import csv
import io
import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

CANDIDATES = {
    "pontos": ["pontos", "points", "resultado_pontos", "pnl_pontos", "pnl_points", "profit_points",
               "result_points", "pts", "resultado_pts"],
    "r": ["r", "r_multiple", "resultado_r", "pnl_r", "result_r", "rr"],
    "risco": ["risco_pontos", "stop_pontos", "risk_points", "stop_points", "sl_points", "stop", "risco"],
    "data": ["data_saida", "saida", "exit_time", "close_time", "time_exit", "hora_saida", "data", "date",
             "entrada", "entry_time", "time", "hora_entrada", "data_entrada"],
    "contratos": ["contratos", "qtd", "quantidade", "volume", "lots", "contracts"],
}

# t de Student bicaudal 95 % para amostras pequenas (gl → t).
T95 = {1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45, 7: 2.36, 8: 2.31, 9: 2.26, 10: 2.23,
       12: 2.18, 15: 2.13, 20: 2.09, 25: 2.06, 30: 2.04, 40: 2.02, 60: 2.00, 120: 1.98}


def t95(df: int) -> float:
    if df <= 0:
        return float("nan")
    keys = sorted(T95)
    for k in keys:
        if df <= k:
            return T95[k]
    return 1.96


def norm(name: str) -> str:
    s = name.strip().lower()
    for a, b in zip("áàâãéêíóôõúç", "aaaaeeiooouc"):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def parse_num(text: str) -> float | None:
    s = (text or "").strip().replace("R$", "").replace(" ", "")
    if not s:
        return None
    if "," in s and "." in s:          # 1.234,56 ou 1,234.56
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


DATE_PATTERNS = [
    (re.compile(r"(\d{4})[.\-/](\d{2})[.\-/](\d{2})"), (1, 2, 3)),   # 2026.12.09 (MQL5) / ISO
    (re.compile(r"(\d{2})/(\d{2})/(\d{4})"), (3, 2, 1)),             # 09/12/2026
]


def parse_day(text: str) -> str | None:
    for rx, (y, m, d) in DATE_PATTERNS:
        mt = rx.search(text or "")
        if mt:
            return f"{mt.group(y)}-{mt.group(m)}-{mt.group(d)}"
    return None


@dataclass
class Trade:
    day: str | None
    gross_pts: float
    contracts: float
    risk_pts: float | None
    r_gross: float | None


@dataclass
class Report:
    n: int = 0
    days: int = 0
    gross_pts: float = 0.0
    net_pts: float = 0.0
    net_brl: float = 0.0
    costs_brl: float = 0.0
    win_rate: float = 0.0
    avg_win_brl: float = 0.0
    avg_loss_brl: float = 0.0
    profit_factor: float = float("nan")
    expectancy_brl: float = 0.0
    ci_low_brl: float = float("nan")
    ci_high_brl: float = float("nan")
    expectancy_r: float | None = None
    max_dd_brl: float = 0.0
    max_loss_streak: int = 0
    worst_day_brl: float = 0.0
    per_day: dict[str, float] = field(default_factory=dict)
    verdict: str = ""
    warnings: list[str] = field(default_factory=list)


def find_col(header: list[str], key: str, forced: str | None) -> str | None:
    by_norm = {norm(h): h for h in header}
    if forced:
        if forced in header:
            return forced
        if norm(forced) in by_norm:
            return by_norm[norm(forced)]
        raise SystemExit(f"coluna '{forced}' não existe. Colunas: {', '.join(header)}")
    for cand in CANDIDATES[key]:
        if cand in by_norm:
            return by_norm[cand]
    return None


def load_trades(text: str, cols: dict[str, str | None]) -> tuple[list[Trade], list[str]]:
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t")
    except csv.Error:
        class _Fallback(csv.excel):
            delimiter = ";" if sample.count(";") > sample.count(",") else ","
        dialect = _Fallback
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    header = reader.fieldnames or []
    if not header:
        raise SystemExit("CSV vazio ou sem cabeçalho")
    c = {k: find_col(header, k, cols.get(k)) for k in CANDIDATES}
    warnings: list[str] = []
    if not c["pontos"] and not (c["r"] and c["risco"]):
        raise SystemExit("não achei a coluna de resultado em pontos (use --col-pontos). "
                         f"Colunas: {', '.join(header)}")
    if not c["data"]:
        warnings.append("sem coluna de data: contagem de pregões e pior dia indisponíveis")
    trades: list[Trade] = []
    skipped = 0
    for row in reader:
        risk = parse_num(row.get(c["risco"], "")) if c["risco"] else None
        r = parse_num(row.get(c["r"], "")) if c["r"] else None
        pts = parse_num(row.get(c["pontos"], "")) if c["pontos"] else None
        if pts is None and r is not None and risk:
            pts = r * risk
        if pts is None:
            skipped += 1
            continue
        qty = parse_num(row.get(c["contratos"], "")) if c["contratos"] else None
        day = parse_day(row.get(c["data"], "")) if c["data"] else None
        if r is None and risk:
            r = pts / risk
        trades.append(Trade(day, pts, qty if qty and qty > 0 else 1.0, risk if risk and risk > 0 else None, r))
    if skipped:
        warnings.append(f"{skipped} linha(s) sem resultado numérico ignorada(s)")
    used = ", ".join(f"{k}={v}" for k, v in c.items() if v)
    warnings.insert(0, f"colunas usadas: {used}")
    return trades, warnings


def analyze(trades: list[Trade], point_value: float, cost_rt: float, slippage_side: float,
            min_trades: int = 30, min_days: int = 20) -> Report:
    rep = Report(n=len(trades))
    if not trades:
        rep.verdict = "SEM NEGÓCIOS — nada a avaliar"
        return rep
    nets: list[float] = []
    rs: list[float] = []
    equity = peak = 0.0
    streak = 0
    for t in trades:
        net_pts = t.gross_pts - 2 * slippage_side
        cost = cost_rt * t.contracts
        brl = net_pts * point_value * t.contracts - cost
        rep.gross_pts += t.gross_pts
        rep.net_pts += net_pts
        rep.costs_brl += cost
        nets.append(brl)
        if t.risk_pts:
            cost_pts = cost / (point_value * t.contracts) if point_value > 0 else 0.0
            rs.append((net_pts - cost_pts) / t.risk_pts)
        equity += brl
        peak = max(peak, equity)
        rep.max_dd_brl = max(rep.max_dd_brl, peak - equity)
        streak = streak + 1 if brl <= 0 else 0
        rep.max_loss_streak = max(rep.max_loss_streak, streak)
        if t.day:
            rep.per_day[t.day] = rep.per_day.get(t.day, 0.0) + brl
    rep.net_brl = sum(nets)
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    rep.win_rate = len(wins) / len(nets)
    rep.avg_win_brl = sum(wins) / len(wins) if wins else 0.0
    rep.avg_loss_brl = sum(losses) / len(losses) if losses else 0.0
    gl = -sum(losses)
    rep.profit_factor = (sum(wins) / gl) if gl > 0 else float("inf") if wins else float("nan")
    rep.expectancy_brl = rep.net_brl / rep.n
    if rep.n >= 2:
        sd = math.sqrt(sum((x - rep.expectancy_brl) ** 2 for x in nets) / (rep.n - 1))
        half = t95(rep.n - 1) * sd / math.sqrt(rep.n)
        rep.ci_low_brl, rep.ci_high_brl = rep.expectancy_brl - half, rep.expectancy_brl + half
    if rs:
        rep.expectancy_r = sum(rs) / len(rs)
    rep.days = len(rep.per_day)
    rep.worst_day_brl = min(rep.per_day.values()) if rep.per_day else 0.0

    if cost_rt == 0 and slippage_side == 0:
        rep.warnings.append("custos e slippage = 0: este é o resultado BRUTO, não o líquido")
    small = rep.n < min_trades or (bool(rep.per_day) and rep.days < min_days)
    if small:
        rep.verdict = (f"INCONCLUSIVO — amostra pequena ({rep.n} negócios, {rep.days} pregões; "
                       f"mínimo {min_trades} negócios e {min_days} pregões)")
    elif not math.isnan(rep.ci_low_brl) and rep.ci_low_brl > 0:
        rep.verdict = "POSITIVO — expectativa líquida > 0 com IC 95 % inteiro acima de zero"
    elif not math.isnan(rep.ci_high_brl) and rep.ci_high_brl < 0:
        rep.verdict = "NEGATIVO — expectativa líquida < 0 com IC 95 % inteiro abaixo de zero"
    else:
        rep.verdict = "INCONCLUSIVO — IC 95 % da expectativa líquida inclui zero"
    return rep


def brl(x: float) -> str:
    s = f"{x:+,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {s}"


def render(rep: Report, warnings: list[str]) -> str:
    lines = ["B3 AI → MT5 | RESULTADO PAPER LÍQUIDO", "=" * 44]
    for w in warnings + rep.warnings:
        lines.append(f"! {w}")
    if rep.n:
        pf = "∞" if rep.profit_factor == float("inf") else ("n/d" if math.isnan(rep.profit_factor) else f"{rep.profit_factor:.2f}")
        lines += [
            f"Negócios: {rep.n}   Pregões: {rep.days}",
            f"Pontos brutos: {rep.gross_pts:+.1f}   após slippage: {rep.net_pts:+.1f}",
            f"Custos: {brl(-rep.costs_brl)}",
            f"Resultado líquido: {brl(rep.net_brl)}",
            f"Acerto: {rep.win_rate:.0%}   ganho médio {brl(rep.avg_win_brl)}   perda média {brl(rep.avg_loss_brl)}",
            f"Profit factor: {pf}",
            f"Expectativa/negócio: {brl(rep.expectancy_brl)}"
            + ("" if math.isnan(rep.ci_low_brl) else f"   IC 95 % [{brl(rep.ci_low_brl)} ; {brl(rep.ci_high_brl)}]"),
        ]
        if rep.expectancy_r is not None:
            lines.append(f"Expectativa líquida em R: {rep.expectancy_r:+.3f}R")
        lines += [
            f"Drawdown máximo: {brl(-rep.max_dd_brl)}   maior sequência de perdas: {rep.max_loss_streak}",
        ]
        if rep.per_day:
            lines.append(f"Pior pregão: {brl(rep.worst_day_brl)}   pregões positivos: "
                         f"{sum(1 for v in rep.per_day.values() if v > 0)}/{rep.days}")
    lines.append(f"VEREDITO: {rep.verdict}")
    lines.append("Paper não tem fila, rejeição nem slippage real: trate o resultado como teto, não como piso.")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", type=Path)
    ap.add_argument("--valor-ponto", type=float, default=0.20, help="R$ por ponto por contrato (WIN = 0,20)")
    ap.add_argument("--custo-rt", type=float, default=0.0,
                    help="R$ por contrato, ida+volta (corretagem+emolumentos+registro; use a nota de corretagem)")
    ap.add_argument("--slippage", type=float, default=0.0, help="pontos de slippage por lado (WIN: tick = 5)")
    ap.add_argument("--min-negocios", type=int, default=30)
    ap.add_argument("--min-pregoes", type=int, default=20)
    for k in CANDIDATES:
        ap.add_argument(f"--col-{k}", dest=f"col_{k}")
    a = ap.parse_args(argv)
    try:
        raw = a.csv.read_bytes()
    except OSError as e:
        print(f"erro: {e}", file=sys.stderr)
        return 2
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        text = raw.decode("utf-16")       # FileOpen(..., FILE_UNICODE) do MQL5
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252")   # FILE_ANSI no Windows pt-BR
    cols = {k: getattr(a, f"col_{k}") for k in CANDIDATES}
    try:
        trades, warnings = load_trades(text, cols)
    except SystemExit as e:
        print(f"erro: {e}", file=sys.stderr)
        return 2
    rep = analyze(trades, a.valor_ponto, a.custo_rt, a.slippage, a.min_negocios, a.min_pregoes)
    print(render(rep, warnings))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
