"""Pesquisa walk-forward: escolhe parâmetros no TREINO, mede uma vez no TESTE.

    python b3_mt5_paper/scalper/research.py [--friction 10] [--brl 0.5]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backtest import STRATEGIES, Costs, by_day, grid, load_csv, run, stats  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "dados_teste"
DEFAULT = {"max_trades": 4, "daily_stop_r": -2.0, "no_entry_last": 6}
# Configuração congelada do EA B3AI_SCALPER_VWAP (meio da grade, NÃO otimizada).
EA_CONFIG = {**DEFAULT, "dev": 2.5, "stop_atr": 1.5, "tgt_r": 1.0, "time_exit": 6}


def research(tf_file: str, costs: Costs, min_train_trades: int = 20, train_frac: float = 0.6) -> list[dict]:
    days = by_day(load_csv(DATA / tf_file))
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
    a = ap.parse_args()
    costs = Costs(a.friction, a.brl)
    if a.ea:
        from backtest import s_vwap_revert
        print(f"EA B3AI_SCALPER_VWAP {EA_CONFIG} | custo {costs.pts():.1f} pts/operação")
        for tf in ("bvsp_m1.csv", "bvsp_m2.csv", "bvsp_m5.csv"):
            days = by_day(load_csv(DATA / tf))
            print(f"  {tf:12s} {len(days):3d} pregões  {stats(run(days, s_vwap_revert, EA_CONFIG), costs).line()}")
        return
    print(f"Custos: {a.friction:g} pts de atrito + R$ {a.brl:.2f}/contrato  (= {costs.pts():.1f} pts por operação)\n")
    for tf in ("bvsp_m1.csv", "bvsp_m2.csv", "bvsp_m5.csv"):
        rows = research(tf, costs)
        if not rows:
            continue
        print(f"=== {tf}  treino {rows[0]['train_days']} pregões | teste {rows[0]['test_days']} pregões ===")
        for r in rows:
            print(f"[{r['strategy']}] {r['params']}  (configs positivas no treino: {r['cfg_pos']})")
            print(f"   TREINO {r['train'].line()}")
            print(f"   TESTE  {r['test'].line()}")
        print()


if __name__ == "__main__":
    main()
