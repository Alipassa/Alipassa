"""Diário de previsões: a entrada é sempre depois do registro e o placar só conta pregão encerrado."""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import acoes_mundo as am  # noqa: E402
import noticias_mundo as nm  # noqa: E402


def serie(precos):
    return nm.Serie([am.Bar(f"2026-12-{21 + k:02d}", o, max(o, c), min(o, c), c, 1) for k, (o, c) in enumerate(precos)])


class DiarioTest(unittest.TestCase):
    ativo = serie([(100, 100), (100, 100), (100, 90), (90, 81)])
    indice = serie([(10, 10)] * 4)

    def v(self, criado, direcao="VENDA", prazo=2):
        return {"criado_utc": criado, "ativo": "AAA", "direcao": direcao, "prazo": str(prazo), "origem": "x"}

    def test_entra_so_na_abertura_seguinte_ao_registro(self):
        agora = datetime(2026, 12, 25, tzinfo=timezone.utc)
        r = nm.conferir(self.v("2026-12-22T15:00:00+00:00"), self.ativo, self.indice, agora)
        self.assertEqual((r["entrada"], r["fechada"]), ("2026-12-23", True))
        self.assertAlmostEqual(r["alem"], 0.19)

    def test_pregao_em_andamento_nao_conta(self):
        r = nm.conferir(self.v("2026-12-22T15:00:00+00:00"), self.ativo, self.indice, datetime(2026, 12, 24, 18, tzinfo=timezone.utc))
        self.assertFalse(r["fechada"])

    def test_sem_abertura_posterior(self):
        self.assertIsNone(nm.conferir(self.v("2026-12-26T00:00:00+00:00"), self.ativo, self.indice, datetime(2026, 12, 26, tzinfo=timezone.utc)))

    def test_registrar_nao_repete(self):
        with tempfile.TemporaryDirectory() as t:
            antigo, nm.DIARIO = nm.DIARIO, os.path.join(t, "p.csv")
            try:
                x = {"origem": "radar", "ativo": "AAA", "direcao": "VENDA", "prazo": 5, "confianca": 50, "ja_andou": "", "motivo": "", "fonte": ""}
                self.assertEqual((nm.registrar([x]), nm.registrar([x]), len(nm.ler_diario())), (1, 0, 1))
            finally:
                nm.DIARIO = antigo


if __name__ == "__main__":
    unittest.main()
