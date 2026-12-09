"""Testes do backtester do scalper (garantias anti-autoengano)."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scalper"))

import backtest as bt  # noqa: E402

T0 = datetime(2026, 12, 1, 10, 0)


def bars(ohlc, start=T0, step=5):
    return [bt.Bar(start + timedelta(minutes=step * i), *x) for i, x in enumerate(ohlc)]


def flat(n, px=1000.0, rng=10.0):
    return [(px, px + rng / 2, px - rng / 2, px)] * n


def fire_at(k, side=1, stop=50.0, tgt=1.0):
    """Estratégia de teste: sinal só na barra k."""
    def s(day, i, p):
        return (side, stop, tgt) if i == k else None
    return s


P = {"max_trades": 4, "daily_stop_r": -2.0, "no_entry_last": 2, "time_exit": 100}


class Engine(unittest.TestCase):
    def test_entry_on_next_bar_open(self):
        day = bars(flat(3) + [(1003, 1004, 1002, 1003)] + flat(6))
        tr = bt.run([day], fire_at(2), P)
        self.assertEqual(tr[0].entry, 1003)        # abertura da barra 3, não o fechamento da 2

    def test_stop_wins_when_both_touched_in_same_bar(self):
        day = bars(flat(3) + [(1000, 1100, 900, 1000)] + flat(6))
        tr = bt.run([day], fire_at(2, stop=50, tgt=1.0), P)
        self.assertEqual(tr[0].reason, "stop")
        self.assertEqual(tr[0].exit, 950)

    def test_gap_through_stop_fills_at_open(self):
        day = bars(flat(4) + [(900, 905, 890, 900)] + flat(5, 900))
        tr = bt.run([day], fire_at(2, stop=50), P)
        self.assertEqual((tr[0].reason, tr[0].exit), ("stop", 900))

    def test_target_and_short_side(self):
        day = bars(flat(4) + [(1000, 1002, 940, 950)] + flat(5, 950))
        tr = bt.run([day], fire_at(2, side=-1, stop=50, tgt=1.0), P)
        self.assertEqual((tr[0].reason, tr[0].exit, tr[0].gross_pts()), ("alvo", 950, 50))

    def test_time_exit_and_end_of_day(self):
        day = bars(flat(12))
        tr = bt.run([day], fire_at(2), {**P, "time_exit": 3})
        self.assertEqual(tr[0].reason, "tempo")
        tr = bt.run([day], fire_at(2), {**P, "time_exit": 100})
        self.assertEqual(tr[0].reason, "fim")

    def test_no_entry_in_last_bars(self):
        day = bars(flat(10))
        self.assertEqual(bt.run([day], fire_at(8), {**P, "no_entry_last": 3}), [])

    def test_max_trades_and_daily_stop(self):
        def always(day, i, p):
            return (1, 50, 1.0)
        down = [(1000 - 60 * i, 1000 - 60 * i, 1000 - 60 * (i + 1), 1000 - 60 * (i + 1)) for i in range(20)]
        tr = bt.run([bars(down)], always, {**P, "daily_stop_r": -2.0})
        self.assertEqual(len(tr), 2)               # −1R, −1R → pausa
        up = [(1000 + 60 * i, 1000 + 60 * (i + 1), 1000 + 60 * i, 1000 + 60 * (i + 1)) for i in range(20)]
        self.assertEqual(len(bt.run([bars(up)], always, {**P, "max_trades": 3})), 3)

    def test_real_mode_daily_loss_limit_blocks_new_entries(self):
        def always(day, i, p):
            return (1, 100, 1.0)
        down = [(1000 - 120 * i, 1000 - 120 * i, 1000 - 120 * (i + 1), 1000 - 120 * (i + 1)) for i in range(20)]
        p = {**P, "daily_stop_r": -99, "max_trades": 99}
        # sem trava: 99 R ignorado, opera até o fim do dia
        self.assertGreater(len(bt.run([bars(down)], always, p)), 3)
        # trava R$ 50 = 250 pts: cada stop custa 100 pts (R$ 20) → para depois de R$ 40, pois o próximo daria R$ 60
        tr = bt.run([bars(down)], always, {**p, "daily_loss_brl": 50, "lots": 1})
        self.assertEqual(len(tr), 2)
        self.assertGreaterEqual(sum(t.gross_pts() for t in tr) * bt.POINT_VALUE, -50)

    def test_real_mode_skips_trade_whose_stop_exceeds_limit(self):
        def wide(day, i, p):
            return (1, 400, 1.0)       # stop de 400 pts = R$ 80 por contrato
        day = bars(flat(10))
        self.assertEqual(bt.run([day], wide, {**P, "daily_loss_brl": 50, "lots": 1}), [])
        self.assertEqual(len(bt.run([day], wide, {**P, "daily_loss_brl": 100, "lots": 1})), 1)
        self.assertEqual(bt.run([day], wide, {**P, "daily_loss_brl": 100, "lots": 2}), [])

    def test_breakeven_moves_stop_only_from_next_bar(self):
        p = {**P, "be_at_r": 0.5}
        # barra 3 (entrada 1000, stop 950) sobe a 1030 (+0,6R) e cai a 960: na mesma barra o stop ainda é 950
        day = bars(flat(3) + [(1000, 1030, 960, 1000), (1000, 1005, 990, 995)] + flat(5, 995))
        tr = bt.run([day], fire_at(2, stop=50, tgt=2.0), p)
        self.assertEqual((tr[0].reason, tr[0].exit), ("stop", 1000))   # barra 4 toca 1000 = stop no zero a zero
        tr = bt.run([day], fire_at(2, stop=50, tgt=2.0), P)
        self.assertNotEqual(tr[0].reason, "stop")                      # sem a regra, segue aberta

    def test_costs(self):
        t = bt.Trade("d", 1, 1000, 1050, 50, "alvo")
        c = bt.Costs(friction_pts=10, brl_per_contract=0.5)
        self.assertAlmostEqual(t.net_pts(c), 50 - 10 - 2.5)
        st = bt.stats([t], c)
        self.assertAlmostEqual(st.total_brl, 37.5 * 0.2)


class Variants(unittest.TestCase):
    def test_sided_costs(self):
        c = bt.Costs(friction_pts=10, brl_per_contract=0.5)
        self.assertAlmostEqual(bt.Trade("d", 1, 0, 50, 50, "alvo", 1).net_pts(c), 50 - 5 - 2.5)   # TP limitado
        self.assertAlmostEqual(bt.Trade("d", 1, 0, 50, 50, "alvo", 0).net_pts(c), 50 - 2.5)       # + entrada limitada
        self.assertAlmostEqual(bt.Trade("d", 1, 0, 50, 50, "alvo").net_pts(c), 50 - 10 - 2.5)     # legado: 2 lados

    def test_sided_model_charges_stop_but_not_target(self):
        day = bars(flat(3) + [(1000, 1060, 1000, 1055)] + flat(6, 1055))
        tr = bt.run([day], fire_at(2, stop=50, tgt=1.0), {**P, "cost_model": "sides"})
        self.assertEqual((tr[0].reason, tr[0].market_sides), ("alvo", 1))
        day = bars(flat(3) + [(1000, 1000, 940, 945)] + flat(6, 945))
        tr = bt.run([day], fire_at(2, stop=50), {**P, "cost_model": "sides"})
        self.assertEqual((tr[0].reason, tr[0].market_sides), ("stop", 2))

    def test_limit_entry_needs_price_through_by_one_tick(self):
        p = {**P, "entry": "limit", "cost_model": "sides"}
        touch = bars(flat(3) + [(1005, 1010, 1000, 1005)] + flat(6))       # toca 1000, não atravessa
        self.assertEqual(bt.run([touch], fire_at(2), p), [])
        through = bars(flat(3) + [(1005, 1010, 995, 1005)] + flat(6))
        tr = bt.run([through], fire_at(2), p)
        self.assertEqual((tr[0].entry, tr[0].market_sides), (1000, 1))     # entrada limitada + saída a mercado

    def test_limit_fill_bar_never_counts_target(self):
        p = {**P, "entry": "limit", "time_exit": 1}
        day = bars(flat(3) + [(1005, 1200, 990, 1005)] + flat(6, 1005))    # atravessa e “toca o alvo” na mesma barra
        tr = bt.run([day], fire_at(2, stop=50, tgt=1.0), p)
        self.assertNotEqual(tr[0].reason, "alvo")

    def test_vwap_target(self):
        def sell(day, i, p):
            return (-1, 100, 1.0) if i == 2 else None
        day = bars([(1000, 1005, 995, 1000), (1000, 1005, 995, 1000), (1200, 1205, 1195, 1200),
                    (1200, 1205, 1150, 1160)] + flat(6, 1000))
        tr = bt.run([day], sell, {**P, "tgt_mode": "vwap"})
        vw = round(bt.vwap_series(day)[2] / 5) * 5
        self.assertEqual((tr[0].reason, tr[0].exit), ("alvo", vw))

    def test_trend_filter(self):
        base = flat(10) + [(1000, 1300, 1000, 1290), (1290, 1295, 1250, 1260)] + flat(4, 1260)
        day = bars(base)                                     # dia em alta; sinal de VENDA (contra o dia)
        p = {"dev": 1.0, "stop_atr": 1.0, "tgt_r": 1.0, "atr": bt.atr_series(day), "vwap": bt.vwap_series(day)}
        self.assertEqual(bt.s_vwap_revert_trend(day, 11, {**p, "trend_filter": "contra"})[0], -1)
        self.assertIsNone(bt.s_vwap_revert_trend(day, 11, {**p, "trend_filter": "a_favor"}))

    def test_variants_registry(self):
        self.assertEqual(set(bt.VARIANTS), {"sem_filtro", "alvo_vwap", "entrada_limitada", "sem_30min",
                                            "a_favor_do_dia", "contra_o_dia"})

    def test_load_mt5_export_with_session_filter(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "WINN_M5.csv"
            f.write_text("time_brt,open,high,low,close,tick_volume,real_volume\r\n"
                         "2026-12-01 09:55,1,2,0,1,10,5\r\n2026-12-01 10:00,1,2,0,1,10,5\r\n"
                         "2026-12-01 16:55,1,2,0,1,10,5\r\n2026-12-01 17:00,1,2,0,1,10,5\r\n", encoding="utf-8")
            self.assertEqual(len(bt.load_csv(f)), 4)
            got = bt.load_csv(f, "10:00", "17:00")
            self.assertEqual([b.t.strftime("%H:%M") for b in got], ["10:00", "16:55"])


class Indicators(unittest.TestCase):
    def test_atr_and_vwap(self):
        b = bars([(10, 12, 8, 11), (11, 15, 10, 14)])
        a = bt.atr_series(b, 14)
        self.assertEqual(a[0], 4)
        self.assertAlmostEqual(a[1], 4 + (5 - 4) / 14)
        self.assertAlmostEqual(bt.vwap_series(b)[1], ((31 / 3) + (39 / 3)) / 2)

    def test_vwap_signal_has_no_lookahead(self):
        base = flat(10) + [(1000, 1300, 1000, 1290), (1290, 1295, 1250, 1260)] + flat(4, 1260)
        day = bars(base)
        p = {"dev": 1.0, "stop_atr": 1.0, "tgt_r": 1.0, "atr": bt.atr_series(day), "vwap": bt.vwap_series(day)}
        self.assertEqual(bt.s_vwap_revert(day, 11, p)[0], -1)
        future = bars(base[:12] + flat(4, 5000))
        p2 = {**p, "atr": bt.atr_series(future), "vwap": bt.vwap_series(future)}
        self.assertEqual(bt.s_vwap_revert(future, 11, p2), bt.s_vwap_revert(day, 11, p))

    def test_rnd_tick(self):
        self.assertEqual(bt.rnd_tick(73), 75)
        self.assertEqual(bt.rnd_tick(1), 5)


class RealData(unittest.TestCase):
    def test_csvs_load(self):
        d = Path(__file__).resolve().parents[1] / "dados_teste"
        for f in ("bvsp_m1.csv", "bvsp_m5.csv"):
            days = bt.by_day(bt.load_csv(d / f))
            self.assertGreater(len(days), 10)
            self.assertTrue(all(b.l <= min(b.o, b.c) and b.h >= max(b.o, b.c) for dd in days for b in dd))


class EAParity(unittest.TestCase):
    """O EA MQL5 precisa espelhar o backtest: confere os parâmetros-padrão no fonte."""

    def test_defaults_match_tested_config(self):
        src = (Path(__file__).resolve().parents[1] / "mql5" / "B3AI_SCALPER_VWAP.mq5").read_text(encoding="utf-8")
        for decl in ("InpModo            = MODO_PAPER", "InpDevATR          = 2.5", "InpStopATR         = 1.5",
                     "InpAlvoR           = 1.0", "InpSaidaBarras     = 6", "InpStopMinPts      = 50",
                     "InpMaxTradesDia    = 4", "InpStopDiarioR     = -2.0", "InpBarrasAquec     = 6",
                     "InpVWAPComVolume   = false", "InpTF              = PERIOD_M5"):
            self.assertIn(decl, src)
        self.assertIn("ACCOUNT_TRADE_MODE_REAL", src)   # DEMO continua recusando conta real

    def test_real_mode_guards(self):
        src = (Path(__file__).resolve().parents[1] / "mql5" / "B3AI_SCALPER_VWAP.mq5").read_text(encoding="utf-8")
        self.assertIn("MODO_REAL  = 2", src)
        self.assertIn('#define CONFIRMACAO_REAL "EU ACEITO O RISCO"', src)
        self.assertIn('InpConfirmacaoReal = "";', src)              # vem vazio: REAL não liga sozinho
        self.assertIn("InpConfirmacaoReal != CONFIRMACAO_REAL", src)
        self.assertIn("InpLotes > InpLotesMaxReal", src)
        self.assertIn("InpLotesMaxReal    = 2.0", src)                # lote máximo no REAL: 2 contratos
        self.assertIn("InpLotes           = 1.0", src)                # padrão: 1 contrato (v1.36)
        self.assertIn("InpPerdaMaxDiaBRL  = 100.0", src)              # trava diária padrão: R$ 100 (v1.36)
        self.assertIn("g_dayBRL <= -InpPerdaMaxDiaBRL", src)
        self.assertIn("g_dayBRL - stopPts * ValorPonto() * InpLotes < -InpPerdaMaxDiaBRL", src)  # stop cabe no limite
        self.assertIn("InpPerdaMaxDiaBRL <= 0", src)
        # toda ordem passa pelo mesmo portão de modo
        self.assertNotIn("InpModo == MODO_DEMO && BrokerPositionOpen", src)
        self.assertEqual(src.count("g_trade.Buy("), 1)
        self.assertEqual(src.count("g_trade.Sell("), 1)

    def test_defaults_v130(self):
        src = (Path(__file__).resolve().parents[1] / "mql5" / "B3AI_SCALPER_VWAP.mq5").read_text(encoding="utf-8")
        self.assertIn("InpFiltroDia     = FILTRO_CONTRA", src)        # filtro contra a tendência ligado
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scalper"))
        import research
        self.assertEqual(research.EA_DEFAULT["trend_filter"], "contra")   # backtest --ea espelha o EA
        self.assertIn("InpAlvoNaVWAP      = false", src)
        self.assertIn("double move = c - r[first].open", src)

    def test_export_script_never_trades(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
        import verificar_paper_only as vpo
        src = (Path(__file__).resolve().parents[1] / "mql5" / "B3AI_EXPORTAR_HISTORICO.mq5").read_text(encoding="utf-8")
        findings, _ = vpo.audit(src)
        self.assertEqual([f.reason for f in findings if "InpPaperOnly" not in f.reason], [])


if __name__ == "__main__":
    unittest.main()
