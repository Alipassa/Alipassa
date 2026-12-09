"""Testes das estratégias publicadas (literatura.py) e das travas do EA B3AI_NOISE_AREA."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scalper"))
sys.path.insert(0, str(ROOT / "tools"))

import literatura as lit  # noqa: E402


def day(d0: datetime, closes, opens=None, rng=0.0):
    opens = opens or [closes[0]] + closes[:-1]
    return [lit.B(d0 + timedelta(hours=i), o, max(o, c) + rng, min(o, c) - rng, c) for i, (o, c) in enumerate(zip(opens, closes))]


class Momentum(unittest.TestCase):
    def test_sign_of_first_interval_sets_last_interval_position(self):
        d1 = day(datetime(2026, 1, 5, 10), [100, 100, 100])
        up = day(datetime(2026, 1, 6, 10), [102, 102, 103], opens=[100, 102, 102])     # 1º intervalo +2 % → compra
        r = lit.intraday_momentum([d1, up], cost=0.0)
        self.assertAlmostEqual(r.rets[0], 103 / 102 - 1)
        dn = day(datetime(2026, 1, 6, 10), [98, 98, 97], opens=[100, 98, 98])          # −2 % → vende o último
        r = lit.intraday_momentum([d1, dn], cost=0.001)
        self.assertAlmostEqual(r.rets[0], -(97 / 98 - 1) - 0.001)

    def test_control_is_unconditional(self):
        d1 = day(datetime(2026, 1, 5, 10), [100, 100, 100])
        d2 = day(datetime(2026, 1, 6, 10), [98, 98, 99], opens=[100, 98, 98])
        self.assertAlmostEqual(lit.last_interval_drift([d1, d2], 0.0).rets[0], 99 / 98 - 1)


def quiet_days(n, start=datetime(2026, 1, 1, 10)):
    """Pregões com movimento de ±0,1 % por checkpoint: σ_k ≈ 0,1 %."""
    out = []
    for i in range(n):
        d0 = start + timedelta(days=i)
        out.append(day(d0, [100.1, 100.0, 100.1, 100.0], opens=[100, 100.1, 100.0, 100.1]))
    return out


class NoiseArea(unittest.TestCase):
    def test_no_trade_inside_noise(self):
        self.assertEqual(lit.noise_area(quiet_days(20), 0.0).rets, [])

    def test_breakout_long_held_to_close(self):
        days = quiet_days(15)
        trend = day(datetime(2026, 2, 1, 10), [101, 102, 103, 104], opens=[100, 101, 102, 103])
        r = lit.noise_area(days + [trend], 0.0)
        self.assertEqual(len(r.rets), 1)
        self.assertAlmostEqual(r.rets[0], 104 / 101 - 1)                               # entra no 1º checkpoint, sai no fim

    def test_short_breakout_and_trailing_exit(self):
        days = quiet_days(15)
        d = day(datetime(2026, 2, 1, 10), [99, 98, 101, 100], opens=[100, 99, 98, 101])  # cai, depois volta acima da VWAP
        r = lit.noise_area(days + [d], 0.0)
        self.assertAlmostEqual(r.rets[0], -(101 / 99 - 1))                             # stop móvel no checkpoint 3

    def test_intrabar_stop_fills_inside_next_bar(self):
        days = quiet_days(15)
        d = [lit.B(datetime(2026, 2, 1, 10), 100, 101.2, 100, 101),
             lit.B(datetime(2026, 2, 1, 11), 101, 101.5, 99.0, 101.4),                  # fura o stop dentro da barra
             lit.B(datetime(2026, 2, 1, 12), 101.4, 102, 101.3, 101.8),
             lit.B(datetime(2026, 2, 1, 13), 101.8, 102, 101.7, 101.9)]
        r_srv = lit.noise_area(days + [d], 0.0, intrabar_stop=True)
        r_chk = lit.noise_area(days + [d], 0.0, intrabar_stop=False)
        self.assertLess(r_srv.rets[0], 0)                                               # stop no servidor executou
        self.assertGreater(r_chk.rets[0], 0)                                            # só no checkpoint, não

    def test_real_data_loads(self):
        for f in ("bvsp_h1.csv", "spy_h1.csv"):
            ds = lit.load_days(lit.DATA / f)
            self.assertGreater(len(ds), 600)
            self.assertTrue(all(len(d) >= 6 for d in ds))


class NoiseAreaEA(unittest.TestCase):
    src = (ROOT / "mql5" / "B3AI_NOISE_AREA.mq5").read_text(encoding="utf-8")

    def test_defaults_and_real_mode_guards(self):
        for s in ('InpModo            = NA_PAPER', 'InpConfirmacaoReal = "";', 'InpLotes           = 1.0',
                  'InpLotesMaxReal    = 2.0', 'InpPerdaMaxDiaBRL  = 100.0', 'InpLookback        = 14',
                  'InpTF              = PERIOD_M30', '#define CONFIRMACAO_REAL "EU ACEITO O RISCO"',
                  'InpConfirmacaoReal != CONFIRMACAO_REAL', 'InpLotes > InpLotesMaxReal', 'InpPerdaMaxDiaBRL <= 0',
                  'g_dayBRL - riskPts * ValorPonto() * InpLotes < -InpPerdaMaxDiaBRL', 'ACCOUNT_TRADE_MODE_REAL'):
            self.assertIn(s, self.src)

    def test_paper_mode_sends_nothing(self):
        # toda chamada de execução passa pelo portão EnviaOrdens()
        self.assertEqual(self.src.count("g_trade.Buy("), 1)
        self.assertEqual(self.src.count("g_trade.Sell("), 1)
        self.assertIn("bool   EnviaOrdens() { return InpModo != NA_PAPER; }", self.src)
        self.assertEqual(self.src.count("if(EnviaOrdens())"), 2)

    def test_stop_only_tightens(self):
        self.assertIn("bool tighter = (g_side > 0 && s > g_stop) || (g_side < 0 && s < g_stop);", self.src)

    def test_paper_auditor_flags_it_as_executing(self):
        import verificar_paper_only as vpo
        findings, _ = vpo.audit(self.src)
        self.assertTrue(any("CTrade" in f.reason for f in findings))                    # tem modo DEMO/REAL, de propósito


if __name__ == "__main__":
    unittest.main()


class TesterConfig(unittest.TestCase):
    def test_ini_files_run_real_ticks_without_optimization(self):
        d = ROOT / "mt5_tester"
        for name, ea, period in (("scalper_vwap.ini", "B3AI_SCALPER_VWAP", "M5"), ("noise_area.ini", "B3AI_NOISE_AREA", "M30")):
            txt = (d / name).read_text(encoding="ascii")
            for line in (f"Expert={ea}", f"Period={period}", "Model=4", "Optimization=0", "Symbol=WIN$N",
                         f"Report=reports\\{ea}", "InpModo=1||"):
                self.assertIn(line, txt, (name, line))
        bat = (d / "testar_robos_no_mt5.bat").read_bytes()
        self.assertIn(b"\r\n", bat)
        self.assertIn(b"/config:", bat)
