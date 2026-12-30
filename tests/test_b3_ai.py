"""B3 AI — testes offline (sem rede): estatística, modelos, notícias, mercado, relatório e memória."""

import math
import os
import random
import tempfile
import unittest

from b3_ai import market_b3, model as M, news_ai, report, stats as st
from b3_ai.data import news as news_data, yahoo
from b3_ai.memory import Memory

DAY = 86400


def synth_daily(n=900, seed=1, drift=0.0, lead=None, beta=0.0, start=1_600_000_000):
    """Barras diárias sintéticas; com `lead`, o retorno acompanha o de outra série (beta) no mesmo dia."""
    rnd = random.Random(seed)
    bars, c = [], 100.0
    for i in range(n):
        r = rnd.gauss(drift, 0.012)
        if lead is not None and i > 0:
            r += beta * (lead[i][4] / lead[i - 1][4] - 1)
        o = c
        c = c * (1 + r)
        bars.append((start + i * DAY, o, max(o, c) * 1.002, min(o, c) * 0.998, c, 1000.0))
    return bars


class StatsTest(unittest.TestCase):
    def test_phi_inverse_roundtrip(self):
        for p in (0.03, 0.2, 0.5, 0.77, 0.97):
            self.assertAlmostEqual(st.phi(st.phi_inv(p)), p, places=6)

    def test_ridge_recovers_coefficients(self):
        rnd = random.Random(3)
        xs = [[rnd.gauss(0, 1), rnd.gauss(0, 1)] for _ in range(500)]
        ys = [2 * a - 3 * b + rnd.gauss(0, 0.01) for a, b in xs]
        b = st.ridge(xs, ys, lam=1e-6)
        self.assertAlmostEqual(b[0], 2, places=2)
        self.assertAlmostEqual(b[1], -3, places=2)

    def test_logistic_learns_signal(self):
        rnd = random.Random(5)
        xs = [[rnd.gauss(0, 1)] for _ in range(1500)]
        ys = [1 if rnd.random() < 1 / (1 + math.exp(-1.5 * x[0])) else 0 for x in xs]
        w = st.logistic_fit(xs, ys, lam=0.1)
        self.assertGreater(w[1], 1.0)
        self.assertGreater(st.logistic_predict(w, [2.0]), 0.85)

    def test_rsi_bounds(self):
        self.assertEqual(st.rsi([float(i) for i in range(1, 40)])[-1], 100.0)
        self.assertLess(st.rsi([float(100 - i) for i in range(40)])[-1], 1.0)


class CalibrationTest(unittest.TestCase):
    def test_noise_model_shrinks_to_base_rate(self):
        """Sem sinal real, a calibração fora da amostra precisa devolver ~taxa-base (não inventar probabilidade)."""
        rnd = random.Random(7)
        xs = [[rnd.gauss(0, 1) for _ in range(6)] for _ in range(900)]
        ys = [1 if rnd.random() < 0.5 else 0 for _ in xs]
        m = M.fit_calibrated(xs, ys, [f"f{i}" for i in range(6)], lam=5.0)
        p = M.apply_model(m, [3, -3, 3, -3, 3, -3])["p_up"]
        self.assertLess(abs(p - m["base"]), 0.06)
        self.assertFalse(M.classify(p, m["eval"])["validado"])

    def test_real_signal_is_kept(self):
        rnd = random.Random(8)
        xs = [[rnd.gauss(0, 1)] for _ in range(1200)]
        ys = [1 if rnd.random() < 1 / (1 + math.exp(-1.2 * x[0])) else 0 for x in xs]
        m = M.fit_calibrated(xs, ys, ["sinal"], lam=1.0)
        self.assertGreater(m["eval"]["k"], 0.6)
        self.assertGreater(m["eval"]["hit"], 0.6)
        self.assertGreater(M.apply_model(m, [2.0])["p_up"], 0.75)
        self.assertTrue(M.classify(0.8, m["eval"])["validado"])

    def test_bands_sum_to_one(self):
        b = M.bands(0.62, 0.01)
        self.assertAlmostEqual(b["alta_forte"] + b["alta"] + b["queda"] + b["queda_forte"], 1.0, places=9)
        self.assertAlmostEqual(b["alta_forte"] + b["alta"], 0.62, places=9)


class DailyModelTest(unittest.TestCase):
    def test_fair_value_recovers_beta_and_date_mapping(self):
        lead = synth_daily(seed=11)
        tgt = synth_daily(seed=12, lead=lead, beta=0.8)
        d = M.DailyData(tgt, {"ES": lead}, {"ES": "pct"})
        implied, betas, r2 = M.rolling_betas(d)
        self.assertAlmostEqual(betas["ES"], 0.8, delta=0.2)
        self.assertGreater(r2, 0.2)
        res = M.build_daily(d, synth_daily(seed=13), d, True)
        self.assertIn(1, res["models"])
        self.assertIsNotNone(res["feats"][-1])
        # futuro americano abre na noite anterior: 23:00 UTC de quinta pertence ao pregão de sexta
        self.assertEqual(M.bar_date(1794524400.0), "2026-11-13")

    def test_fresh_foreign_info_after_local_close(self):
        lead = synth_daily(seed=21)
        tgt = synth_daily(seed=22)[:-1]          # o exterior tem um dia a mais que o alvo
        d = M.DailyData(tgt, {"ES": lead}, {"ES": "pct"})
        self.assertAlmostEqual(d.fresh["ES"], lead[-1][4] / lead[-2][4] - 1, places=9)


class IntradayModelTest(unittest.TestCase):
    def test_builds_models_per_horizon(self):
        rnd = random.Random(31)
        bars, c, ts = [], 100000.0, 1_700_000_000
        for day in range(12):
            for i in range(108):
                o = c
                c *= 1 + rnd.gauss(0, 0.0006)
                bars.append((ts + day * DAY + i * 300, o, max(o, c) + 5, min(o, c) - 5, c, 100.0))
        r = M.build_intraday(bars, bars, bars, 5, {"5 min": 1, "10 min": 2})
        self.assertEqual(set(r["models"]), {"5 min", "10 min"})
        self.assertEqual(len(r["f"]["feats"][-1]), len(M.FEATURES_I))
        p = M.apply_model(r["models"]["5 min"], r["f"]["feats"][-1])["p_up"]
        self.assertTrue(0.3 < p < 0.7)       # passeio aleatório: nada de probabilidade extrema


class NewsTest(unittest.TestCase):
    def test_classify_direction(self):
        k = [c[0] for c in news_ai.classify("Fed signals rate hike in December as inflation stays hot")]
        self.assertIn("fed_duro", k)
        k = [c[0] for c in news_ai.classify("Copom corta Selic em 0,5 ponto")]
        self.assertIn("copom_corte", k)
        self.assertEqual(news_ai.classify("Mega-Sena acumula e vai a R$ 34 milhões"), [])

    def test_opposite_polarity_cancels(self):
        k = [c[0] for c in news_ai.classify("Petróleo sobe após cair na véspera")]
        self.assertNotIn("petroleo_alta", k)
        self.assertNotIn("petroleo_queda", k)

    def test_scores_follow_headlines(self):
        now = 1_800_000_000.0
        mk = lambda t, sc: {"title": t, "source": "x", "link": "", "ts": now - 3600, "scope": sc}  # noqa: E731
        bad = news_ai.analyze([mk("Fed raises rates again, hawkish Powell", "INT"), mk("Risco fiscal aumenta com rombo nas contas públicas", "BR")], now)
        good = news_ai.analyze([mk("Fed cuts rates, dovish Powell", "INT"), mk("Estrangeiros: entrada recorde de fluxo na bolsa", "BR")], now)
        self.assertLess(bad["diario"]["score_ibov"], 0)
        self.assertGreater(bad["diario"]["score_dolar"], 0)
        self.assertGreater(good["diario"]["score_ibov"], 0)

    def test_rss_parser(self):
        xml = ("<rss><channel><item><title>Ibovespa sobe 1% - Valor</title><link>https://x/y</link>"
               "<pubDate>Sun, 15 Nov 2026 11:36:52 GMT</pubDate><source url='u'>Valor</source></item></channel></rss>")
        it = news_data.parse_rss(xml, "BR")
        self.assertEqual(it[0]["title"], "Ibovespa sobe 1%")
        self.assertEqual(it[0]["source"], "Valor")


class MarketTest(unittest.TestCase):
    def test_breadth_and_fractional_dedup(self):
        row = lambda n, c, v, sec="Finance": {"name": n, "description": n, "close": 10.0, "change": c, "Value.Traded": v,  # noqa: E731
                                              "sector": sec, "type": "stock", "subtype": "common", "SMA50": 9.0, "SMA200": 11.0}
        out = market_b3.process([row("AAAA3", 2.0, 5e6), row("AAAA3F", 2.0, 5e6), row("BBBB4", -1.0, 9e6), row("CCCC3", 5.0, 100.0)])
        s = out["resumo"]
        self.assertEqual(len(out["papeis"]), 3)             # fracionário removido
        self.assertEqual((s["altas"], s["quedas"], s["liquidas"]), (1, 1, 2))   # ilíquido fora da amplitude
        self.assertEqual(s["setores"][0]["setor"], "Financeiro")


class MemoryTest(unittest.TestCase):
    def test_bars_accumulate_and_scoreboard(self):
        with tempfile.TemporaryDirectory() as d:
            m = Memory(os.path.join(d, "t.db"))
            m.merge_bars("W", "5", [(1.0, 1, 1, 1, 1, 1), (2.0, 1, 1, 1, 2, 1)])
            self.assertEqual(len(m.merge_bars("W", "5", [(2.0, 1, 1, 1, 3, 1), (3.0, 1, 1, 1, 4, 1)])), 3)
            m.record("WIN", "Diário", "2026-01-02", 100.0, 0.6)
            m.record("WIN", "Diário", "2026-01-03", 100.0, 0.4)
            m.resolve("WIN", "Diário", "2026-01-02", 101.0, 100.0)   # previu alta, subiu → acerto
            m.resolve("WIN", "Diário", "2026-01-03", 101.0, 100.0)   # previu queda, subiu → erro
            sb = m.scoreboard()[0]
            self.assertEqual((sb["n"], sb["acerto"]), (2, 0.5))
            m.close()


class YahooTest(unittest.TestCase):
    def test_parse_chart_skips_nulls(self):
        p = {"chart": {"result": [{"timestamp": [1, 2], "indicators": {"quote": [{"open": [1, None], "high": [2, 2], "low": [1, 1],
                                                                                       "close": [1.5, 2], "volume": [10, 10]}]}}]}}
        self.assertEqual(yahoo.parse_chart(p), [(1.0, 1.0, 2.0, 1.0, 1.5, 10.0)])


class ReportTest(unittest.TestCase):
    def test_report_renders_big_numbers(self):
        row = {"horizonte": "Diário", "tipo": "diario", "alvo": "seg 16/11", "p_alta": 0.58, "p_queda": 0.42, "base": 0.51, "k": 0.7,
               "oos_n": 800, "oos_acerto": 0.54, "oos_acerto_conv": 0.56, "oos_n_conv": 100, "amostra": 1400, "motivos": [],
               "faixas": M.bands(0.58, 0.02), "sigma_pct": 2.0, "faixa_min": 170000.0, "faixa_max": 178000.0, "ref": 174000.0,
               "nota": "", "ajuste_exterior": 0.0, "sinal": "VIÉS DE ALTA", "validado": True, "confianca": "validada"}
        lv = {k: 1.0 for k in ("pivot", "r1", "r2", "s1", "s2", "max_ant", "min_ant", "fech_ant", "atr14", "rsi14", "mm20", "mm50", "mm200", "max20", "min20")}
        conf = {"implicito": 0.1, "realizado": 0.7, "descolamento": 0.6, "descolamento_sigma": 0.4, "r2": 0.12, "fatores": [],
                "pos_fechamento": [], "pos_fechamento_total": 0.0, "leitura": "ok", "data": "2026-11-13"}
        s = {"atualizado": 1794756548.0, "pregao": "2026-11-13", "mercado_aberto": False, "atraso": "15 min", "leitura": ["x"],
             "ativos": {"WIN": {"nome": "Mini Índice (WIN)", "preco": 174230.0, "var": 0.76, "max": 1.0, "min": 1.0, "sigma_dia_pct": 2.4,
                                "prob": [row], "confronto": conf, "niveis": lv, "intraday": None}},
             "cotacoes": [], "brasil_ny": [], "b3": None, "bcb": {}, "noticias": None, "placar": [], "aviso_legal": "aviso"}
        md = report.markdown(s)
        self.assertIn("**58%**", md)
        self.assertIn("**42%**", md)
        self.assertIn("<table>", report.to_html(s))


