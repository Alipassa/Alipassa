"""Testes do estudo de vantagem (horário, outros ativos, notícias) e do filtro de FOMC dos EAs."""
from __future__ import annotations

import csv
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scalper"))

import vantagem as v  # noqa: E402


class NoLookahead(unittest.TestCase):
    def test_asof_only_sees_closed_bars(self):
        a = v.AsOf([(0, 1, 1, 1, 10.0), (3600, 1, 1, 1, 11.0)])
        self.assertIsNone(a.at(3599))            # 1ª barra ainda aberta
        self.assertEqual(a.at(3600), 10.0)       # fechou às 3600
        self.assertEqual(a.at(7199), 10.0)       # 2ª barra ainda aberta
        self.assertEqual(a.at(7200), 11.0)
        self.assertIsNone(a.at(7200 + 3 * 3600))  # velha demais

    def test_return_uses_previous_hour(self):
        a = v.AsOf([(0, 1, 1, 1, 10.0), (3600, 1, 1, 1, 11.0)])
        self.assertAlmostEqual(v.ret(a, 7200), 0.1)

    def test_direction_chosen_on_train_only(self):
        def rows(sign, n=60):
            return [{"k": (1 if i % 2 else -1), "y": sign * (0.001 if i % 2 else -0.001)} for i in range(n)]
        e = v.evaluate_signal(rows(-1), rows(+1), "k")
        self.assertEqual(e["dir"], -1)          # treino pede inverter…
        self.assertLess(e["m_te"], 0)            # …e o teste, que é o contrário, aparece negativo (sem espiar)
        self.assertGreater(e["m_tr"], 0)

    def test_ols_recovers_coefficients(self):
        X = [[1.0, x, x * x % 7] for x in range(1, 40)]
        y = [2 + 3 * a - 0.5 * b for _, a, b in X]
        w = v.ols(X, y)
        for got, want in zip(w, (2, 3, -0.5)):
            self.assertAlmostEqual(got, want, places=6)


class Data(unittest.TestCase):
    def test_assets_and_events_present(self):
        for k in list(v.ASSETS) + ["ibov"]:
            self.assertTrue((v.H1 / f"{k}.csv").exists(), k)
        ev = v.events()
        self.assertGreaterEqual(len(ev["FOMC"]), 20)
        self.assertGreaterEqual(len(ev["COPOM"]), 30)
        self.assertNotIn(__import__("datetime").date(2025, 8, 22), ev["FOMC"])   # votação por escrito excluída

    def test_full_study_runs(self):
        rows, days = v.build_rows()
        self.assertGreater(len(days), 500)
        train, test, _ = v.split(rows, days)
        self.assertTrue(max(r["day"] for r in train) < min(r["day"] for r in test))


class FomcFilterInEAs(unittest.TestCase):
    def test_both_eas_block_entries_on_fomc_days(self):
        fomc = [r["data"].replace("-", ".") for r in csv.DictReader(open(ROOT / "dados_teste" / "eventos_politica_monetaria.csv"))
                if r["evento"] == "FOMC" and r["data"] != "2025-08-22"]
        for ea in ("B3AI_SCALPER_VWAP.mq5", "B3AI_NOISE_AREA.mq5"):
            src = (ROOT / "mql5" / ea).read_text(encoding="utf-8")
            self.assertIn("InpFiltroFOMC      = true", src)
            self.assertIn('InpFOMCBloqueioDe  = "14:30"', src)
            self.assertIn("if(BloqueioFOMC())", src)
            self.assertLess(src.index("bool BloqueioFOMC()"), src.index("if(BloqueioFOMC())"))
            for d in fomc + ["2027.01.27", "2027.11.17"]:
                self.assertIn(f'"{d}"', src, (ea, d))
            self.assertNotIn('"2025.08.22"', src)


if __name__ == "__main__":
    unittest.main()
