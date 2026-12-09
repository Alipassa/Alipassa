"""Pesquisa walk-forward: escolhe parâmetros no TREINO, mede uma vez no TESTE.

    python b3_mt5_paper/scalper/research.py [--friction 10] [--brl 0.5]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backtest import STRATEGIES, VARIANTS, Costs, by_day, grid, load_csv, run, stats  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "dados_teste"
DEFAULT = {"max_trades": 4, "daily_stop_r": -2.0, "no_entry_last": 6}
# Configuração congelada do EA B3AI_SCALPER_VWAP (meio da grade, NÃO otimizada).
EA_CONFIG = {**DEFAULT, "dev": 2.5, "stop_atr": 1.5, "tgt_r": 1.0, "time_exit": 6}
# Padrão do EA v1.30: InpFiltroDia = FILTRO_CONTRA, custo por lado (TP limitado no servidor).
EA_DEFAULT = {**EA_CONFIG, "trend_filter": "contra", "cost_model": "sides"}


def variants_report(files: list[Path], costs: Costs, session: tuple = (None, None)) -> None:
    """Critério de aceite fixado antes: a variante precisa superar a 'atual' no treino E no teste de CADA arquivo
    e em cada terço do maior arquivo. Média melhor não basta."""
    data = {f.name: by_day(load_csv(f, *session)) for f in files}
    biggest = max(data, key=lambda k: len(data[k]))

    def cells(fn, p):
        out = []
        for name, days in data.items():
            cut = int(len(days) * 0.6)
            out += [stats(run(days[:cut], fn, p), costs).exp_pts, stats(run(days[cut:], fn, p), costs).exp_pts]
        d = data[biggest]
        k = len(d) // 3
        out += [stats(run(d[j * k:(j + 1) * k], fn, p), costs).exp_pts for j in range(3)]
        return out

    fn0, v0 = VARIANTS["sem_filtro"]
    base = cells(fn0, {**EA_CONFIG, **v0})
    labels = [f"{n}:{s}" for n in data for s in ("treino", "teste")] + [f"{biggest}:terço{j + 1}" for j in range(3)]
    print("E líquida (pts/op) por célula: " + " | ".join(labels))
    for vname, (fn, v) in VARIANTS.items():
        p = {**EA_CONFIG, **v}
        c = base if vname == "sem_filtro" else cells(fn, p)
        wins = sum(x > y for x, y in zip(c, base))
        tot = {n: stats(run(d, fn, p), costs) for n, d in data.items()}
        verdict = "base" if vname == "sem_filtro" else ("ACEITA" if wins == len(c) else f"rejeitada ({wins}/{len(c)} células melhores)")
        print(f"{vname:17s} " + " ".join(f"{x:+7.1f}" for x in c) + f"   {verdict}")
        for n, st in tot.items():
            print(f"{'':17s}   {n}: {st.line()}")


def research(tf_file: str | Path, costs: Costs, min_train_trades: int = 20, train_frac: float = 0.6,
             session: tuple = (None, None)) -> list[dict]:
    days = by_day(load_csv(DATA / tf_file, *session))
    cut = int(len(days) * train_frac)
    train, test = days[:cut], days[cut:]
    rows = []
    for name, (fn, space) in STRATEGIES.items():
        best = None
        n_pos = n_cfg = 0
        for cfg in grid(space):
            p = {**DEFAULT, **cfg}
            st = stats(run(train, fn, p), costs)
            if st.n < min_train_trades:
                continue
            n_cfg += 1
            n_pos += st.exp_pts > 0
            if best is None or st.t_stat > best[1].t_stat:
                best = (p, st)
        if best is None:
            continue
        p, st_tr = best
        st_te = stats(run(test, fn, p), costs)
        rows.append({"tf": tf_file, "strategy": name, "params": {k: v for k, v in p.items() if k not in DEFAULT},
                     "train": st_tr, "test": st_te, "cfg_pos": f"{n_pos}/{n_cfg}",
                     "train_days": len(train), "test_days": len(test)})
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--friction", type=float, default=10.0, help="pts ida+volta (spread+slippage)")
    ap.add_argument("--brl", type=float, default=0.50, help="R$ por contrato ida+volta")
    ap.add_argument("--ea", action="store_true", help="só a configuração congelada do EA, em todos os dados")
    ap.add_argument("--variantes", action="store_true", help="compara as variantes pré-declaradas com a atual")
    ap.add_argument("--dados", nargs="*", type=Path,
                    help="CSV(s) próprios, p.ex. o histórico do WIN exportado pelo B3AI_EXPORTAR_HISTORICO")
    ap.add_argument("--inicio", help="HH:MM: descarta barras antes (WIN do MT5: use 10:00 = InpInicio do EA)")
    ap.add_argument("--fim", help="HH:MM: descarta barras a partir deste horário (WIN: 17:00)")
    a = ap.parse_args()
    costs = Costs(a.friction, a.brl)
    session = (a.inicio, a.fim)
    files = a.dados or [DATA / f for f in ("bvsp_m1.csv", "bvsp_m2.csv", "bvsp_m5.csv")]
    if a.variantes:
        print(f"Custo {a.friction:g} pts de atrito (meio por lado a mercado) + R$ {a.brl:.2f}/contrato\n")
        variants_report(files, costs, session)
        return
    if a.ea:
        from backtest import s_vwap_revert_trend
        print(f"EA B3AI_SCALPER_VWAP v1.30 {EA_DEFAULT} | custo: {a.friction:g} pts por ida e volta a mercado "
              f"(TP limitado não paga) + R$ {a.brl:.2f}")
        for f in files:
            days = by_day(load_csv(f, *session))
            print(f"  {f.name:12s} {len(days):3d} pregões  {stats(run(days, s_vwap_revert_trend, EA_DEFAULT), costs).line()}")
        return
    print(f"Custos: {a.friction:g} pts de atrito + R$ {a.brl:.2f}/contrato  (= {costs.pts():.1f} pts por operação)\n")
    for f in files:
        rows = research(f, costs, session=session)
        if not rows:
            continue
        print(f"=== {f.name}  treino {rows[0]['train_days']} pregões | teste {rows[0]['test_days']} pregões ===")
        for r in rows:
            print(f"[{r['strategy']}] {r['params']}  (configs positivas no treino: {r['cfg_pos']})")
            print(f"   TREINO {r['train'].line()}")
            print(f"   TESTE  {r['test'].line()}")
        print()


if __name__ == "__main__":
    main()
