"""Atualiza as cotações de referência do comparador: python cambio/atualizar.py"""
import json
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

PAGINA = Path(__file__).with_name("index.html")
MOEDAS = ("BRL", "ARS", "PYG", "UYU", "BOB")


def cotacao(moeda: str) -> tuple[float, int]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{moeda}=X?interval=1d&range=5d"
    pedido = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(pedido, timeout=30) as r:
        meta = json.load(r)["chart"]["result"][0]["meta"]
    preco = float(meta["regularMarketPrice"])
    if preco <= 0:
        raise ValueError(f"cotação inválida para {moeda}")
    return preco, int(meta["regularMarketTime"])


def main() -> None:
    dados = {m: cotacao(m) for m in MOEDAS}
    dia = datetime.fromtimestamp(min(t for _, t in dados.values()), timezone.utc).date().isoformat()
    novo = json.dumps({"data": dia, **{m: round(p, 4) for m, (p, _) in dados.items()}})
    texto, n = re.subn(r"/\*REF\*/.*?/\*FIM\*/", lambda _: f"/*REF*/{novo}/*FIM*/", PAGINA.read_text(encoding="utf-8"))
    if n != 1:
        raise SystemExit("não achei o lugar das cotações em index.html")
    PAGINA.write_text(texto, encoding="utf-8")
    print("atualizado:", novo)


if __name__ == "__main__":
    main()
