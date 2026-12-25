"""Ações mundo: regra sem olhar o futuro, saída conservadora, trava de conta demo e ciclo de ordem com um MT5 falso."""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import acoes_mundo as am  # noqa: E402

DIA0 = 1_790_000_000 // 86400


def dia(k):
    return am.datetime.fromtimestamp((DIA0 + k) * 86400, am.timezone.utc).strftime("%Y-%m-%d")


def serie(n=30, explode=28):
    bars = [am.Bar(dia(k), 100, 101, 99, 100, 1000) for k in range(n)]
    bars[explode] = am.Bar(dia(explode), 100, 108.5, 100, 108, 5000)
    for k in range(explode + 1, n):
        bars[k] = am.Bar(dia(k), 108, 109, 107.5, 108.2, 900)
    return bars


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO, SYMBOL_TRADE_MODE_FULL, TIMEFRAME_D1 = 0, 4, 16408
    TRADE_ACTION_DEAL, ORDER_TYPE_BUY, ORDER_TYPE_SELL, ORDER_TIME_GTC = 1, 0, 1, 0
    ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN = 0, 1, 2
    TRADE_RETCODE_DONE, TRADE_RETCODE_DONE_PARTIAL = 10009, 10010

    def __init__(self, demo=True, bars=None, outras=()):
        self.demo, self.bars, self.enviadas, self.pos, self.ms = demo, bars or serie(), [], list(outras), 0
        self.info = NS(name="XYZ.US", path="Shares\\US\\XYZ.US", trade_mode=4, visible=True, digits=2, trade_tick_size=0.01,
                       trade_tick_value=0.01, volume_step=1.0, volume_min=1.0, volume_max=10000.0, filling_mode=2)

    def account_info(self):
        return NS(trade_mode=0 if self.demo else 2, equity=11000.0, margin_free=11000.0, server="x", currency="USD")

    def symbols_get(self):
        return [self.info]

    def symbol_info(self, _):
        return self.info

    def symbol_select(self, *_):
        return True

    def symbol_info_tick(self, _):
        self.ms += 1
        return NS(bid=108.1, ask=108.2, time_msc=self.ms)

    def copy_rates_from_pos(self, _n, _tf, _i, n):
        return [dict(time=(DIA0 + k) * 86400, open=b.o, high=b.h, low=b.l, close=b.c, real_volume=0, tick_volume=b.v)
                for k, b in enumerate(self.bars)][-n:]

    def positions_get(self):
        return self.pos

    def order_send(self, req):
        self.enviadas.append(req)
        return NS(retcode=self.TRADE_RETCODE_DONE, comment="")

    def shutdown(self):
        pass


class RegraTest(unittest.TestCase):
    r = am.Regra()

    def test_sinal_so_na_explosao_e_sem_futuro(self):
        b = serie()
        self.assertEqual([i for i in range(30) if am.sinal(b, i, self.r) is not None], [28])
        self.assertEqual(am.sinal(b[:29], 28, self.r), am.sinal(b, 28, self.r))

    def test_stop_vence_alvo_no_mesmo_dia(self):
        b = [am.Bar("2026-01-01", 100, 120, 90, 100, 1)]
        self.assertEqual(am.saida(b, 0, self.r), (0, 100 * (1 - self.r.stop), "stop"))

    def test_gap_abaixo_do_stop_sai_na_abertura(self):
        b = [am.Bar("2026-01-01", 100, 101, 99, 100, 1), am.Bar("2026-01-02", 80, 85, 79, 84, 1)]
        self.assertEqual(am.saida(b, 0, self.r), (1, 80, "stop"))

    def test_prazo_e_operacao_incompleta(self):
        b = [am.Bar(dia(k), 100, 101, 99, 100.5, 1) for k in range(40)]
        self.assertEqual(am.saida(b, 0, self.r), (self.r.prazo - 1, 100.5, "prazo"))
        self.assertIsNone(am.saida(b[:2], 0, self.r))

    def test_carteira_conserva_o_capital(self):
        b = [am.Bar(dia(k), 100, 100, 100, 100, 1) for k in range(10)]
        t = am.Trade("A", dia(1), dia(3), 0.10, "alvo", 1.0, 1, 3)
        c = am.carteira({"A": ("x", b)}, [t], 1000, 5, [x.dia for x in b])
        self.assertAlmostEqual(c["final"], 1020)

    def test_juros_por_noite(self):
        b = [am.Bar(dia(k), 100, 100, 100, 100, 1) for k in range(40)]
        self.assertAlmostEqual(am.liquido("america", b, 0, 36, 100, 0.0365), -0.003 - 0.0036)

    def test_simbolos(self):
        self.assertEqual(am.simbolo_yahoo("HKEX:700", "hongkong"), "0700.HK")
        self.assertEqual(am.simbolo_yahoo("NYSE:BRK.B", "america"), "BRK-B")
        self.assertIsNone(am.simbolo_yahoo("OTC:ABC", "america"))