if __name__ == "__main__":
    unittest.main()


class NewFeaturesTest(unittest.TestCase):
    """Faixa de 80 %, persistência do dia, estudo de evento, alertas, agenda, tendência e reversão."""

    def test_band80_covers_about_80_percent(self):
        rnd = random.Random(41)
        b = M.band80([abs(rnd.gauss(0, 1)) for _ in range(4000)])
        self.assertAlmostEqual(b["mult"], 1.2816, delta=0.08)
        self.assertAlmostEqual(b["cobertura"], 0.80, delta=0.04)

    def test_event_study_measures_shock_days(self):
        lead = synth_daily(seed=51)
        tgt = synth_daily(seed=52, lead=lead, beta=1.5)
        d = M.DailyData(tgt, {"ES": lead}, {"ES": "pct"})
        ev = M.event_study(d, d.x["ES"], -1)
        self.assertGreater(ev["n"], 15)
        self.assertLess(ev["dia_pct_alta"], 0.25)       # exterior desaba → alvo cai no mesmo dia
        self.assertLess(ev["dia_media"], 0)

    def test_alert_fires_only_above_threshold(self):
        from b3_ai import alerts
        mk = lambda p, tipo="abertura": {"WIN": {"nome": "Mini Índice", "data": "2026-11-13", "prob": [  # noqa: E731
            {"p_alta": 1 - p, "p_queda": p, "horizonte": "Abertura", "tipo": tipo, "alvo": "a", "confianca": "c", "nota": ""}]}}
        self.assertEqual(alerts.from_rows(mk(0.95, "sessao")), [])            # "Fecho de hoje" não vira aviso no topo
        many = [{"ativo": "WIN", "prob": 0.84, "titulo": "Mini Índice: emergentes em queda — x", "texto": "t."},
                {"ativo": "WIN", "prob": 0.93, "titulo": "Mini Índice: dólar disparando — y", "texto": "t."},
                {"ativo": "WDO", "prob": 0.88, "titulo": "Mini Dólar: emergentes em queda — z", "texto": "t."}]
        best = alerts.strongest_shock(many)
        self.assertEqual(sorted((b["ativo"], b["prob"]) for b in best), [("WDO", 0.88), ("WIN", 0.93)])
        self.assertIn("emergentes em queda", next(b for b in best if b["ativo"] == "WIN")["texto"])
        self.assertEqual(alerts.from_rows(mk(0.60)), [])
        self.assertEqual(alerts.from_rows(mk(0.80))[0]["nivel"], "ATENÇÃO")
        a = alerts.from_rows(mk(0.93))[0]
        self.assertEqual((a["nivel"], a["lado"]), ("ATENÇÃO", -1))           # abertura: o gap já abre com o movimento, não é entrada
        row = mk(0.93, "diario")
        self.assertEqual(alerts.from_rows(row)[0]["nivel"], "ATENÇÃO")        # sem validação fora da amostra: nunca 🚨
        row["WIN"]["prob"][0]["validado"] = True
        a = alerts.from_rows(row)[0]
        self.assertEqual((a["nivel"], a["lado"]), ("ALERTA", -1))

    def test_fomc_calendar_parser(self):
        from b3_ai.data import calendar as cal
        html_text = ('<h4>2026 FOMC Meetings</h4><div class="fomc-meeting__month col"><strong>December</strong></div>'
                     '<div class="fomc-meeting__date col">8-9*</div><div class="fomc-meeting__month"><strong>Apr/May</strong></div>'
                     '<div class="fomc-meeting__date">30-1</div><h4>2027 FOMC Meetings</h4>')
        self.assertEqual(cal.parse_fomc(html_text), [{"data": "2026-05-01", "projecoes": False}, {"data": "2026-12-09", "projecoes": True}])
        self.assertEqual(cal.first_fridays(__import__("datetime").date(2026, 11, 15), 2), ["2026-12-04"])
        self.assertEqual(cal.first_fridays(__import__("datetime").date(2026, 12, 20), 2), ["2027-01-08"])     # 01/01 é feriado

    def test_analyst_and_company_headlines(self):
        v = news_ai.analyst_view({"title": "BTG eleva recomendação de Vale (VALE3) para compra", "source": "Valor", "link": "", "ts": 0})
        self.assertEqual((v["casa"], v["tom"], v["ticker"]), ("BTG", 1, "VALE3"))
        c = news_ai.company_news({"title": "CSN (CSNA3) despenca 12% após balanço", "source": "x", "link": "", "ts": 0})
        self.assertEqual((c["ticker"], c["tom"]), ("CSNA3", -1))
        self.assertEqual(news_ai.classify("AMD soars amid Nvidia turmoil"), [])       # "turmoil" não é petróleo
        self.assertLess(news_ai.headline_weight("Guru warns stocks could crash?", "Blog"), news_ai.headline_weight("Fed raises rates", "Reuters"))

    def test_trend_and_reversal(self):
        from b3_ai import technical as T
        up = [(1_600_000_000 + i * DAY, 100 + i, 101 + i, 99 + i, 100.5 + i, 1.0) for i in range(80)]
        tr = {t["prazo"]: t["tendencia"] for t in T.trends(up, [])}
        self.assertEqual((tr["Semana"], tr["Mês"]), ("ALTA", "ALTA"))
        # esticada forte para cima e depois uma barra que fecha abaixo da mínima anterior → reversão para baixo
        bars, c = [], 1000.0
        for i in range(60):
            o = c
            c += 0.2 if i < 40 else 6.0
            bars.append((1_700_000_000 + i * 300, o, c + 0.5, o - 0.5, c, 10.0))
        bars.append((bars[-1][0] + 300, c, c + 0.5, c - 12, c - 10, 10.0))
        x = T.extremes(bars)
        self.assertEqual(x["state"][-2], 1)
        self.assertEqual(x["signal"][-1], -1)
        self.assertIn("PARA BAIXO", T.reversal_read(bars)["rotulo"])


class OpinionTest(unittest.TestCase):
    def test_opinion_is_local_and_reads_trend(self):
        from b3_ai import opinion
        lv = {k: 100.0 for k in ("pivot", "r1", "r2", "s1", "s2", "max_ant", "min_ant", "fech_ant", "atr14", "rsi14", "mm20", "mm50", "mm200", "max20", "min20")}
        row = {"horizonte": "Diário", "alvo": "seg", "p_alta": 0.5, "p_queda": 0.5, "sinal": "NEUTRO", "validado": True,
               "f80_min": 90.0, "f80_max": 110.0, "f80_cobertura": 0.82}
        conf = {"leitura": "em linha.", "pos_fechamento": [], "pos_fechamento_total": 0.0, "implicito": 0, "realizado": 0,
                "descolamento": 0, "descolamento_sigma": 0, "r2": 0.1, "fatores": []}
        s = {"ok": True, "atualizado": 1794756548.0, "cotacoes": [], "sintese": {"rotulo": "SINAIS DIVIDIDOS", "alta": 1, "queda": 3, "neutro": 1, "lado": 0},
             "ativos": {"WIN": {"nome": "Mini Índice", "preco": 100.0, "var": 0.5, "max": 1, "min": 1, "sigma_dia_pct": 1, "niveis": lv,
                                "prob": [row], "confronto": conf,
                                "tendencias": [{"prazo": "Semana", "tendencia": "ALTA"}, {"prazo": "Mês", "tendencia": "BAIXA"}]}}}
        r = opinion.build(s)
        self.assertTrue(r["ok"])
        self.assertIn("repique dentro de tendência de baixa", r["texto"])
        self.assertIn("cara-ou-coroa", r["texto"])
        self.assertIn("lado vendedor", r["texto"])
        self.assertIn("DADOS DO PAINEL", opinion.prompt(s))
        self.assertFalse(opinion.build({"ok": False})["ok"])


class FakeMT5:
    """Imitação mínima do módulo MetaTrader5 para testar a leitura sem o terminal."""
    TIMEFRAME_D1, TIMEFRAME_M5, TIMEFRAME_M15 = "D1", "M5", "M15"

    def __init__(self, names=("WIN@", "WDO@", "WINZ26", "IBOV"), ok=True):
        self.names, self.ok, self.shut = set(names), ok, False

    def initialize(self, **kw):
        return self.ok

    def last_error(self):
        return (-6, "Authorization failed")

    def symbol_select(self, sym, enable):
        return sym in self.names

    def symbols_get(self, group=""):
        return [type("I", (), {"name": n})() for n in self.names if n.startswith(group.rstrip("*"))]

    def symbol_info_tick(self, sym):
        return type("T", (), {"time": 1_700_000_000 - 3 * 3600, "last": 174500.0, "bid": 174495.0, "ask": 174505.0})()

    def copy_rates_from_pos(self, sym, tf, start, n):
        if sym not in self.names:
            return None
        return [{"time": 1_700_000_000 - 3 * 3600 + i * 300, "open": 100.0 + i, "high": 101.0 + i, "low": 99.0 + i, "close": 100.5 + i,
                 "tick_volume": 7, "real_volume": 0} for i in range(3)]

    def shutdown(self):
        self.shut = True


class MT5Test(unittest.TestCase):
    def test_reads_bars_in_utc_and_last_price(self):
        from b3_ai.data.mt5 import MT5Feed
        f = MT5Feed(FakeMT5(), env={"MT5_UTC_OFFSET_HOURS": "-3"})
        snap = f.snapshot()
        self.assertEqual(snap["simbolos"], {"WIN": "WIN@", "WDO": "WDO@"})     # nomes do MetaTrader da XP
        self.assertEqual(snap[("WIN", "5")][0], (1_700_000_000.0, 100.0, 101.0, 99.0, 100.5, 7.0))   # servidor (Brasília) → UTC
        self.assertEqual(snap["ticks"]["WIN"]["ultimo"], 174500.0)

    def test_discovers_contract_when_known_names_missing(self):
        from b3_ai.data.mt5 import MT5Feed
        f = MT5Feed(FakeMT5(names=("WINZ26", "WDOZ26")), env={"MT5_UTC_OFFSET_HOURS": "-3"})
        f.connect()
        self.assertEqual(f.symbols, {"WIN": "WINZ26", "WDO": "WDOZ26"})

    def test_clear_error_when_terminal_is_closed(self):
        from b3_ai.data.http import DataError
        from b3_ai.data.mt5 import MT5Feed
        with self.assertRaises(DataError) as cm:
            MT5Feed(FakeMT5(ok=False), env={}).connect()
        self.assertIn("abra o terminal", str(cm.exception))
        with self.assertRaises(DataError):
            MT5Feed(None, env={}).connect() if __import__("b3_ai.data.mt5", fromlist=["_mt5"])._mt5 is None else (_ for _ in ()).throw(DataError("x"))


class AuditTest(unittest.TestCase):
    def test_interval_and_verdict(self):
        from b3_ai import audit
        lo, hi = audit.interval(0.54, 825)
        self.assertAlmostEqual(lo, 0.506, places=3)
        self.assertIn("comprovada", audit.verdict(0.54, 825))
        self.assertIn("não distinguível", audit.verdict(0.52, 800))
        self.assertIn("pior", audit.verdict(0.45, 2000))
        # 12 horizontes testados juntos: 53,7 % em 825 e 52,3 % em 2035 passam sozinhos, mas não na correção
        self.assertIn("indício", audit.verdict(0.537, 825, 12))
        self.assertIn("indício", audit.verdict(0.523, 2035, 12))
        self.assertIn("comprovada", audit.verdict(0.58, 825, 12))

    def test_validado_exige_correcao_multiplos_testes(self):
        self.assertFalse(M.classify(0.6, {"k": 0.5, "hit": 0.523, "n": 2035})["validado"])   # WDO 1 h da auditoria de 30/12
        self.assertFalse(M.classify(0.6, {"k": 0.5, "hit": 0.537, "n": 825})["validado"])
        self.assertTrue(M.classify(0.6, {"k": 0.5, "hit": 0.56, "n": 2000})["validado"])


