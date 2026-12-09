"""Testes das ferramentas PAPER (somente biblioteca padrão).

    python -m unittest discover -s b3_mt5_paper/tests -v
"""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import analisar_paper_trades as apt  # noqa: E402
import verificar_paper_only as vpo  # noqa: E402

SAFE_EA = r'''
// Nada de OrderSend aqui: só comentários citam "CTrade".
/* trade.Buy(1); PositionClose(ticket); */
input bool   InpPaperOnly = true;
input double InpStopAtrMult = 1.2;
string msg = "OrderSend proibido; CTrade proibido";
void OnTick()
{
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   if(PositionsTotal() > 0) Print("posição REAL aberta na conta - EA não toca nela");
   SimBuy(ask);           // função PAPER própria, não é Buy(
   g_paper.SellSim(ask);  // método próprio
}
'''


class VerificarPaperOnly(unittest.TestCase):
    def test_safe_ea_passes(self):
        findings, paper = vpo.audit(SAFE_EA)
        self.assertEqual(paper, "true")
        self.assertEqual(findings, [])

    def test_detects_each_execution_call(self):
        bad = [
            "MqlTradeRequest r; MqlTradeResult s; OrderSend(r, s);",
            "OrderSendAsync(r, s);",
            "#include <Trade\\Trade.mqh>",
            "CTrade trade;",
            "trade.Buy(1.0, _Symbol);",
            "trade.PositionClose(_Symbol);",
            "m.SellLimit(1, 100);",
            "Buy(1);",
            '#import "kernel32.dll"',
            "ShellExecuteW(0, 0, 0, 0, 0, 0);",
        ]
        for line in bad:
            with self.subTest(line=line):
                findings, _ = vpo.audit("input bool InpPaperOnly = true;\n" + line)
                self.assertTrue(findings, line)
                self.assertEqual(findings[0].line, 2)

    def test_paper_flag_missing_or_false(self):
        self.assertTrue(vpo.audit("void OnTick(){}")[0])
        findings, paper = vpo.audit("input bool InpPaperOnly = false;")
        self.assertEqual(paper, "false")
        self.assertIn("false", findings[0].reason)

    def test_line_numbers_survive_block_comments(self):
        src = "input bool InpPaperOnly = true;\n/* a\nb\nc */\nOrderSend(r,s);"
        self.assertEqual(vpo.audit(src)[0][0].line, 5)

    def test_cli_reads_utf16_file_and_sets_exit_code(self):
        with tempfile.TemporaryDirectory() as d:
            ok = Path(d) / "ok.mq5"
            ok.write_bytes(b"\xff\xfe" + SAFE_EA.encode("utf-16-le"))
            bad = Path(d) / "bad.mq5"
            bad.write_text("input bool InpPaperOnly = true;\nCTrade t;", encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(vpo.main([str(ok)]), 0)
                self.assertEqual(vpo.main([str(bad)]), 1)
                self.assertEqual(vpo.main([str(Path(d) / "nao_existe.mq5")]), 2)


CSV_PT = """\
data_entrada;data_saida;direcao;entrada;saida;stop_pontos;pontos
2026.12.01 10:01;2026.12.01 10:31;BUY;130000;130150;100;150
2026.12.01 11:00;2026.12.01 11:10;SELL;130200;130300;100;-100
2026.12.02 10:02;2026.12.02 10:32;BUY;131000;131030;120;30
"""


class AnalisarPaperTrades(unittest.TestCase):
    def load(self, text, **cols):
        return apt.load_trades(text, {k: cols.get(k) for k in apt.CANDIDATES})

    def test_detects_columns_and_days(self):
        trades, warnings = self.load(CSV_PT)
        self.assertEqual(len(trades), 3)
        self.assertEqual(trades[0].day, "2026-12-01")
        self.assertIn("pontos=pontos", warnings[0])
        self.assertIn("data=data_saida", warnings[0])
        self.assertAlmostEqual(trades[0].r_gross, 1.5)

    def test_gross_without_costs(self):
        trades, _ = self.load(CSV_PT)
        rep = apt.analyze(trades, 0.20, 0.0, 0.0)
        self.assertAlmostEqual(rep.gross_pts, 80)
        self.assertAlmostEqual(rep.net_brl, 16.0)       # 80 pts × R$0,20
        self.assertEqual(rep.days, 2)
        self.assertTrue(any("BRUTO" in w for w in rep.warnings))
        self.assertTrue(rep.verdict.startswith("INCONCLUSIVO"))

    def test_costs_and_slippage(self):
        trades, _ = self.load(CSV_PT)
        rep = apt.analyze(trades, 0.20, 1.0, 5.0)
        # cada negócio perde 10 pts (2 × 5) = R$2 + R$1 de custo
        self.assertAlmostEqual(rep.net_pts, 50)
        self.assertAlmostEqual(rep.costs_brl, 3.0)
        self.assertAlmostEqual(rep.net_brl, 16.0 - 3 * 3.0)
        # R líquido do 1º negócio: (150 − 10 − 5 pts de custo) / 100
        self.assertAlmostEqual(rep.expectancy_r, ((135 / 100) + (-115 / 100) + (15 / 120)) / 3)
        self.assertAlmostEqual(rep.max_dd_brl, 23.0)    # +27, depois −23
        self.assertEqual(rep.max_loss_streak, 1)

    def test_contracts_scale_pnl_and_costs(self):
        text = "date,points,contracts\n2026-12-01,100,3\n"
        trades, _ = self.load(text)
        rep = apt.analyze(trades, 0.20, 2.0, 0.0)
        self.assertAlmostEqual(rep.net_brl, 100 * 0.2 * 3 - 6.0)

    def test_decimal_comma_and_brazilian_date(self):
        text = "Data;Resultado Pontos\n09/12/2026;-12,5\n10/12/2026;1.002,5\n"
        trades, _ = self.load(text, pontos="Resultado Pontos")
        self.assertEqual([t.gross_pts for t in trades], [-12.5, 1002.5])
        self.assertEqual(trades[0].day, "2026-12-09")

    def test_points_rebuilt_from_r_and_risk(self):
        trades, _ = self.load("time,r,risk_points\n2026.12.01 10:00,1.5,100\n2026.12.01 11:00,-1,100\n")
        self.assertEqual([t.gross_pts for t in trades], [150, -100])

    def test_missing_result_column_is_error(self):
        with self.assertRaises(SystemExit):
            self.load("data;direcao\n2026.12.01;BUY\n")

    def test_verdicts(self):
        win = [apt.Trade(f"2026-11-{d:02d}", 50 + (d % 3), 1, 100, None) for d in range(1, 31)]
        self.assertTrue(apt.analyze(win, 0.2, 0, 0).verdict.startswith("POSITIVO"))
        lose = [apt.Trade(f"2026-11-{d:02d}", -50 - (d % 3), 1, 100, None) for d in range(1, 31)]
        self.assertTrue(apt.analyze(lose, 0.2, 0, 0).verdict.startswith("NEGATIVO"))
        mixed = [apt.Trade(f"2026-11-{d:02d}", 100 if d % 2 else -100, 1, 100, None) for d in range(1, 31)]
        self.assertIn("inclui zero", apt.analyze(mixed, 0.2, 0, 0).verdict)
        few_days = [apt.Trade("2026-11-01", 50, 1, 100, None)] * 40
        self.assertIn("pregões", apt.analyze(few_days, 0.2, 0, 0).verdict)
        self.assertTrue(apt.analyze([], 0.2, 0, 0).verdict.startswith("SEM"))

    def test_cli_end_to_end_utf16(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "B3AI_PAPER_TRADES.csv"
            p.write_bytes(b"\xff\xfe" + CSV_PT.encode("utf-16-le"))
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = apt.main([str(p), "--custo-rt", "1", "--slippage", "5"])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("Negócios: 3", out)
            self.assertIn("R$ +7,00", out)
            self.assertIn("VEREDITO: INCONCLUSIVO", out)


if __name__ == "__main__":
    unittest.main()