class MT5Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        antigo = am.DIARIO
        am.DIARIO = os.path.join(self.tmp.name, "d.csv")
        self.addCleanup(setattr, am, "DIARIO", antigo)

    def ciclos(self, m, enviar=True, n=3):
        r, rel, ten = am.Regra(), {}, set()
        a = NS(vagas=5, spread_max=0.004, desvio_max=0.01, enviar=enviar)
        with contextlib.redirect_stdout(io.StringIO()):
            for _ in range(n):
                am.gerir(m, r, enviar, rel)
                am.entrar(m, am.procurar(m, r), r, a, rel, ten)

    def test_compra_uma_vez_sem_alavancagem_com_stop_e_alvo(self):
        m, r = FakeMT5(), am.Regra()
        self.ciclos(m)
        self.assertEqual(len(m.enviadas), 1)
        q = m.enviadas[0]
        self.assertEqual((q["volume"], q["sl"], q["tp"]), (20.0, round(108.2 * (1 - r.stop), 2), round(108.2 * (1 + r.alvo), 2)))
        self.assertLessEqual(q["volume"] * 108.2, 11000 / 5)

    def test_perp_e_24h_ficam_fora(self):
        cam = "Markets\\Stocks\\USA\\"
        self.assertTrue(am.e_acao(NS(name="MMM.US", path=cam + "MMM.US")))
        self.assertFalse(am.e_acao(NS(name="TSLA.US-PERP", path="Markets\\Perp CFDs\\Stocks\\TSLA.US-PERP")))
        self.assertFalse(am.e_acao(NS(name="MMM.US-24", path=cam + "MMM.US-24")))

    def test_volume_real_e_de_ticks_nao_se_misturam(self):
        m = FakeMT5()
        linhas = m.copy_rates_from_pos("", 0, 0, 30)
        linhas[3]["real_volume"] = 9e9
        m.copy_rates_from_pos = lambda *_: linhas
        self.assertEqual(am.velas(m, "XYZ.US", 30)[3].v, 1000)

    def test_ensaio_nao_envia(self):
        m = FakeMT5()
        self.ciclos(m, enviar=False)
        self.assertEqual(m.enviadas, [])

    def test_conta_real_recusada(self):
        m = FakeMT5(demo=False)
        with self.assertRaises(SystemExit):
            self.ciclos(m)
        self.assertEqual(m.enviadas, [])

    def test_nao_entra_no_proprio_dia_do_sinal(self):
        m = FakeMT5(bars=serie(29, 28))
        self.ciclos(m)
        self.assertEqual(m.enviadas, [])

    def test_prazo_fecha_so_as_proprias(self):
        calmo = [am.Bar(dia(k), 100, 101, 99, 100, 1000) for k in range(60)]
        p = lambda t, mg: NS(magic=mg, symbol="XYZ.US", ticket=t, time=(DIA0 + 5) * 86400, volume=3.0)  # noqa: E731
        m = FakeMT5(bars=calmo, outras=[p(1, am.MAGICO), p(2, 999)])
        self.ciclos(m, n=2)
        self.assertEqual({q["position"] for q in m.enviadas}, {1})


if __name__ == "__main__":
    unittest.main()