class MT5ExtrasTest(unittest.TestCase):
    def test_extra_series_only_when_symbol_exists_with_enough_history(self):
        from b3_ai.data.mt5 import MT5Feed

        class Deep(FakeMT5):
            def copy_rates_from_pos(self, sym, tf, start, n):
                if sym not in self.names:
                    return None
                k = 400 if sym in ("IBOV", "FERRO") else 3
                return [{"time": 1_700_000_000 + i * 86400, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "tick_volume": 1, "real_volume": 5}
                        for i in range(k)]

        f = MT5Feed(Deep(names=("WIN$N", "WDO$N", "IBOV", "FERRO", "DI1$N")), env={"MT5_UTC_OFFSET_HOURS": "-3", "MT5_IRON": "FERRO"})
        snap = f.snapshot(["IBOV", "DI", "IRON", "BRENT"])
        self.assertEqual(sorted(snap["extras"]), ["IBOV", "IRON"])     # DI tem histórico curto; BRENT não existe no terminal
        self.assertEqual(snap["simbolos"]["IRON"], "FERRO")
        self.assertNotIn("DI", snap["simbolos"])


class MT5StocksTest(unittest.TestCase):
    def _feed(self, info):
        from b3_ai.data.mt5 import MT5Feed

        class Quotes(FakeMT5):
            def symbol_info(self, sym):
                return info.get(sym)

            def copy_rates_from_pos(self, sym, tf, start, n):
                if sym in ("WIN@", "WDO@"):
                    return FakeMT5.copy_rates_from_pos(self, sym, tf, start, n)
                if sym == "XXXX3":
                    return None                                   # papel que o terminal não tem
                day = 86400
                return [{"time": 1_700_000_000, "open": 10.0, "high": 10.5, "low": 9.9, "close": 10.0, "tick_volume": 1, "real_volume": 100},
                        {"time": 1_700_000_000 + day, "open": 10.1, "high": 10.9, "low": 10.0, "close": 10.5, "tick_volume": 1, "real_volume": 2000}]

        return MT5Feed(Quotes(), env={"MT5_UTC_OFFSET_HOURS": "-3"})

    def test_daily_bar_fallback_change_and_rotation(self):
        f = self._feed({})
        live = f.stocks(["PETR4", "XXXX3", "VALE3"])
        self.assertEqual(sorted(live), ["PETR4", "VALE3"])
        self.assertAlmostEqual(live["PETR4"]["c"], 5.0)           # 10,00 → 10,50
        self.assertEqual((live["PETR4"]["p"], live["PETR4"]["vol"], live["PETR4"]["fonte"]), (10.5, 2000.0, "barra diária"))
        self.assertEqual(f.stocks([], 1), live)                   # sem lista: devolve o que já tem
        f.stocks(["PETR4", "VALE3"], budget_s=0)                  # orçamento zero: não trava nem perde o que já leu
        self.assertEqual(sorted(f._stocks), ["PETR4", "VALE3"])

    def test_terminal_quote_wins_over_stale_daily_bar(self):
        """Caso real (PETR4 na XP): a barra diária veio antiga; o último negócio do terminal é o que vale."""
        newer = 1_700_000_000 + 40 * 86400
        info = {"PETR4": type("I", (), {"last": 45.27, "time": newer, "price_change": 1.34, "session_close": 44.67})(),
                "VALE3": type("I", (), {"last": 0.0, "time": 0})()}
        live = self._feed(info).stocks(["PETR4", "VALE3"])
        self.assertEqual((live["PETR4"]["p"], live["PETR4"]["c"], live["PETR4"]["fonte"]), (45.27, 1.34, "último negócio"))
        self.assertEqual(live["PETR4"]["h"], 45.27)               # barra de outro dia não empresta máxima/mínima
        self.assertEqual(live["VALE3"]["fonte"], "barra diária")  # sem cotação no terminal: cai para a barra
        self.assertGreater(live["PETR4"]["ts"], live["VALE3"]["ts"])


class OpeningTest(unittest.TestCase):
    def test_opening_follows_overnight_leader(self):
        rnd = random.Random(61)
        H = 3600
        tgt, lead, px, lp, t = [], [], 100000.0, 5000.0, 1_700_000_000
        for day in range(140):
            base = t + day * 86400
            for hh in range(9):                                   # pregão do alvo: 9 barras de 1 h
                o = px
                px *= 1 + rnd.gauss(0, 0.001)
                tgt.append((base + hh * H, o, max(o, px), min(o, px), px, 1.0))
            night = rnd.gauss(0, 0.006)                           # o líder anda à noite e o alvo abre seguindo
            for hh in range(24):
                o = lp
                lp *= 1 + (night / 15 if hh >= 9 else rnd.gauss(0, 0.0003))
                lead.append((base + hh * H, o, max(o, lp), min(o, lp), lp, 1.0))
            px *= 1 + 0.8 * night + rnd.gauss(0, 0.0005)
        e = M.opening_study(tgt, lead)
        self.assertGreater(e["n"], 100)
        self.assertGreater(e["acerto"], 0.8)
        self.assertGreater(e["bins"][-1]["acerto"], 0.95)         # movimento grande do líder → abertura quase sempre acompanha
        self.assertAlmostEqual(e["beta"], 0.8, delta=0.15)
        self.assertLess(M.opening_study(tgt, lead, sign=-1)["acerto"], 0.2)


class SimulationTest(unittest.TestCase):
    def test_costs_turn_small_edge_into_loss(self):
        from b3_ai import simulate
        self.assertAlmostEqual(simulate.cost("WDO"), 2 * 0.5 * 10 + simulate.FEE["WDO"])
        r = simulate.summarize("x", "WDO", [1.0, -1.0, 1.0, 1.0] * 20)      # 75 % de acerto, 1 ponto por operação
        self.assertEqual(r["n"], 80)
        self.assertAlmostEqual(r["acerto_bruto"], 0.75)
        self.assertLess(r["liq_medio"], 0)                                   # +R$ 5 de média bruta não paga R$ 12,60 de custo
        self.assertIn("prejuízo", r["veredito"])
        good = simulate.summarize("y", "WIN", [300.0, -100.0] * 40)
        self.assertIn("lucro comprovado", good["veredito"])
        self.assertEqual(good["seq_perdas"], 1)
        self.assertEqual(simulate.summarize("z", "WIN", [])["n"], 0)

    def test_gap_fade_enters_against_the_gap(self):
        from b3_ai import simulate
        rnd = random.Random(71)
        bars, px, t = [], 100000.0, 1_700_000_000
        for day in range(80):
            big = day % 5 == 0                                        # sempre há gaps grandes na janela: os pequenos ficam de fora
            op = px * (1 + (0.02 if big else rnd.gauss(0, 0.001)))           # gap grande para cima...
            cl = op * (1 - 0.01) if big else op * (1 + rnd.gauss(0, 0.002))  # ...que devolve metade até o fechamento
            for i in range(8):
                p0 = op + (cl - op) * i / 8
                p1 = op + (cl - op) * (i + 1) / 8
                bars.append((t + day * 86400 + i * 900, p0, max(p0, p1), min(p0, p1), p1, 1.0))
            px = cl
        res = simulate.gap_fade(bars)
        self.assertGreaterEqual(len(res), 5)
        self.assertTrue(all(x > 0 for x in res))                             # vendeu na abertura, recomprou mais baixo


class PatternsTest(unittest.TestCase):
    def _data(self, planted: bool):
        """Passeio aleatório; com `planted`, depois de 3 quedas seguidas o pregão seguinte sobe em ~80 % das vezes."""
        from b3_ai import patterns
        rnd = random.Random(81)
        bars, c, streak = [], 100.0, 0
        for i in range(1900):
            r = rnd.gauss(0, 0.012)
            if planted and streak >= 3:
                r = abs(r) if rnd.random() < 0.8 else -abs(r)
            streak = streak + 1 if r < 0 else 0
            o = c
            c *= 1 + r
            bars.append((1_500_000_000 + i * DAY, o, max(o, c) * 1.001, min(o, c) * 0.999, c, 1.0))
        d = M.DailyData(bars, {}, {})
        res = M.build_daily(d, [], d, True)
        return patterns.mine(d, res, [b[1] for b in bars], "dólar", True)

    def test_planted_pattern_is_found_and_confirmed(self):
        out = self._data(True)
        hit = [p for p in out["padroes"] if p["condicoes"] == ["3 quedas seguidas"] and p["alvo"] == "fech"]
        self.assertTrue(hit, "o padrão plantado deveria ser confirmado")
        self.assertEqual(hit[0]["direcao"], "alta")
        self.assertGreater(hit[0]["chance"], 0.7)

    def test_pure_noise_confirms_almost_nothing(self):
        out = self._data(False)
        self.assertGreater(out["testados"], 50)
        self.assertLessEqual(out["confirmados"], 3)          # ruído puro: no máximo um punhado por acaso


class GapStateTest(unittest.TestCase):
    def test_gap_today_and_fade_side(self):
        from b3_ai import simulate
        rnd = random.Random(91)
        bars, px, t = [], 100000.0, 1_700_000_000
        for day in range(60):
            op = px * (1 + rnd.gauss(0, 0.002))
            for i in range(8):
                c = op * (1 + rnd.gauss(0, 0.001))
                bars.append((t + day * 86400 + i * 900, op if i == 0 else c, max(op, c), min(op, c), c, 1.0))
            px = bars[-1][4]
        today = bars + [(t + 60 * 86400, px * 1.02, px * 1.021, px * 1.019, px * 1.02, 1.0)]     # hoje abriu 2 % acima
        g = simulate.gap_state(today, True)
        self.assertTrue(g["grande"])
        self.assertEqual(g["lado"], -1)                               # gap de alta → devolução = venda
        self.assertAlmostEqual(g["gap_pct"], 2.0, places=1)
        self.assertTrue(g["fora_da_faixa"])                           # 2 % acima: fora da faixa de ontem
        self.assertIsNone(simulate.gap_state(bars, False))            # pregão fechado: não há gap de hoje
        calm = bars + [(t + 60 * 86400, px * 1.0001, px * 1.0002, px, px * 1.0001, 1.0)]
        self.assertEqual(simulate.gap_state(calm, True)["lado"], 0)   # gap pequeno: sem operação


class OpenSessionTest(unittest.TestCase):
    """Virada da abertura: um alvo ganha a barra do dia antes do outro e o ciclo seguinte não pode estourar."""

    def test_cycle_survives_targets_gaining_today_bar_at_different_times(self):
        import contextlib
        import io
        import tempfile as tf
        import time as _t
        from b3_ai import engine as E

        day0 = int((_t.time() - 3 * 3600) // DAY) * DAY - 899 * DAY + 12 * 3600     # a última barra do WIN é a de HOJE (Brasília)
        full = {"WIN": synth_daily(900, seed=101, start=day0), "WDO": synth_daily(900, seed=102, start=day0)}
        facs = {a.tv: synth_daily(900, seed=200 + i, start=day0) for i, a in enumerate(E.ASSETS)}

        def intraday(seed, upto):
            rnd, out, px = random.Random(seed), [], 1000.0
            for dd_ in range(60, 0, -1):
                base = upto - dd_ * DAY
                for i in range(100):
                    o = px
                    px *= 1 + rnd.gauss(0, 0.0005)
                    out.append((base + i * 300, o, max(o, px), min(o, px), px, 5.0))
            return out

        now = _t.time()
        state = {"WIN": 900, "WDO": 899}                      # o WDO ainda sem a barra de hoje

        def fake_history(reqs, timeout=45.0, delays=None, chunk=12):
            h = {}
            for sym, tfm, _n in reqs:
                key = next((k for k, a in E.TARGETS.items() if a.tv == sym), None)
                if tfm == "1D":
                    h[(sym, tfm)] = full[key][:state[key]] if key else facs.get(sym, [])
                elif tfm in ("5", "15"):
                    bars = intraday(hash(sym) % 1000, now)
                    h[(sym, tfm)] = bars + [(now - 600, bars[-1][4], bars[-1][4], bars[-1][4], bars[-1][4], 1.0)]   # barra fresca: pregão aberto
                else:
                    h[(sym, tfm)] = []
            return h

        orig = (E.tv.fetch_history, E.tv.scan_b3, E.Engine._agenda, E.Engine._focus, E.Engine._bcb)
        E.tv.fetch_history, E.tv.scan_b3 = fake_history, lambda: []
        E.Engine._agenda = lambda self, d: {"eventos": [], "fomc_historico": None, "erros": []}
        E.Engine._focus = E.Engine._bcb = lambda self: {}
        try:
            with tf.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
                e = E.Engine(tmp, with_news=False)
                self.assertTrue(e.cycle()["ok"])
                state["WDO"] = 900                              # agora o WDO também tem a barra do dia
                e._tv_try = 0
                self.assertTrue(e.cycle()["ok"])
                e.mem.close()
        finally:
            E.tv.fetch_history, E.tv.scan_b3, E.Engine._agenda, E.Engine._focus, E.Engine._bcb = orig


class LiveTickTest(unittest.TestCase):
    def test_ticks_are_light_and_never_block(self):
        from b3_ai.data.mt5 import MT5Feed
        f = MT5Feed(FakeMT5(), env={"MT5_UTC_OFFSET_HOURS": "-3"})
        self.assertEqual(f.ticks(), {})                       # ainda não conectou: nada, sem erro
        f.snapshot()
        t = f.ticks()
        self.assertEqual(t["WIN"]["ultimo"], 174500.0)
        self.assertEqual((t["WIN"]["bid"], t["WIN"]["ask"]), (174495.0, 174505.0))
        import threading
        held = threading.Event()
        release = threading.Event()

        def hold():
            with f.lock:
                held.set()
                release.wait(3)

        th = threading.Thread(target=hold)
        th.start()
        held.wait(2)
        self.assertEqual(f.ticks(), {})                       # terminal ocupado por outra leitura: devolve vazio em ~0,5 s
        release.set()
        th.join()


class GapFiltersTest(unittest.TestCase):
    def test_filter_is_chosen_on_first_half_and_checked_on_second(self):
        """Gaps que abrem FORA da faixa da véspera devolvem; os de dentro não. O estudo precisa achar isso sozinho."""
        from b3_ai import simulate
        rnd = random.Random(111)
        bars, px, t = [], 100000.0, 1_700_000_000
        for day in range(330):
            kind = day % 3 if day >= 45 else 9
            wide = day >= 44 and (day + 1) % 3 == 1               # véspera de gap "de dentro": pregão de faixa larga
            if kind == 0:
                op = px * 1.012                                  # gap grande para FORA da faixa de ontem → devolve
                cl = op * (1 - 0.006 + rnd.gauss(0, 0.001))
            elif kind == 1:
                op = px * (1 + rnd.choice((-1, 1)) * 0.010)      # gap do mesmo tamanho, mas DENTRO da faixa larga de ontem → aleatório
                cl = op * (1 + rnd.gauss(0, 0.006))
            else:
                op = px * (1 + rnd.gauss(0, 0.0003))
                cl = op * (1 + rnd.gauss(0, 0.002))
            for i in range(8):
                p0, p1 = op + (cl - op) * i / 8, op + (cl - op) * (i + 1) / 8
                hi, lo = max(p0, p1), min(p0, p1)
                if wide and i == 3:
                    hi, lo = hi * 1.02, lo * 0.98
                bars.append((t + day * 86400 + i * 900, p0, hi, lo, p1, 1.0))
            px = cl
        S = simulate.gap_study("WIN", bars)
        F = S["filtros"]
        self.assertEqual(F["escolhido"], "abriu FORA da faixa da véspera")
        self.assertTrue(F["melhorou"])
        self.assertGreater(F["resultado"]["acerto_bruto"], 0.9)
        W = S["ampliar"]                                        # tabela "para aparecer mais vezes"
        self.assertTrue(W and W[0]["nome"].startswith("sinal forte ATUAL"))
        self.assertTrue(all("por_ano" in r for r in W))
        self.assertGreaterEqual(W[-1]["n"], W[0]["n"])          # ampliar nunca tem menos operações que o atual


class GapAssetsTest(unittest.TestCase):
    def test_portfolio_counts_days_not_trades(self):
        """Dez ações com o mesmo resultado no mesmo dia valem como UM dia, não como dez operações independentes."""
        from b3_ai import simulate
        day = lambda i: {"ts": i * 86400.0, "dia": i, "ret": 0.01 if i % 2 else -0.01, "ctx": 2}   # noqa: E731
        assets = [{"custo": 0.1, "corte": 0.0, "rows": [day(i) for i in range(40)]} for _ in range(10)]
        p = simulate.portfolio(assets, lambda c: c == 2)
        self.assertEqual((p["dias"], p["ops"]), (40, 400))
        self.assertAlmostEqual(p["liq"], -0.1, places=6)                 # média zero menos o custo
        self.assertIn("não distinguível", p["veredito"])
        r = simulate.summarize_pct("x", [0.01] * 40, 0.1)
        self.assertAlmostEqual(r["liq"], 0.9)
        self.assertEqual(simulate.portfolio([], lambda c: True)["dias"], 0)


class GapPreopenTest(unittest.TestCase):
    def test_trigger_price_follows_last_session_direction(self):
        from b3_ai import simulate
        rnd = random.Random(121)
        bars, px, t = [], 100000.0, 1_700_000_000
        for day in range(60):
            op = px * (1 + rnd.gauss(0, 0.002))
            cl = op * (1.01 if day == 59 else 1 + rnd.gauss(0, 0.002))        # último pregão: alta de 1 %
            for i in range(8):
                p0, p1 = op + (cl - op) * i / 8, op + (cl - op) * (i + 1) / 8
                bars.append((t + day * 86400 + i * 900, p0, max(p0, p1), min(p0, p1), p1, 1.0))
            px = cl
        p = simulate.gap_preopen(bars)
        self.assertTrue(p["dia_de_alta"])
        self.assertEqual(p["lado"], -1)                                       # dia de alta → só gap de alta dá sinal → venda
        self.assertGreaterEqual(p["gatilho"], p["maxima"])                    # precisa abrir fora da faixa
        self.assertGreater(p["gap_necessario_pct"], 0)
        # abrir exatamente no gatilho satisfaz as três condições do sinal forte
        today = bars + [(t + 60 * 86400, p["gatilho"] * 1.0001, p["gatilho"] * 1.0002, p["gatilho"], p["gatilho"] * 1.0001, 1.0)]
        g = simulate.gap_state(today, True)
        self.assertTrue(g["grande"] and g["fora_da_faixa"] and g["vespera_na_direcao"])


class NewsThrottleTest(unittest.TestCase):
    def test_google_refusal_keeps_previous_news_and_stops_asking(self):
        from b3_ai.data import news as N
        from b3_ai.data.http import DataError
        calls = []

        def fake(url, **kw):
            calls.append(url)
            raise DataError("HTTP 429 em https://news.google.com/rss/search")

        prev = [{"title": "Ibovespa sobe 1%", "source": "Valor", "link": "", "ts": __import__("time").time() - 3600, "scope": "BR"}]
        orig = N.fetch
        N.fetch = fake
        try:
            items, errs = N.fetch_news(previous=prev, pause=0)
        finally:
            N.fetch = orig
        self.assertEqual([i["title"] for i in items], ["Ibovespa sobe 1%"])          # a leitura anterior não se perde
        self.assertEqual(sum("news.google.com" in c for c in calls), 1)              # parou no primeiro 429 do Google


class BCWatchTest(unittest.TestCase):
    def _mem(self):
        d = tempfile.mkdtemp()
        return Memory(os.path.join(d, "t.db"))

    def test_classify_headlines(self):
        from b3_ai import bc_watch as B
        self.assertEqual(B.classify("Banco Central fará leilão de venda de dólar à vista de US$ 2 bi")["efeito"], -1)
        self.assertEqual(B.classify("BC anuncia leilão de swap cambial tradicional")["tipo"], "swap cambial")
        self.assertEqual(B.classify("BC fará leilão de swap reverso")["efeito"], 1)
        self.assertEqual(B.classify("Banco Central faz leilão de linha com compromisso de recompra")["efeito"], -1)
        self.assertEqual(B.classify("Banco Central anuncia compra de dólares no mercado à vista")["efeito"], 1)
        self.assertIsNone(B.classify("Copom mantém Selic em 13,75%"))
        self.assertIsNone(B.classify("Dólar sobe com cenário fiscal"))
        self.assertEqual(B.classify("Dólar dispara e Banco Central faz leilão de dólares")["efeito"], -1)
        self.assertEqual(B.classify("BC intervém, mas dólar fica acima de R$ 5,90")["efeito"], 0)

    def test_sudden_move_triggers_once_and_is_recorded(self):
        from b3_ai import bc_watch as B
        m = self._mem()
        w = B.Watcher(m)
        w.set_sigma("WDO", 0.0005)                       # 0,05 % por barra de 5 min → ~0,022 % por minuto
        t0 = 1_800_000_000.0
        rnd = random.Random(5)
        for i in range(400):                             # ruído normal: nada dispara
            self.assertIsNone(w.on_tick("WDO", 5700 * (1 + rnd.gauss(0, 0.00003)), t0 + i))
        ev = None
        for j in range(60):                              # queda de 0,3 % em 1 minuto (~13 desvios)
            ev = ev or w.on_tick("WDO", 5700 * (1 - 0.003 * (j + 1) / 60), t0 + 400 + j)
        self.assertIsNotNone(ev)
        self.assertEqual((ev["efeito"], ev["ativo"]), (-1, "WDO"))
        self.assertIsNone(w.on_tick("WDO", 5600, t0 + 470))                       # cooldown: não repete
        for j in range(200):                                                       # +1 e +3 min preenchidos pelos ticks
            w.on_tick("WDO", 5682.9, t0 + 470 + j)
        rec = m.bc_events()[0]
        self.assertIsNotNone(rec["d1"])
        self.assertIsNotNone(rec["d3"])
        m.close()

    def test_news_event_dedupe_and_bar_followup(self):
        from b3_ai import bc_watch as B
        m = self._mem()
        w = B.Watcher(m)
        now = 1_800_000_000.0
        w.set_price("WDO", 5700.0)
        it = {"title": "Banco Central fará leilão de venda de dólar à vista", "ts": now - 120, "source": "Valor", "link": "x"}
        w._news_event(it, B.classify(it["title"]), now)
        w._news_event(it, B.classify(it["title"]), now + 180)                      # mesma notícia lida de novo
        later = {"title": "Dólar sobe mesmo com intervenção do BC", "ts": now + 3600, "source": "G1", "link": "y"}
        w._news_event(later, B.classify(later["title"]), now + 3700)               # outra matéria do mesmo episódio
        self.assertEqual(len(m.bc_events()), 1)
        old = {"title": "BC vende US$ 1 bilhão em leilão à vista", "ts": now - 30 * 3600, "source": "x", "link": "z"}
        w._news_event(old, B.classify(old["title"]), now)                          # notícia velha: não vira evento
        self.assertEqual(len(m.bc_events()), 1)
        bars = [(now - 600 + i * 300, 5700, 5701, 5650, 5700 - 5 * i, 1.0) for i in range(30)]
        w.fill_from_bars({"WDO": bars})
        ev = m.bc_events()[0]
        self.assertLess(ev["d15"], 0)                                              # o dólar caiu depois
        s = B.summary(m.bc_events())[0]
        self.assertGreater(s["d15"]["media"], 0)                                   # a favor do efeito esperado (queda)
        self.assertAlmostEqual(s["atraso_min"], 2.0)
        self.assertIn("Banco Central", B.report(m.bc_events()))
        m.close()


class HolidayTest(unittest.TestCase):
    def test_b3_calendar(self):
        from datetime import date
        from b3_ai.data import calendar as cal
        from b3_ai.engine import next_sessions
        h = cal.b3_holidays(2026)
        for d in ("2026-11-20", "2026-02-16", "2026-02-17", "2026-04-03", "2026-06-04", "2026-12-24", "2026-12-31"):
            self.assertIn(d, h)                                   # Consciência Negra, Carnaval, Sexta Santa, Corpus Christi, 24 e 31/12
        self.assertFalse(cal.is_b3_day(date(2026, 11, 20)))
        self.assertTrue(cal.is_b3_day(date(2026, 11, 19)))
        self.assertEqual(next_sessions("2026-11-19", 1), "2026-11-23")      # quinta → pula o feriado de sexta e o fim de semana
        self.assertEqual(next_sessions("2026-11-19", 5), "2026-11-27")
        self.assertNotIn("2023-11-20", cal.b3_holidays(2023))      # feriado nacional só a partir de 2024


class ShockContextTest(unittest.TestCase):
    def test_choque_vira_contexto(self):
        from b3_ai import alerts
        lead = synth_daily(seed=51)
        tgt = synth_daily(seed=52, lead=lead, beta=1.5)
        d = M.DailyData(tgt, {"ES": lead}, {"ES": "pct"})
        d.fresh["ES"] = -10 * st.std(d.x["ES"][-250:])
        out = alerts.from_shocks("WIN", "Mini Índice", d, True, {})
        self.assertTrue(out)
        self.assertTrue(all(x["nivel"] == "CONTEXTO" for x in out))
        self.assertIn("NÃO É SINAL DE ENTRADA", out[0]["texto"])


class DistantOpeningAlertTest(unittest.TestCase):
    def test_opening_days_away_is_softened_and_dated(self):
        from b3_ai import alerts
        row = {"p_alta": 0.03, "p_queda": 0.97, "horizonte": "Abertura", "tipo": "abertura", "alvo": "abertura de seg 23/11 × fechamento anterior",
               "confianca": "c", "nota": "x. ATENÇÃO: a próxima abertura é só em seg 23/11 (fim de semana ou feriado)"}
        a = alerts.from_rows({"WIN": {"nome": "Mini Índice (WIN)", "data": "2026-11-19", "prob": [row]}})[0]
        self.assertEqual(a["nivel"], "ATENÇÃO")
        self.assertIn("(seg 23/11)", a["titulo"])
        row["nota"] = "x"         # mesmo com a abertura perto, a direção do gap não é entrada: fica ATENÇÃO (sem Telegram)
        self.assertEqual(alerts.from_rows({"WIN": {"nome": "Mini Índice (WIN)", "data": "d", "prob": [row]}})[0]["nivel"], "ATENÇÃO")


class GooglePauseTest(unittest.TestCase):
    def test_refusal_pauses_google_for_everyone_and_direct_feeds_go_first(self):
        from b3_ai.data import news as N
        from b3_ai.data.http import DataError
        self.assertIn("infomoney", N._feeds()[0][1])                          # diretos primeiro
        calls = []

        def fake(url, **kw):
            calls.append(url)
            if "news.google.com" in url:
                raise DataError("HTTP 429 em https://news.google.com/rss/search")
            from email.utils import formatdate
            return ("<rss><channel><item><title>Ibovespa sobe 1 por cento - Valor</title><link>https://x</link>"
                    "<pubDate>" + formatdate() + "</pubDate></item></channel></rss>")

        orig, N._google_until = N.fetch, 0.0
        N.fetch = fake
        try:
            items, _ = N.fetch_news(pause=0)
            self.assertTrue(items)                                            # os feeds diretos responderam
            self.assertFalse(N.google_ok())                                   # pausa global ligada pelo 429
            n = len(calls)
            N.fetch_news(pause=0)
            self.assertFalse(any("news.google.com" in c for c in calls[n:]))  # durante a pausa, nada vai para o Google
        finally:
            N.fetch, N._google_until = orig, 0.0


class MT5CalendarTest(unittest.TestCase):
    def _csv(self, now):
        rows = [f"gerado_utc;{int(now)}",
                "utc;pais;moeda;importancia;nome;divulgado;esperado;anterior;anterior_revisado;impacto;unidade;multiplicador;evento_id;valor_id",
                f"{int(now + 1200)};US;USD;3;CPI m/m;;0.300000;0.400000;;0;1;0;840010001;9001",
                f"{int(now + 2 * 86400)};US;USD;3;EUA - Confiança do Consumidor;;91.5;91.7;;0;0;0;840030003;9006",                  # daqui a 20 min
                f"{int(now - 300)};US;USD;3;Nonfarm Payrolls;250.000000;180.000000;150.000000;;1;0;3;840020002;9002",  # saiu há 5 min, forte
                f"{int(now - 480)};BR;BRL;3;IPCA m/m;0.200000;0.350000;0.400000;;1;1;0;76001;9003",                # saiu, abaixo (bom p/ BRL)
                f"{int(now + 5 * 86400)};EU;EUR;3;ECB Interest Rate Decision;;2.000000;2.000000;;0;1;0;999;9004",
                f"{int(now + 86400)};US;USD;2;Moderate thing;;;;;0;0;0;1;9005"]
        return "\n".join(rows) + "\n"

    def test_parse_effect_and_fmt(self):
        from b3_ai.data import mt5_calendar as C
        now = 1_800_000_000.0
        out = C.parse(self._csv(now))
        self.assertEqual(out["gerado"], now)
        self.assertEqual(len(out["eventos"]), 6)
        nfp = next(e for e in out["eventos"] if e["nome"] == "Nonfarm Payrolls")
        self.assertEqual((nfp["divulgado"], nfp["esperado"]), (250.0, 180.0))
        self.assertEqual(C.effect_on(nfp), {"WDO": 1, "WIN": -1})          # bom para o USD → dólar ▲, índice ▼
        ipca = next(e for e in out["eventos"] if e["pais"] == "BR")
        self.assertEqual(C.effect_on(ipca), {"WDO": -1, "WIN": 1})         # bom para o BRL → dólar ▼, índice ▲
        self.assertEqual(C.effect_on(next(e for e in out["eventos"] if e["pais"] == "EU")), {"WDO": 0, "WIN": 0})
        self.assertEqual(C.fmt(0.3, 1), "0,3%")
        self.assertIsNone(C.parse("utc;x\n")["gerado"])

    def test_engine_agenda_alerts_and_registry(self):
        import time as _t
        from b3_ai import engine as E
        now = _t.time()
        d = tempfile.mkdtemp()
        path = os.path.join(d, "b3ai_calendario.csv")
        open(path, "w", encoding="utf-8").write(self._csv(now))
        os.environ["B3AI_CALENDARIO"] = path
        try:
            e = E.Engine(d, with_news=False)
            e.bc.set_price("WDO", 5700.0)
            calm = e._calendar()
            self.assertTrue(calm["ok"])
            agenda = {"eventos": [{"data": "2099-01-01", "tipo": "payroll", "hora": "10:30", "dias": 9, "impacto": "alto", "evento": "Payroll (estimado)"}]}
            e._merge_calendar(agenda, calm, now)
            nomes = [x["evento"] for x in agenda["eventos"]]
            self.assertIn("CPI m/m", nomes)
            self.assertTrue(all(x.get("tipo") != "payroll" for x in agenda["eventos"]))
            self.assertIn("ECB Interest Rate Decision", nomes)
            self.assertNotIn("Moderate thing", nomes)
            self.assertIn("Confiança do Consumidor", nomes)                      # prefixo do país repetido removido                          # só importância alta entra na agenda
            self.assertFalse(any(x.get("tipo") == "payroll" for x in agenda["eventos"]))   # estimativa trocada pelo calendário
            al = e._calendar_alerts(calm, now)
            niveis = sorted((a["nivel"], a["lado"]) for a in al)
            self.assertIn(("AGENDA", 0), niveis)                               # CPI em 20 min
            self.assertIn(("DADO DIVULGADO", 1), niveis)                       # payroll forte → dólar ▲
            self.assertIn(("DADO DIVULGADO", -1), niveis)                      # IPCA abaixo → dólar ▼
            reg = {x["chave"]: x for x in e.mem.bc_events()}
            self.assertIn("cal|9002", reg)                                     # registrado para medir o depois
            self.assertEqual(reg["cal|9002"]["preco"], 5700.0)
            self.assertIn("cal|9003", reg)
            e.mem.close()
        finally:
            del os.environ["B3AI_CALENDARIO"]

    def test_missing_file_is_reported_not_raised(self):
        from b3_ai.data import mt5_calendar as C
        os.environ["B3AI_CALENDARIO"] = "/nao/existe/b3ai_calendario.csv"
        try:
            r = C.read(None)
            self.assertFalse(r["ok"])
            self.assertIn("instalar_calendario", r["erro"])
        finally:
            del os.environ["B3AI_CALENDARIO"]


class HorizonsTest(unittest.TestCase):
    def test_rule_direction_chosen_on_first_half_and_planted_reversal_found(self):
        """Série em que cada barra tende a devolver a anterior: a regra de momento deve ser escolhida 'ao contrário' e acertar."""
        from b3_ai import horizons as Hz
        rnd = random.Random(131)
        bars, c, last = [], 100000.0, 0.0
        for day in range(40):
            for i in range(100):
                r = -0.7 * last + rnd.gauss(0, 0.0005)
                last = r
                o = c
                c *= 1 + r
                bars.append((1_700_000_000 + day * 86400 + i * 300, o, max(o, c), min(o, c), c, 10.0))
        rows = Hz.study("WIN", bars, [], {})
        mom5 = next(r for r in rows if r["prazo"] == "5 min" and r["regra"] == "momento")
        self.assertEqual(mom5["sentido"], "ao contrário (reversão)")
        self.assertGreater(mom5["acerto"], 0.6)
        self.assertIn("acima do acaso", mom5["veredito"])
        ten = next(r for r in rows if r["prazo"] == "10 min" and r["regra"] == "momento")
        self.assertEqual(ten["n"] <= mom5["n"], True)                         # sem sobreposição: menos previsões em prazos maiores


class TelegramPreopenTest(unittest.TestCase):
    def test_preopen_text_has_trigger_and_opening(self):
        from b3_ai.engine import Engine
        row = {"horizonte": "Abertura", "p_alta": 0.72, "p_queda": 0.28, "oos_acerto": 0.85}
        ativos = {"WIN": {"nome": "Mini Índice (WIN)", "prob": [row],
                          "gap": {"comprovado": True, "pre": {"dia_de_alta": True, "gatilho": 129150.0, "gap_necessario_pct": 0.45,
                                                              "fechamento": 128570.0, "lado": -1, "situacao": "possível", "gap_esperado_pct": 0.3},
                                  "forte": {"n": 30, "acerto_bruto": 0.83, "liq_medio": 1217.5}}}}
        agenda = {"eventos": [{"dias": 0, "impacto": "muito alto", "hora": "10:30", "evento": "Payroll"}]}
        t = Engine.preopen_text(ativos, agenda, 1_764_000_000)
        self.assertIn("ACIMA de 129.150", t)
        self.assertIn("VENDA", t)
        self.assertIn("72%", t)
        self.assertIn("R$ 1.217,50", t)
        self.assertIn("83% de acerto", t)
        self.assertIn("Payroll", t)

    def test_env_set_updates_and_appends(self):
        import os
        import tempfile
        from b3_ai.cli import _env_set
        d = tempfile.mkdtemp()
        p = os.path.join(d, ".env")
        open(p, "w", encoding="utf-8").write("# comentario\nTELEGRAM_BOT_TOKEN=velho\nB3AI_ALERTA=0.9\n")
        _env_set({"TELEGRAM_BOT_TOKEN": "novo", "TELEGRAM_CHAT_ID": "123"}, p)
        txt = open(p, encoding="utf-8").read()
        self.assertIn("TELEGRAM_BOT_TOKEN=novo", txt)
        self.assertNotIn("velho", txt)
        self.assertIn("TELEGRAM_CHAT_ID=123", txt)
        self.assertIn("B3AI_ALERTA=0.9", txt)
        os.environ.pop("TELEGRAM_BOT_TOKEN", None)
        os.environ.pop("TELEGRAM_CHAT_ID", None)


class NovidadesTest(unittest.TestCase):
    def _eng(self):
        from b3_ai.engine import Engine
        e = Engine.__new__(Engine)
        e._feed, e._feed_seen, e._feed_primed, e._beep_ts, e.som = [], set(), False, 0.0, "tudo"
        e.beeps = []
        e._beep = lambda imp: e.beeps.append(imp)
        return e

    def test_first_read_is_silent_then_only_new_items_sound(self):
        now = 1_800_000_000.0
        e = self._eng()
        st = lambda t, ts, ib=0: {"id": t.lower().replace(" ", ""), "titulo": t, "fonte": "G1", "link": "", "n": 1,  # noqa: E731
                                  "primeira": ts, "ultima": ts, "temas": [], "ibov": ib}
        news_state = {"assuntos": [st("Copom mantém Selic", now - 600, 1), st("Old news", now - 5 * 3600)]}
        al = [{"nivel": "AGENDA", "chave": "ag1", "titulo": "Payroll amanhã", "lado": 0}]
        self.assertEqual(e._novidades(al, news_state, now), [])          # 1ª leitura: só memoriza
        self.assertEqual(e.beeps, [])
        news_state["assuntos"].append(st("Dólar dispara após fala do Fed", now, -1))
        news_state["assuntos"][0] = {**news_state["assuntos"][0], "n": 3, "ultima": now}   # o mesmo assunto em mais fontes: não toca
        al.append({"nivel": "BANCO CENTRAL", "chave": "bc1", "titulo": "BC anuncia leilão", "lado": -1})
        new = e._novidades(al, news_state, now + 60)
        self.assertEqual(len(new), 2)
        self.assertEqual(new[0]["tipo"], "BANCO CENTRAL")                 # importante primeiro
        self.assertTrue(new[0]["importante"])
        self.assertEqual(e.beeps, [True])
        self.assertEqual(e._novidades(al, news_state, now + 120), [])     # nada novo: sem som
        self.assertEqual(e.beeps, [True])
        self.assertFalse(any("Old news" in x["titulo"] for x in e._feed))  # manchete de mais de 3 h não é novidade


class SaudeTest(unittest.TestCase):
    def _eng(self, rows_by_hz):
        from b3_ai.engine import Engine
        e = Engine.__new__(Engine)

        class Mem:
            def resolved(self, k, hz, limit):
                return rows_by_hz.get((k, hz), [])
        e.mem = Mem()
        return e

    def test_flags_strategy_only_when_bad_luck_is_unlikely(self):
        # o esperado do gap forte é a regra com alvo no histórico longo (aqui 80 %), não o recente (100 % em 4 casos)
        ativos = {"WIN": {"gap": {"forte": {"acerto_bruto": 1.0, "n": 4}, "longo": {"alvo": {"acerto_bruto": 0.8, "n": 669}}}}}
        bad = [(0.75, 0)] * 6 + [(0.75, 1)] * 4               # gap forte: 4 de 10, teste prometia 80 %
        ok = [(0.8, 1)] * 8 + [(0.8, 0)] * 2                   # abertura: 8 de 10 com confiança de 80 %
        few = [(0.6, 1)] * 3
        e = self._eng({("WIN", "Gap sinal forte"): bad, ("WIN", "Abertura"): ok, ("WDO", "Abertura"): few})
        R = {(r["ativo"], r["horizonte"]): r for r in e.saude(ativos)}
        self.assertEqual(R[("WIN", "Gap sinal forte")]["status"], "abaixo do esperado")
        self.assertLess(R[("WIN", "Gap sinal forte")]["p_azar"], 0.05)
        self.assertEqual(R[("WIN", "Abertura")]["status"], "dentro do esperado")
        self.assertEqual(R[("WDO", "Abertura")]["status"], "poucos dados")
        self.assertEqual(R[("WIN", "Diário")]["n"], 0)
        self.assertAlmostEqual(R[("WIN", "Gap sinal forte")]["esperado"], 0.8)
        # sem o histórico longo, usa os ~60 % medidos em 21 anos
        R2 = {(r["ativo"], r["horizonte"]): r for r in e.saude({"WIN": {"gap": {"forte": {"acerto_bruto": 1.0, "n": 4}}}})}
        self.assertAlmostEqual(R2[("WIN", "Gap sinal forte")]["esperado"], 0.60)


class StoriesTest(unittest.TestCase):
    def test_same_story_from_several_sources_becomes_one_line(self):
        from b3_ai import news_ai
        now = 1_800_000_000.0
        it = lambda t, src, dt, sc="BR": {"title": t, "source": src, "link": "", "ts": now - dt, "scope": sc}  # noqa: E731
        items = [it("Copom eleva Selic para 15% e sinaliza novas altas", "G1", 3000),
                 it("Copom eleva a Selic a 15%; mercado vê novas altas de juros", "InfoMoney", 2400),
                 it("Selic sobe para 15%: Copom eleva juros pela sexta vez", "Valor", 1800),
                 it("Fed signals rate cut as inflation cools", "Reuters", 600, "INT"),
                 it("Mega-Sena acumula e prêmio vai a R$ 50 milhões", "G1", 300)]
        st = news_ai.stories(items, now)
        self.assertEqual(len(st), 2)                       # loteria fica de fora; Copom vira um assunto só
        copom = next(x for x in st if "Copom" in x["titulo"] or "Selic" in x["titulo"])
        self.assertEqual(copom["n"], 3)
        self.assertEqual(copom["ibov"], -1)
        lh = news_ai.last_hour(st, now)
        self.assertEqual(lh["n"], 2)


class PuxadoresTest(unittest.TestCase):
    def test_cesta_e_pontos(self):
        from b3_ai import market_b3
        pap = [{"t": "VALE3", "n": "Vale", "c": 1.0, "v": 1}, {"t": "ITUB4", "n": "Itaú", "c": -1.0, "v": 1},
               {"t": "PETR4", "n": "Petro", "c": 2.0, "v": 1}]
        r = market_b3.puxadores(pap, {"VALE3": 10, "ITUB4": 10, "PETR4": 5})
        self.assertAlmostEqual(r["cesta_var"], (10 - 10 + 10) / 25)
        self.assertEqual(r["lista"][0]["t"], "VALE3")
        self.assertEqual((r["sobem"], r["caem"]), (2, 1))
        self.assertIsNone(market_b3.puxadores(pap[:1], {"VALE3": 10, "ITUB4": 10, "PETR4": 5}))   # cobertura baixa

    def test_pesos_arquivo(self):
        import json, tempfile, os
        from b3_ai import market_b3
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(market_b3.load_pesos(d), market_b3.IBOV_PESOS)
            json.dump({"vale3": 12}, open(os.path.join(d, "pesos_ibov.json"), "w"))
            self.assertEqual(market_b3.load_pesos(d), {"VALE3": 12.0})


class VesperaAlvoTest(unittest.TestCase):
    def test_vespera(self):
        from datetime import date
        from b3_ai.data import calendar as cal
        self.assertTrue(cal.is_holiday_eve(date(2026, 12, 23)))      # 24 e 25/12 sem pregão
        self.assertFalse(cal.is_holiday_eve(date(2026, 11, 27)))     # sexta comum
        self.assertTrue(cal.is_holiday_eve(date(2026, 4, 2)))        # antes da Sexta-feira Santa

    def test_alvo_gap(self):
        from b3_ai import simulate as SIM
        t = {"bars": [(0, 110, 111, 99, 104)], "side": -1, "op": 110, "prev": 100, "dsd": 0.01}
        self.assertEqual(SIM.gap_result(t), 6)                       # segura até o fechamento
        self.assertEqual(SIM.gap_result(t, target_fill=1.0), 10)     # tocou o fechamento de ontem: sai no alvo


class FakeMT5Ticks:
    """MetaTrader falso: negócios do WINZ26 com lado agressor (compra 3 contratos, venda 1, a cada minuto)."""
    TIMEFRAME_D1, COPY_TICKS_TRADE = 16408, 2

    def __init__(self, flags=True):
        import numpy as np
        self.np, self.flags = np, flags

    def symbol_select(self, sym, on):
        return sym.startswith("WIN")

    def last_error(self):
        return (1, "ok")

    def terminal_info(self):
        return None

    def copy_ticks_from(self, sym, a, n, how):
        from datetime import timedelta
        return self.copy_ticks_range(sym, a, a + timedelta(hours=12), how)[:n]

    def copy_rates_range(self, sym, tf, a, b):
        from datetime import date as _d
        from b3_ai import fluxo as _f
        liq = _f.win_contracts(_d.today())[0]          # o contrato mais negociado depende do dia em que o teste roda
        return self.np.array([(0, 1e6 if sym in ("WINZ26", liq) else 10.0)], dtype=[("time", "i8"), ("real_volume", "f8")])

    def copy_rates_from_pos(self, sym, tf, i, n):
        return self.copy_rates_range(sym, tf, None, None)

    def copy_ticks_range(self, sym, a, b, how):
        from datetime import timezone
        t0, t1 = int(a.replace(tzinfo=timezone.utc).timestamp()), int(b.replace(tzinfo=timezone.utc).timestamp())
        day0 = t0 - t0 % 86400
        rows = []
        for m in range(9 * 60, 18 * 60 + 25):
            t = day0 + m * 60
            if not (t0 <= t < t1):
                continue
            p = 170000 + (m - 540) * 5
            rows.append((t, t * 1000, p, 3, 3.0, 32 if self.flags else 0, p - 5, p))
            rows.append((t + 1, (t + 1) * 1000, p - 5 if not self.flags else p, 1, 1.0, 64 if self.flags else 0, p - 5, p))
        return self.np.array(rows, dtype=[("time", "i8"), ("time_msc", "i8"), ("last", "f8"), ("volume", "u8"), ("volume_real", "f8"),
                                          ("flags", "u4"), ("bid", "f8"), ("ask", "f8")])


class AuditoriaCriticosTest(unittest.TestCase):
    """Regressão dos 7 críticos e do horário de verão apontados na revisão de dezembro/2026."""

    class _Tick:
        def __init__(self, t):
            self.time, self.last, self.bid, self.ask = t, 170000.0, 0.0, 0.0

    class _MT5:
        def __init__(self, tick_time):
            self.tick_time = tick_time

        def symbol_info_tick(self, sym):
            return AuditoriaCriticosTest._Tick(self.tick_time)

    @staticmethod
    def _ts(y, mo, d, h, mi=0):
        from datetime import datetime, timezone
        return datetime(y, mo, d, h + 3, mi, tzinfo=timezone.utc).timestamp()      # hora de Brasília → UTC

    def _feed(self, tick_brt_ts):
        from b3_ai.data import mt5
        f = mt5.MT5Feed(mt5=self._MT5(tick_brt_ts - 3 * 3600), env={})       # servidor em horário de Brasília
        f.symbols = {"WIN": "WIN@"}
        return f

    def test_1_fuso_nao_e_medido_com_tick_velho(self):
        now = self._ts(2026, 12, 28, 19, 30)                 # 1 h depois do último negócio (18h30), pregão fechado
        f = self._feed(self._ts(2026, 12, 28, 18, 30))
        self.assertEqual(f._server_offset(now), -3.0)         # antes: −4 (barras deslocadas 1 h o dia todo)
        now = self._ts(2026, 12, 29, 11, 0)                   # pregão aberto, negócio de 20 s
        f = self._feed(now - 20)
        self.assertEqual(f._server_offset(now), -3.0)
        f2 = self._feed(now - 40 * 60)                        # pregão aberto mas tick de 40 min: não mede, fica no padrão
        self.assertEqual(f2._server_offset(now), -3.0)

    def test_2_metatrader_parado_nao_e_tempo_real(self):
        from b3_ai import engine
        now = self._ts(2026, 12, 29, 11, 0)
        self.assertIn("PARADO", engine.staleness(now, True, True, now - 600, now - 900))
        self.assertEqual(engine.staleness(now, True, True, now - 20, now - 200), "")
        self.assertEqual(engine.staleness(now, False, True, now - 9000, now - 9000), "")      # pregão fechado: normal
        self.assertIn("PARADA", engine.staleness(now, True, False, None, now - 3600, 900))   # fonte pública parada
        self.assertEqual(engine.staleness(now, True, False, None, now - 900 - 300, 900), "")

    def test_3_serie_velha_reaproveitada_aparece_atrasada(self):
        from b3_ai import engine
        e = engine.Engine.__new__(engine.Engine)
        e._tv_seen = {}
        h = {("A", "1D"): [1], ("B", "1D"): [2]}
        d = {}
        engine.Engine._age_series(e, h, {("A", "1D")}, d, 10_000.0)
        e._tv_seen[("B", "1D")] = 10_000.0 - 3 * 3600         # B não veio nesta leitura e tem 3 h
        d = {}
        engine.Engine._age_series(e, h, {("A", "1D")}, d, 10_000.0)
        self.assertEqual(d.get("B"), 3 * 3600)                # entra como atrasada (não mais "tempo real")
        self.assertNotIn("A", d)

    def test_4_barra_em_formacao_fica_fora_do_modelo(self):
        from b3_ai import engine
        now = 1_000_000.0
        bars = [(now - 900 - 300 * i, 1, 1, 1, 1) for i in range(5)][::-1] + [(now - 120, 1, 1, 1, 1)]
        self.assertEqual(len(engine.closed_bars(bars, 5, now)), 5)             # a de 2 min atrás ainda está aberta
        self.assertEqual(len(engine.closed_bars(bars, 5, now + 400)), 6)       # depois de fechar, entra
        self.assertEqual(len(engine.closed_bars(bars, 5, now, delay_s=900)), 4)   # feed atrasado 15 min

    def test_5_exterior_nao_cria_alerta_sozinho(self):
        from b3_ai import engine
        e = engine.Engine.__new__(engine.Engine)
        model = {"eval": {"k": 0.3, "n": 500, "hit": 0.56, "skill": 0.01, "hit_conv": None, "n_conv": 0}, "n_train": 1000}
        orig = engine.M.apply_model
        engine.M.apply_model = lambda m, r: {"p_up": 0.55, "base": 0.5, "p_raw": 0.55, "drivers": []}
        try:
            r = engine.Engine._prob_row(e, "Diário", "diario", model, [0.0], 0.01, 100.0, "x", shift=0.03)
        finally:
            engine.M.apply_model = orig
        self.assertLessEqual(r["p_alta"], 0.70)                # antes: até 97 % (ALERTA)
        self.assertFalse(r["validado"])

    def test_6_gap_historico_sem_a_sessao_de_hoje(self):
        src = open(__import__("b3_ai.engine", fromlist=["x"]).__file__, encoding="utf-8").read()
        self.assertIn("done15 = [b for b in bars15 if brt(b[0]).strftime(\"%Y-%m-%d\") < hoje] if is_open else bars15", src)

    def test_7_abertura_encolhida(self):
        from b3_ai import engine
        b = {"n": 82, "acerto": 0.963, "n2": 39, "acerto2": 0.949}
        p = engine.open_hit(b, {"acerto": 0.81, "n": 206})
        self.assertLess(p, 0.85)
        self.assertGreater(p, 0.75)
        self.assertAlmostEqual(engine.open_hit({"n": 3, "acerto": 1.0, "n2": 1, "acerto2": 1.0}, {}), (3 + 10) / 23)

    def test_horario_de_verao_eua(self):
        from b3_ai.data import calendar as cal
        self.assertEqual(cal.us_to_brt("2027-01-08", 8, 30), "10:30")      # payroll no inverno americano
        self.assertEqual(cal.us_to_brt("2027-07-02", 8, 30), "09:30")      # no verão americano: 1 h antes
        self.assertEqual(cal.us_to_brt("2027-06-16", 14), "15:00")         # FOMC no verão
        self.assertEqual(cal.us_to_brt("2027-12-15", 14), "16:00")
        self.assertTrue(cal.us_dst("2027-03-14"))
        self.assertFalse(cal.us_dst("2027-03-13"))
        self.assertFalse(cal.us_dst("2027-11-07"))


class CertFallbackTest(unittest.TestCase):
    def test_erro_de_certificado_tenta_com_certifi(self):
        import ssl
        import urllib.error
        from b3_ai.data import http
        calls = []

        class R:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"ok": 1}'

        def fake(req, timeout=None, context=None):
            calls.append(context)
            if context is None:
                raise urllib.error.URLError(ssl.SSLCertVerificationError("CERTIFICATE_VERIFY_FAILED"))
            return R()

        def fake_outro(req, timeout=None, context=None):
            calls.append(context)
            return R()

        orig, octx, ocf = http.urllib.request.urlopen, http._CTX, http._certifi_ctx
        http.urllib.request.urlopen, http._CTX = fake, {}
        http._certifi_ctx = lambda: ssl.create_default_context()
        try:
            self.assertEqual(http.get_json("https://x/scan"), {"ok": 1})
            http.urllib.request.urlopen = fake_outro
            http.get_json("https://noticias.exemplo/rss")
        finally:
            http.urllib.request.urlopen, http._CTX, http._certifi_ctx = orig, octx, ocf
        self.assertIsNone(calls[0])
        self.assertIsNotNone(calls[1])          # segunda tentativa com contexto verificado (não desliga a verificação)
        self.assertEqual(calls[1].verify_mode, ssl.CERT_REQUIRED)
        self.assertIsNone(calls[2])             # os outros sites continuam com os certificados do Windows


def _min_bars(days, fn, seed=1):
    """Barras de 1 min sintéticas (9h–18h de Brasília). fn(rnd, dia, i, ctx) devolve o retorno do minuto."""
    import random
    from datetime import datetime, timezone, timedelta
    rnd, out, p = random.Random(seed), [], 100000.0
    d0 = datetime(2026, 3, 2, 12, 0, tzinfo=timezone.utc)          # 9h de Brasília
    for dia in range(days):
        ctx = {}
        for i in range(540):
            r = fn(rnd, dia, i, ctx)
            o, p = p, p * (1 + r)
            out.append(((d0 + timedelta(days=dia, minutes=i)).timestamp(), o, max(o, p), min(o, p), p, ctx.get("vol", 100.0)))
    return out


class BruscoTest(unittest.TestCase):
    def _continua(self, rnd, dia, i, ctx):
        """Arrancadas que SEMPRE continuam nos 15 min seguintes."""
        ctx["vol"] = 100.0
        if i in (100, 300) and dia >= 2:
            ctx["dir"], ctx["ate"] = rnd.choice((1, -1)), i + 20
            return ctx["dir"] * 0.004
        if ctx.get("ate", -1) > i:
            return ctx["dir"] * 0.0004 + rnd.gauss(0, 0.0002)
        return rnd.gauss(0, 0.0002)

    def test_estudo_reconhece_padrao_de_continuacao(self):
        from b3_ai import brusco as B
        st_ = B.study(_min_bars(40, self._continua), "WIN")
        self.assertGreater(st_["n"], 60)
        self.assertEqual(st_["todos"]["padrao"], "costuma CONTINUAR")
        self.assertGreater(st_["todos"][15]["continuou"], 0.9)
        ev = B.events(_min_bars(40, self._continua))[-1]
        lt = B.leitura(st_, ev["lado"], ev["z"], ev["ts"], ev["antes5"], ev["sig"])
        self.assertIn("CONTINUAR", lt["curto"])

    def test_sem_padrao_em_ruido(self):
        from b3_ai import brusco as B
        def ruido(rnd, dia, i, ctx):
            return rnd.gauss(0, 0.0002) * (8 if rnd.random() < 0.004 else 1)   # caudas grossas, sem memória
        st_ = B.study(_min_bars(60, ruido, seed=3), "WIN")
        self.assertNotIn(st_["todos"]["padrao"], ("costuma CONTINUAR", "costuma VOLTAR"))
        self.assertFalse(any(g["confirmado"] for g in st_["pre"]["grupos"].values()))

    def test_pre_aviso_ao_vivo_a_cada_segundo(self):
        """Mercado em que a arrancada (preço andando 15 min) antecede o ⚡: o pré-aviso confirma no estudo e liga pelo
        laço de negócios de 1 s, sem esperar o ciclo."""
        from b3_ai import brusco as B
        from b3_ai.engine import Engine
        from b3_ai.bc_watch import Watcher
        def arranca(rnd, dia, i, ctx):
            if i in (120, 330) and dia >= 2:
                ctx["dir"], ctx["ini"] = rnd.choice((1, -1)), i
            ini = ctx.get("ini", -99)
            if ini <= i < ini + 15:
                return ctx["dir"] * 0.0003 + rnd.gauss(0, 0.0002)     # vem andando
            if i == ini + 16:
                return ctx["dir"] * 0.004                             # e então o ⚡
            return rnd.gauss(0, 0.0002)
        bars = _min_bars(50, arranca, seed=5)
        st_ = B.study(bars, "WIN")
        self.assertTrue(st_["pre"]["grupos"]["preco"]["confirmado"])
        e = Engine.__new__(Engine)
        e.brusco, e.brusco_risco, e._vol15 = {"WIN": st_}, {}, {}
        e.bc = Watcher(mem=type("M", (), {"add_bc_event": lambda *a: True})())
        e.bc.sig1m["WIN"] = st_["sig1m"]
        t0, p = 1_800_000_000.0, 100000.0
        for sec in range(0, 15 * 60 + 1, 1):                          # 15 min subindo 3 desvios, tick a tick
            e.bc.buf["WIN"].append((t0 + sec, p * (1 + 0.0003 * sec / 60)))
        e.bc.price["WIN"] = e.bc.buf["WIN"][-1][1]
        self.assertTrue(e.brusco_tick("WIN", t0 + 900))
        self.assertIn("WIN", e.brusco_risco)
        self.assertEqual(e.brusco_risco["WIN"]["lado"], 1)
        self.assertFalse(e.brusco_tick("WIN", t0 + 901))               # o mesmo episódio não dispara de novo


class LivroTest(unittest.TestCase):
    def test_resumo_de_uma_leitura(self):
        from b3_ai import livro
        bk = {"simbolo": "WING27", "compra": [(170000, 50), (169995, 40), (169990, 400), (169985, 30), (169980, 30)],
              "venda": [(170005, 10), (170010, 20), (170015, 20), (170020, 30), (170025, 20)]}
        s = livro.summarize(bk, "WIN")
        self.assertAlmostEqual(s["imb1"], (50 - 10) / 60)
        self.assertAlmostEqual(s["imb5"], (550 - 100) / 650)
        self.assertEqual(s["parede_compra"]["preco"], 169990)
        self.assertEqual(s["parede_compra"]["dist"], 2)            # 2 ticks de 5 pontos abaixo da melhor compra
        self.assertGreater(s["parede_compra"]["vezes"], 10)

    def _grava(self, d, dias, efeito, seed):
        """Grava `dias` pregões de livro (1 linha por minuto) e devolve barras de 1 min em que o desequilíbrio dos últimos
        5 min empurra (efeito > 0) ou não (efeito = 0) o próximo candle de 5 min."""
        import random
        from datetime import datetime, timezone, timedelta
        from b3_ai import livro
        rnd, bars, p = random.Random(seed), [], 170000.0
        rec = livro.Recorder(d)
        for dia in range(dias):
            t0 = datetime(2027, 1, 4, 12, 0, tzinfo=timezone.utc) + timedelta(days=dia)
            imb = 0.0
            push = 0.0
            for i in range(480):
                ts = (t0 + timedelta(minutes=i)).timestamp()
                if i % 5 == 0:
                    push = efeito * imb                          # o desequilíbrio do bloco anterior move o próximo
                    imb = max(-1, min(1, rnd.gauss(0, 0.4)))
                r = push * 4 + rnd.gauss(0, 6)
                o, p = p, p + r
                bars.append((ts, o, max(o, p), min(o, p), p, 100.0))
                rec.add("WIN", ts + 1, {"bid": p - 2.5, "ask": p + 2.5, "mid": p, "imb1": imb, "imb5": imb, "imb10": imb,
                                        "parede_compra": None, "parede_venda": None, "simbolo": "WING27"})
            rec.add("WIN", (t0 + timedelta(minutes=481)).timestamp(), {"bid": p, "ask": p, "mid": p, "imb1": 0, "imb5": 0, "imb10": 0,
                                                                     "parede_compra": None, "parede_venda": None})
        return bars

    def test_estudo_aprova_quando_o_livro_antecipa_e_recusa_no_ruido(self):
        import tempfile
        from b3_ai import livro
        with tempfile.TemporaryDirectory() as d:
            bars = self._grava(d, 35, efeito=1.0, seed=11)
            self.assertEqual(len(livro.days_available(d, "WIN")), 35)
            r = livro.study(d, "WIN", bars)
            self.assertTrue(any(x["ak"] == "c5" and x["sentido"] == "seguir" for x in r["aprovadas"]), r["veredito"])
        with tempfile.TemporaryDirectory() as d:
            r = livro.study(d, "WIN", self._grava(d, 35, efeito=0.0, seed=12))
            self.assertFalse([x for x in r["aprovadas"] if x["ak"] != "brusco"], r["veredito"])
        with tempfile.TemporaryDirectory() as d:
            r = livro.study(d, "WIN", self._grava(d, 10, efeito=1.0, seed=13))
            self.assertIn("gravando: 10 de 30", r["veredito"])

    def test_mt5_le_o_livro_do_contrato(self):
        from b3_ai.data.mt5 import MT5Feed
        class R:
            def __init__(s, t, p, v): s.type, s.price, s.volume, s.volume_dbl = t, p, v, float(v)
        class Fake:
            BOOK_TYPE_SELL, BOOK_TYPE_BUY, TIMEFRAME_D1 = 1, 2, 16408
            def symbol_select(s, sym, on): return True
            def copy_rates_from_pos(s, sym, tf, a, n): return [{"real_volume": 9e5 if sym == "WING27" else 1e3}]
            def market_book_add(s, sym): s.sub = sym; return True
            def market_book_get(s, sym): return (R(1, 170010, 30), R(1, 170005, 12), R(2, 170000, 40), R(2, 169995, 8))
        f = MT5Feed(None, env={})
        f.mt5, f.connected, f.symbols = Fake(), True, {"WIN": "WIN@"}
        import threading
        f.lock = threading.Lock()
        b = f.book("WIN")
        self.assertEqual(b["simbolo"], "WING27")
        self.assertEqual(b["compra"][0], (170000.0, 40.0))
        self.assertEqual(b["venda"][0], (170005.0, 12.0))


class CinzasTest(unittest.TestCase):
    def test_quarta_de_cinzas_abre_13h(self):
        from datetime import date, datetime, timezone
        from b3_ai.data import calendar as c
        from b3_ai.data.mt5 import MT5Feed
        self.assertTrue(c.ash_wednesday(date(2027, 2, 10)))
        self.assertFalse(c.ash_wednesday(date(2027, 2, 11)))
        self.assertEqual(c.session_start_min(date(2027, 2, 10)), 13 * 60)
        self.assertEqual(c.session_start_min(date(2027, 2, 11)), 9 * 60)
        ts = lambda h, m, d=10: datetime(2027, 2, d, h + 3, m, tzinfo=timezone.utc).timestamp()   # hora de Brasília → UTC
        self.assertFalse(MT5Feed.session_open(ts(10, 0)))        # 10h na Quarta de Cinzas: pregão ainda fechado (sem "DADOS PARADOS")
        self.assertTrue(MT5Feed.session_open(ts(13, 30)))
        self.assertTrue(MT5Feed.session_open(ts(10, 0, 11)))     # quinta-feira normal
        self.assertTrue(c.is_holiday_eve(date(2027, 2, 5)))      # sexta antes do Carnaval


class CalendarioCompileTest(unittest.TestCase):
    def test_aspas_depois_dos_dois_pontos(self):
        import tempfile
        from b3_ai.data import mt5_calendar as mc
        cmd = mc.compile_cmd(r"C:\Program Files\Clear Investimentos MT5 Terminal\metaeditor64.exe",
                             r"C:\Users\Robo 01\AppData\X\B3AI_Calendario.mq5", r"C:\Users\Robo 01\x.log")
        self.assertIn(r'/compile:"C:\Users\Robo 01\AppData\X\B3AI_Calendario.mq5"', cmd)
        self.assertIn(r'/log:"C:\Users\Robo 01\x.log"', cmd)
        self.assertTrue(cmd.startswith('"C:\\Program Files'))
        with tempfile.NamedTemporaryFile("wb", suffix=".log", delete=False) as f:
            f.write("B3AI_Calendario.mq5(12,3) : error 256: undeclared identifier\r\n0 errors, 1 warnings\r\n".encode("utf-16"))
        self.assertEqual(len(mc.log_errors(f.name)), 1)
        os.remove(f.name)


class TerminalPathTest(unittest.TestCase):
    def test_caminho_do_terminal(self):
        from b3_ai.data import mt5
        clear = mt5.KNOWN_TERMINALS[0]
        tem = lambda *ok: (lambda p: p in ok)                                       # noqa: E731
        self.assertEqual(mt5.terminal_path(r"C:\Program Files\Clear Investimentos MT5 Terminal", tem(clear)), clear)  # pasta
        self.assertEqual(mt5.terminal_path(clear, tem(clear)), clear)
        self.assertEqual(mt5.terminal_path(r"C:\Program Files\Mt5xp\terminal64.exe", tem(clear)), clear)  # XP sumiu → Clear
        self.assertEqual(mt5.terminal_path("", tem()), "")


class KeltnerTest(unittest.TestCase):
    def test_banda(self):
        from b3_ai import simulate
        bars = [(i, 100.0, 101.0, 99.0, 100.0) for i in range(60)]
        k = simulate.keltner_last(bars)
        self.assertAlmostEqual(k["media"], 100.0)
        self.assertAlmostEqual(k["atr"], 2.0, places=3)
        self.assertAlmostEqual(k["sup"], 103.0, places=3)
        self.assertAlmostEqual(k["inf"], 97.0, places=3)
        self.assertIsNone(simulate.keltner_last(bars[:10]))

    def test_conferencia_registrada(self):
        from b3_ai import engine
        src = open(engine.__file__, encoding="utf-8").read()
        self.assertIn('("WIN", "Gap + Keltner")', src)


class FluxoTest(unittest.TestCase):
    def test_contratos(self):
        from datetime import date
        from b3_ai import fluxo
        self.assertEqual(fluxo.win_contracts(date(2026, 12, 3)), ["WINZ26", "WING27"])
        self.assertEqual(fluxo.win_contracts(date(2026, 12, 17)), ["WING27", "WINJ27"])    # depois do vencimento de dezembro

    def test_coleta_e_saldo(self):
        import tempfile
        from datetime import date
        from b3_ai import fluxo
        with tempfile.TemporaryDirectory() as d:
            r = fluxo.collect(FakeMT5Ticks(), d, days=6, log=lambda *_: None)
            self.assertGreaterEqual(r["baixados"], 3)
            self.assertEqual(r["lado"], ["B3"])
            days = fluxo.load_days(d)
            self.assertTrue(days and days[0]["simbolo"] in fluxo.win_contracts(date.fromisoformat(days[0]["data"])))
            bk = days[0]["buckets"]
            self.assertEqual(bk[0]["m"], 540)
            self.assertAlmostEqual(sum(b["vb"] for b in bk) / sum(b["vs"] for b in bk), 3.0)

    def test_regra_de_tick(self):
        from b3_ai import fluxo
        ag = fluxo.aggregate_ticks(FakeMT5Ticks(flags=False).copy_ticks_range("WINZ26", *self._range(), 2))
        self.assertEqual(ag["lado"], "regra de tick")
        b = ag["buckets"][0]
        self.assertEqual((b["vb"], b["vs"]), (15.0, 5.0))      # no preço da oferta = compra; na demanda = venda

    def _range(self):
        from datetime import datetime, timedelta
        d = datetime(2026, 12, 2)
        return d + timedelta(hours=8), d + timedelta(hours=19)

    def test_ao_vivo_incremental(self):
        from datetime import datetime, timezone
        from b3_ai import fluxo
        lv, mt = fluxo.LiveFlow(), FakeMT5Ticks()
        t = datetime(2026, 12, 2, 13, 0, tzinfo=timezone.utc).timestamp()      # 10h de Brasília
        a = lv.update(mt, "WINZ26", t)
        b = lv.update(mt, "WINZ26", t + 1800)                                    # 30 min depois: só os negócios novos
        self.assertEqual(a["compras"], 3 * 62)                                    # 9h00 a 10h01 (janela de folga de 2 min)
        self.assertEqual(b["compras"], 3 * 92)
        self.assertAlmostEqual(b["saldo_pct"], 0.5)

    def test_busca_o_comeco_que_faltou(self):
        from datetime import datetime, timezone
        from b3_ai import fluxo

        class Late(FakeMT5Ticks):            # 1ª leitura: o terminal só tem os negócios a partir das 10h
            first = True

            def copy_ticks_range(self, sym, a, b, how):
                from datetime import timedelta
                if self.first:
                    self.first = False
                    a = max(a, a.replace(hour=10, minute=0))
                return super().copy_ticks_range(sym, a, b, how)
        lv, mt = fluxo.LiveFlow(), Late()
        t = datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc).timestamp()      # 11h de Brasília
        a = lv.update(mt, "WINZ26", t)
        self.assertEqual(a["primeiro_minuto"], 540)                              # o trecho das 9h foi buscado de novo
        self.assertEqual(a["compras"], 3 * 122)
        self.assertEqual(a["preco_abertura"], 170000)

    def test_diagnostico_e_dia_guardado(self):
        import tempfile, time as _t
        from unittest import mock
        from b3_ai import fluxo
        with mock.patch.object(_t, "sleep", lambda *_: None):
            txt = fluxo.diagnose(FakeMT5Ticks(), -3.0, days=2)
        self.assertIn("primeiro 09:00:00", txt)
        with tempfile.TemporaryDirectory() as d:
            bk = [{"m": 540, "o": 1, "h": 1, "l": 1, "c": 1, "vb": 1, "vs": 0, "bb": 0, "bs": 0, "n": 1}]
            fluxo.save_live(d, "2026-12-03", "WINZ26", "B3", bk)
            fluxo.save_live(d, "2026-12-03", "WINZ26", "B3", bk[:0])
            self.assertEqual(fluxo.load_days(d)[0]["fonte"], "painel ao vivo")

    def test_estudo_sem_efeito_nao_aprova(self):
        import random
        from b3_ai import fluxo
        random.seed(3)
        days = []
        for i in range(70):
            p, bk = 170000.0, []
            for m in range(fluxo.ABRE, fluxo.FECHA, 5):
                o = p
                p += random.gauss(0, 60)
                bk.append({"m": m, "o": o, "h": max(o, p), "l": min(o, p), "c": p, "vb": 1000 + random.random() * 300,
                           "vs": 1000 + random.random() * 300, "bb": 0, "bs": 0, "n": 50})
            days.append({"data": f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}", "buckets": bk, "lado": "B3"})
        S = fluxo.study(days)
        self.assertIsNone(S["escolhida"])
        self.assertIn("nenhuma regra", S["veredito"])


class RollDaysTest(unittest.TestCase):
    def test_win_roll_is_session_after_expiry(self):
        from b3_ai.data import calendar as cal
        R = cal.win_roll_days([2022, 2026])
        self.assertIn("2022-06-15", R)          # vencimento: quarta 15/06/2022
        self.assertIn("2022-06-17", R)          # 16/06 é Corpus Christi (sem pregão): o seguinte é sexta
        self.assertIn("2026-08-12", R)
        self.assertIn("2026-08-13", R)
        self.assertEqual(len([d for d in R if d.startswith("2022")]), 12)

    def test_long_history_runs_on_daily_bars(self):
        from b3_ai import simulate
        import random
        rnd = random.Random(5)
        bars, px, t = [], 100000.0, 1_600_000_000
        for i in range(600):
            op = px * (1 + rnd.gauss(0, 0.006))
            cl = op * (1 + rnd.gauss(0, 0.01)) - (op - px) * 0.5          # devolve metade do gap
            bars.append((t + i * 86400, op, max(op, cl) * 1.003, min(op, cl) * 0.997, cl, 1.0))
            px = cl
        lg = simulate.gap_long("WIN", bars)
        self.assertIsNotNone(lg)
        self.assertGreater(lg["forte"]["n"] + lg["fora"]["n"], 30)
        self.assertGreater(lg["fora"]["acerto_bruto"], 0.6)
