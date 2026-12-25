#!/usr/bin/env python3
"""AÇÕES MUNDO — varre as bolsas do mundo, acha ações explodindo, compra, realiza o lucro no alvo e repete.

Arquivo único, só biblioteca padrão (o pacote MetaTrader5 é necessário apenas para `simbolos`, `baixar` e `operar`).

    python acoes_mundo.py scan                 o que está explodindo agora em 17 países (não opera)
    python acoes_mundo.py backtest             a regra teria dado dinheiro? (treino × teste + grupo de controle)
    python acoes_mundo.py simbolos             quais ações a corretora oferece no MT5
    python acoes_mundo.py baixar               baixa o histórico D1 dessas ações para dados/acoes_mt5/
    python acoes_mundo.py backtest --csv-dir dados/acoes_mt5     o mesmo teste com os preços da corretora
    python acoes_mundo.py operar               mostra as ordens que mandaria (não envia)
    python acoes_mundo.py operar --enviar      envia as ordens — SOMENTE em conta DEMO

A REGRA (a mesma função decide no backtest e na operação):
    sinal    a ação fechou o dia subindo ≥ `gatilho`, com volume ≥ `vol_min` × a média de 20 dias,
             fechou perto da máxima do dia e acima da máxima dos 20 dias anteriores
    entrada  na abertura do pregão seguinte
    saída    alvo de lucro, stop de perda ou prazo máximo em pregões — o que vier primeiro
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import random
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import NamedTuple, Optional

AQUI = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(AQUI, "dados", "cache_acoes")
CSV_MT5 = os.path.join(AQUI, "dados", "acoes_mt5")
DIARIO = os.path.join(AQUI, "dados", "acoes_diario.csv")
MAGICO = 20261225          # identifica as ordens deste programa; as posições do outro robô nunca são tocadas
UA = {"User-Agent": "Mozilla/5.0"}

# país → (scanner do TradingView, custo estimado de ida e volta: corretagem + imposto de bolsa + spread + slippage)
PAISES: dict[str, float] = {
    "america": 0.0030, "canada": 0.0040, "brazil": 0.0040, "uk": 0.0090, "germany": 0.0040, "france": 0.0070,
    "italy": 0.0055, "spain": 0.0060, "netherlands": 0.0040, "switzerland": 0.0050, "sweden": 0.0040, "japan": 0.0040,
    "hongkong": 0.0060, "korea": 0.0060, "taiwan": 0.0075, "india": 0.0060, "australia": 0.0045,
}
CUSTO_PADRAO = 0.0050
# o mesmo, por sufixo da corretora (CFD não paga imposto de bolsa na compra) — também estimativa
CUSTO_CFD = {"US": 0.0030, "GB": 0.0040, "DE": 0.0040, "FR": 0.0040, "AU": 0.0045, "HK": 0.0060}
JUROS_CFD = 0.065           # estimativa: financiamento noturno de CFD comprado, ao ano, sobre o valor cheio da posição
SUFIXO = {"BMFBOVESPA": ".SA", "LSE": ".L", "XETR": ".DE", "MIL": ".MI", "BME": ".MC", "SIX": ".SW", "OMXSTO": ".ST",
          "TSE": ".T", "KRX": ".KS", "KOSDAQ": ".KQ", "TWSE": ".TW", "TPEX": ".TWO", "NSE": ".NS", "ASX": ".AX",
          "TSX": ".TO", "TSXV": ".V", "NASDAQ": "", "NYSE": "", "AMEX": ""}
SUBUNIDADE = {"GBX": ("GBP", 0.01), "GBp": ("GBP", 0.01), "ZAC": ("ZAR", 0.01), "ILA": ("ILS", 0.01)}


# ============================================================================ rede
def http_json(url: str, corpo: Optional[dict] = None, tentativas: int = 3):
    dados = json.dumps(corpo).encode() if corpo is not None else None
    cab = {**UA, **({"Content-Type": "application/json"} if dados else {})}
    ultimo: Optional[Exception] = None
    for i in range(tentativas):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=dados, headers=cab), timeout=25) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500 and e.code != 429:
                raise RuntimeError(f"{url}: {e}") from e
            ultimo = e
        except (OSError, ValueError) as e:
            ultimo = e
        if i + 1 < tentativas:
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"{url}: {ultimo}")


# ============================================================================ a regra
class Bar(NamedTuple):
    dia: str          # AAAA-MM-DD na bolsa da ação
    o: float
    h: float
    l: float
    c: float
    v: float


@dataclass(frozen=True)
class Regra:
    gatilho: float = 0.05      # alta mínima do dia do sinal
    vol_min: float = 2.0       # volume do dia ÷ média dos 20 dias anteriores
    perto_max: float = 0.70    # onde o fechamento caiu dentro do dia (1 = na máxima)
    alvo: float = 0.075        # lucro; 0 = sem alvo
    stop: float = 0.10
    prazo: int = 20            # pregões, contando o da entrada

    def texto(self) -> str:
        alvo = f"{self.alvo:.1%}" if self.alvo else "sem"
        return f"alta≥{self.gatilho:.0%} alvo {alvo} stop {self.stop:.0%} prazo {self.prazo}d"


def sinal(bars: list[Bar], i: int, r: Regra) -> Optional[float]:
    """Volume relativo se a barra JÁ FECHADA `i` é uma explosão; None se não. Só olha para trás."""
    if i < 21:
        return None
    b, ontem = bars[i], bars[i - 1].c
    if ontem <= 0 or b.c < ontem * (1 + r.gatilho) or b.h <= b.l:
        return None
    if b.c > ontem * 1.6:                         # > 60 % num dia: quase sempre erro de dado ou desdobramento
        return None
    if (b.c - b.l) / (b.h - b.l) < r.perto_max:
        return None
    ant = bars[i - 20:i]
    media = sum(x.v for x in ant) / 20
    if media <= 0 or b.v < r.vol_min * media or b.c <= max(x.h for x in ant):
        return None
    return b.v / media


def saida(bars: list[Bar], i: int, r: Regra) -> Optional[tuple[int, float, str]]:
    """Entrada na abertura da barra i → (barra da saída, preço, motivo). Stop e alvo no mesmo dia = conta o STOP."""
    ent = bars[i].o
    sl, tp = ent * (1 - r.stop), ent * (1 + r.alvo) if r.alvo else math.inf
    for j in range(i, min(i + r.prazo, len(bars))):
        b = bars[j]
        if j > i and b.o <= sl:
            return j, b.o, "stop"                 # abriu abaixo do stop: sai pior que o stop
        if j > i and b.o >= tp:
            return j, b.o, "alvo"
        if b.l <= sl:
            return j, sl, "stop"
        if b.h >= tp:
            return j, tp, "alvo"
    fim = i + r.prazo - 1
    return (fim, bars[fim].c, "prazo") if fim < len(bars) else None


# ============================================================================ universo e histórico
def simbolo_yahoo(tv: str, pais: str) -> Optional[str]:
    bolsa, _, nome = tv.partition(":")
    if "/" in nome:
        return None
    nome = nome.replace("_", "-").replace(".", "-").rstrip("-")
    if bolsa == "HKEX":
        return nome.zfill(4) + ".HK"
    if bolsa == "EURONEXT":
        return nome + {"france": ".PA", "netherlands": ".AS"}.get(pais, ".PA")
    return nome + SUFIXO[bolsa] if bolsa in SUFIXO else None


def scanner(pais: str, n: int, ordem: str, filtros: list[dict]) -> list[dict]:
    col = ["name", "description", "close", "change", "relative_volume_10d_calc", "Value.Traded", "currency"]
    base = [{"left": "is_primary", "operation": "equal", "right": True}, {"left": "type", "operation": "equal", "right": "stock"}]
    p = http_json(f"https://scanner.tradingview.com/{pais}/scan", {
        "columns": col, "filter": base + filtros, "sort": {"sortBy": ordem, "sortOrder": "desc"}, "range": [0, n]})
    out = []
    for d in p.get("data") or []:
        y = simbolo_yahoo(d["s"], pais)
        if y:
            out.append({"tv": d["s"], "yahoo": y, "pais": pais, **dict(zip(col, d["d"]))})
    return out


def cambio(moeda: str) -> float:
    """Quantos dólares vale 1 unidade da moeda."""
    moeda, mult = SUBUNIDADE.get(moeda, (moeda, 1.0))
    if moeda == "USD":
        return mult
    p = http_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{moeda}=X?range=5d&interval=1d")
    return mult / float(p["chart"]["result"][0]["meta"]["regularMarketPrice"])


def historico(yahoo: str, anos: int = 10, validade: float = 7 * 86400) -> list[Bar]:
    os.makedirs(CACHE, exist_ok=True)
    arq = os.path.join(CACHE, re.sub(r"[^\w.-]", "_", yahoo) + f"_{anos}y.json")
    if os.path.exists(arq) and time.time() - os.path.getmtime(arq) < validade:
        with open(arq, encoding="utf-8") as f:
            return [Bar(*x) for x in json.load(f)]
    p = http_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(yahoo)}?range={anos}y&interval=1d")
    res = p["chart"]["result"][0]
    q, fuso = res["indicators"]["quote"][0], res["meta"].get("gmtoffset", 0)
    bars = []
    for t, o, h, l, c, v in zip(res.get("timestamp") or [], *(q.get(k) or [] for k in ("open", "high", "low", "close", "volume"))):
        if None in (o, h, l, c) or min(o, h, l, c) <= 0:
            continue
        dia = datetime.fromtimestamp(t + fuso, timezone.utc).strftime("%Y-%m-%d")
        if not bars or bars[-1].dia != dia:
            bars.append(Bar(dia, o, max(o, h, l, c), min(o, h, l, c), c, v or 0))
    with open(arq, "w", encoding="utf-8") as f:
        json.dump(bars, f)
    return bars


def limpo(bars: list[Bar]) -> bool:
    """Descarta séries com saltos absurdos (desdobramento não ajustado, cotação errada)."""
    return len(bars) >= 300 and all(0.3 < b.c / a.c < 3 for a, b in zip(bars, bars[1:]))


def carregar_mundo(por_pais: int, paises: list[str]) -> dict[str, tuple[str, list[Bar]]]:
    itens: dict[str, str] = {}
    for p in paises:
        try:
            for x in scanner(p, por_pais, "market_cap_basic", []):
                itens.setdefault(x["yahoo"], p)
        except RuntimeError as e:
            print(f"  {p}: scanner falhou ({e})")
    print(f"universo: {len(itens)} ações de {len(set(itens.values()))} países — baixando histórico…", flush=True)

    def um(y: str):
        try:
            return y, historico(y)
        except (RuntimeError, KeyError, IndexError, TypeError):
            return y, []
    with ThreadPoolExecutor(8) as ex:
        dados = dict(ex.map(um, itens))
    bons = {y: (itens[y], b) for y, b in dados.items() if limpo(b)}
    print(f"com histórico aproveitável: {len(bons)} (descartadas {len(itens) - len(bons)})")
    return bons


def carregar_csv(pasta: str) -> dict[str, tuple[str, list[Bar]]]:
    out = {}
    for nome in sorted(os.listdir(pasta)):
        if nome.endswith(".csv"):
            with open(os.path.join(pasta, nome), encoding="utf-8", newline="") as f:
                b = [Bar(x["dia"], *(float(x[k]) for k in "ohlcv")) for x in csv.DictReader(f)]
            if limpo(b):
                out[nome[:-4]] = (nome[:-4].rpartition(".")[2], b)
    return out


# ============================================================================ backtest
class Trade(NamedTuple):
    simbolo: str
    entra: str
    sai: str
    ret: float         # líquido de custo
    motivo: str
    forca: float       # volume relativo do sinal
    i: int
    j: int


def achar_sinais(mundo: dict, r: Regra) -> list[tuple[str, int, float]]:
    out = []
    for s, (_, bars) in mundo.items():
        for i in range(21, len(bars) - 1):
            f = sinal(bars, i, r)
            if f is not None:
                out.append((s, i, f))
    return out


def liquido(pais: str, bars: list[Bar], i: int, j: int, preco: float, juros: float) -> float:
    noites = (datetime.fromisoformat(bars[j].dia) - datetime.fromisoformat(bars[i].dia)).days
    return preco / bars[i].o - 1 - (PAISES.get(pais) or CUSTO_CFD.get(pais, CUSTO_PADRAO)) - juros * noites / 365


def fazer_trades(mundo: dict, sinais: list[tuple[str, int, float]], r: Regra, juros: float = JUROS_CFD) -> list[Trade]:
    out = []
    for s, i, f in sinais:
        pais, bars = mundo[s]
        if bars[i].c < bars[i - 1].c * (1 + r.gatilho):
            continue
        x = saida(bars, i + 1, r)
        if x:
            j, preco, motivo = x
            ret = liquido(pais, bars, i + 1, j, preco, juros)
            out.append(Trade(s, bars[i + 1].dia, bars[j].dia, ret, motivo, f, i + 1, j))
    return out


def controle(mundo: dict, trades: list[Trade], r: Regra, seed: int = 7, juros: float = JUROS_CFD) -> list[Trade]:
    """Para cada operação, compra no MESMO dia uma ação SORTEADA do mesmo país, com a mesma saída."""
    rnd = random.Random(seed)
    por_pais: dict[str, list[str]] = {}
    for s, (p, _) in mundo.items():
        por_pais.setdefault(p, []).append(s)
    dias = {s: [b.dia for b in bars] for s, (_, bars) in mundo.items()}
    out = []
    for t in trades:
        pais = mundo[t.simbolo][0]
        for _ in range(10):
            s = rnd.choice(por_pais[pais])
            k = bisect_right(dias[s], t.entra) - 1
            if s == t.simbolo or k < 1 or dias[s][k] != t.entra:
                continue
            bars = mundo[s][1]
            x = saida(bars, k, r)
            if x:
                out.append(Trade(s, t.entra, bars[x[0]].dia, liquido(pais, bars, k, x[0], x[1], juros), x[2], 0.0, k, x[0]))
                break
    return out


def resumo(trades: list[Trade]) -> dict:
    if len(trades) < 2:
        return {"n": len(trades), "media": 0.0, "acerto": 0.0, "t": 0.0}
    por_mes: dict[str, list[float]] = {}          # operações do mesmo mês andam juntas: a estatística t usa a média de cada mês
    for t in trades:
        por_mes.setdefault(t.entra[:7], []).append(t.ret)
    m = [statistics.fmean(v) for v in por_mes.values()]
    ep = statistics.stdev(m) / math.sqrt(len(m)) if len(m) > 1 else 0
    return {"n": len(trades), "media": statistics.fmean(t.ret for t in trades),
            "acerto": sum(t.ret > 0 for t in trades) / len(trades), "t": statistics.fmean(m) / ep if ep else 0.0}


def carteira(mundo: dict, trades: list[Trade], capital: float, vagas: int, dias: list[str]) -> dict:
    """Capital único, `vagas` posições de tamanho igual, lucro reinvestido, sem alavancagem. O dinheiro de uma venda só volta no dia seguinte."""
    entradas: dict[str, list[Trade]] = {}
    for t in trades:
        entradas.setdefault(t.entra, []).append(t)
    caixa, abertas, curva, feitas = capital, {}, [], 0
    for dia in dias:
        patr = caixa + sum(v * (1 + u) for v, _, u in abertas.values())
        for t in sorted(entradas.get(dia, []), key=lambda x: -x.forca):
            if len(abertas) >= vagas:
                break
            if t.simbolo in abertas:
                continue
            valor = min(patr / vagas, caixa)
            if valor > 0:
                caixa -= valor
                abertas[t.simbolo] = (valor, t, 0.0)
                feitas += 1
        for s, (valor, t, u) in list(abertas.items()):
            if t.sai <= dia:
                caixa += valor * (1 + t.ret)
                del abertas[s]
            else:
                bars = mundo[s][1]
                k = t.i
                while k < t.j and bars[k + 1].dia <= dia:
                    k += 1
                abertas[s] = (valor, t, bars[k].c / bars[t.i].o - 1)
        curva.append(caixa + sum(v * (1 + u) for v, _, u in abertas.values()))
    pico, dd = capital, 0.0
    for x in curva:
        pico = max(pico, x)
        dd = max(dd, 1 - x / pico)
    fim = curva[-1] if curva else capital
    anos = max(len(dias) / 260, 0.1)
    return {"final": fim, "aa": (fim / capital) ** (1 / anos) - 1 if fim > 0 else -1.0, "dd": dd, "feitas": feitas}


GRADE = [Regra(gatilho=g, alvo=a, stop=s, prazo=p)
         for g in (0.05, 0.10) for a in (0.05, 0.075, 0.10, 0.0) for s in (0.03, 0.05, 0.10) for p in (5, 10, 20)]


def linha(nome: str, s: dict, c: dict) -> str:
    return (f"{nome:<46} {s['n']:>6} {s['acerto']:>6.0%} {s['media']:>+8.2%} {s['t']:>+6.1f} "
            f"{c['final']:>10,.0f} {c['aa']:>+7.1%} {c['dd']:>6.0%}")


def cmd_backtest(a) -> int:
    mundo = carregar_csv(a.csv_dir) if a.csv_dir else carregar_mundo(a.por_pais, a.paises)
    if not mundo:
        print("nenhum histórico para testar")
        return 1
    dias = sorted({b.dia for _, bars in mundo.values() for b in bars})
    corte = dias[int(len(dias) * 0.6)]
    d1, d2 = [d for d in dias if d < corte], [d for d in dias if d >= corte]
    sinais = achar_sinais(mundo, Regra(gatilho=min(r.gatilho for r in GRADE)))
    print(f"{len(mundo)} ações · {dias[0]} → {dias[-1]} · {len(sinais)} explosões encontradas")
    print(f"TREINO {d1[0]} → {d1[-1]} (escolhe a regra)   TESTE {d2[0]} → {d2[-1]} (a regra nunca viu)\n")
    res = []
    for r in GRADE:
        ts = fazer_trades(mundo, sinais, r, a.juros)
        # operação que atravessa o corte fica fora do treino
        tr, te = [t for t in ts if t.sai < corte], [t for t in ts if t.entra >= corte]
        res.append((r, tr, te, resumo(tr), carteira(mundo, tr, a.capital, a.vagas, d1)))
    cab = f"{'':<46} {'n':>6} {'acerto':>6} {'média/op':>8} {'t':>6} {'capital':>10} {'ao ano':>7} {'queda':>6}"

    pedido = [x for x in res if x[0].alvo]                     # o que foi pedido: vender com 5 % a 10 %
    print("Todas as regras com alvo de 5–10 %, no TESTE:")
    linhas = [(r, te, resumo(te), carteira(mundo, te, a.capital, a.vagas, d2)) for r, _, te, _, _ in pedido]
    ganham = sum(c["final"] > a.capital for *_, c in linhas)
    print(f"  {ganham} de {len(linhas)} terminaram com lucro · mediana ao ano {statistics.median(c['aa'] for *_, c in linhas):+.1%}"
          f" · média por operação {statistics.median(s['media'] for _, _, s, _ in linhas):+.2%} (mediana das regras)\n")

    for titulo, grupo in (("MELHOR REGRA DO TREINO COM ALVO 5–10 %", pedido), ("MELHOR REGRA DO TREINO SEM ALVO (só stop e prazo)", [x for x in res if not x[0].alvo])):
        r, tr, te, s1, c1 = max(grupo, key=lambda x: x[4]["final"])
        print(f"{titulo}: {r.texto()}\n{cab}")
        print(linha("  treino", s1, c1))
        print(linha("  TESTE", resumo(te), carteira(mundo, te, a.capital, a.vagas, d2)))
        ct = [controle(mundo, te, r, k, a.juros) for k in range(5)]
        rs = [resumo(x) for x in ct]
        cs = [carteira(mundo, x, a.capital, a.vagas, d2) for x in ct]
        med = lambda xs, k: statistics.fmean(x[k] for x in xs)  # noqa: E731
        print(linha("  controle: ação sorteada, mesmo dia e saída", {k: med(rs, k) if k != "n" else int(med(rs, k)) for k in rs[0]}, {k: med(cs, k) for k in cs[0]}))
        mot = {m: sum(t.motivo == m for t in te) / max(len(te), 1) for m in ("alvo", "stop", "prazo")}
        print("  saídas no teste: " + " · ".join(f"{k} {v:.0%}" for k, v in mot.items()) + "\n")
    for nome, y in (("ações do mundo (ACWI)", "ACWI"), ("S&P 500 (SPY)", "SPY")):
        try:
            b = [x for x in historico(y) if d2[0] <= x.dia <= d2[-1]]
        except (RuntimeError, KeyError, IndexError, TypeError):
            b = []
        if not b:
            continue
        pico = dd = 0.0
        for x in b:
            pico = max(pico, x.c)
            dd = max(dd, 1 - x.c / pico)
        f = b[-1].c / b[0].o
        print(f"comprar e segurar {nome} no período de teste: {a.capital:,.0f} → {a.capital * f:,.0f} "
              f"({f ** (260 / len(d2)) - 1:+.1%} ao ano, queda máxima {dd:.0%})")
    print("\nLimites: o universo são as empresas grandes de HOJE (as que quebraram não aparecem → resultado otimista); câmbio e\n"
          "dividendos fora da conta; custos e juros de CFD são estimativas. t acima de +2 sugere vantagem real; perto de 0 é sorte ou azar.")
    return 0


# ============================================================================ scan
def cmd_scan(a) -> int:
    achados = []

    def um(p: str) -> list[dict]:
        try:
            ls = scanner(p, 60, "change", [
                {"left": "change", "operation": "egreater", "right": a.gatilho * 100},
                {"left": "relative_volume_10d_calc", "operation": "egreater", "right": 2}])
            fx = {m: cambio(m) for m in {x["currency"] for x in ls}}
            return [{**x, "usd": (x["Value.Traded"] or 0) * fx[x["currency"]]} for x in ls]
        except (RuntimeError, KeyError, TypeError) as e:
            print(f"  {p}: sem dados ({e})")
            return []
    with ThreadPoolExecutor(6) as ex:
        for ls in ex.map(um, a.paises):
            achados += [x for x in ls if x["usd"] >= a.min_usd]
    achados.sort(key=lambda x: -x["change"])
    print(f"{len(achados)} ações subindo ≥ {a.gatilho:.0%}, volume ≥ 2× o normal e giro ≥ US$ {a.min_usd / 1e6:.0f} mi (último pregão de cada bolsa)\n")
    print(f"{'ação':<14}{'país':<13}{'alta':>8}{'volume':>9}{'giro US$ mi':>13}  empresa")
    for x in achados[:a.top]:
        print(f"{x['yahoo']:<14}{x['pais']:<13}{x['change']:>+7.1f}%{x['relative_volume_10d_calc']:>8.1f}x{x['usd'] / 1e6:>13,.0f}  {(x['description'] or '')[:42]}")
    return 0


# ============================================================================ MetaTrader 5
CAMINHO_ACAO = re.compile(r"share|stock|equit|a[cç][oõ]es", re.I)
SUFIXO_ACAO = re.compile(r"\.(US|UK|GB|DE|FR|AU|HK|ES|IT|NL|JP|CA|CH|SE|BR)$", re.I)


def e_acao(info) -> bool:
    caminho = (getattr(info, "path", "") or "").rpartition("\\")[0]
    if re.search(r"-(24|PERP)$", info.name, re.I) or re.search(r"indic|index|etf|perp", caminho, re.I):     # "-24" e "-PERP" repetem a mesma ação
        return False
    return bool(CAMINHO_ACAO.search(caminho) or SUFIXO_ACAO.search(info.name))


def ler_env(arq: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if os.path.exists(arq):
        with open(arq, encoding="utf-8-sig") as f:
            for ln in f:
                k, ig, v = ln.strip().partition("=")
                if ig and not k.startswith("#"):
                    out[k.strip()] = v.strip().strip('"')
    return out


def conectar():
    try:
        import MetaTrader5 as mt5  # type: ignore
    except ImportError:
        sys.exit("Falta o pacote do MetaTrader (só Windows). Rode:  pip install MetaTrader5")
    caminho = os.environ.get("MT5_PATH") or ler_env(os.path.join(AQUI, ".env")).get("MT5_PATH") \
        or r"C:\Program Files\Pepperstone MetaTrader 5\terminal64.exe"
    if not mt5.initialize(path=caminho):
        sys.exit(f"não conectou ao MT5 em {caminho}: {mt5.last_error()} — deixe o terminal aberto e logado")
    return mt5


def exigir_demo(mt5):
    c = mt5.account_info()
    if c is None or c.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
        mt5.shutdown()
        sys.exit("RECUSADO: esta conta não é DEMO. Este programa só envia ordens em conta demo.")
    return c


def acoes_mt5(mt5) -> list:
    return [s for s in (mt5.symbols_get() or []) if e_acao(s) and s.trade_mode == mt5.SYMBOL_TRADE_MODE_FULL]


def velas(mt5, nome: str, n: int) -> list[Bar]:
    """D1 em ordem cronológica; a última é a do pregão atual (ainda aberta) ou a do último pregão."""
    r = None
    for _ in range(4):                                  # na primeira vez o terminal ainda está buscando o histórico na corretora
        r = mt5.copy_rates_from_pos(nome, mt5.TIMEFRAME_D1, 0, n)
        if r is not None and len(r):
            break
        time.sleep(0.25)
    if r is None or not len(r):
        return []
    vol = "real_volume" if all(x["real_volume"] > 0 for x in r) else "tick_volume"     # nunca mistura as duas medidas na mesma série
    return [Bar(datetime.fromtimestamp(int(x["time"]), timezone.utc).strftime("%Y-%m-%d"), float(x["open"]), float(x["high"]), float(x["low"]),
                float(x["close"]), float(x[vol])) for x in r]


def cmd_simbolos(a) -> int:
    mt5 = conectar()
    grupos: dict[str, list[str]] = {}
    for s in acoes_mt5(mt5):
        grupos.setdefault(s.path.rpartition("\\")[0] or "?", []).append(s.name)
    for g, ns in sorted(grupos.items()):
        print(f"{len(ns):>5}  {g}   ex.: {', '.join(ns[:5])}")
    print(f"{sum(map(len, grupos.values()))} ações negociáveis nesta conta")
    if not grupos:
        print("nenhuma ação reconhecida — grupos existentes: " + ", ".join(sorted({s.path.partition(chr(92))[0] for s in mt5.symbols_get() or []})))
    mt5.shutdown()
    return 0


def cmd_baixar(a) -> int:
    mt5 = conectar()
    os.makedirs(CSV_MT5, exist_ok=True)
    ls = acoes_mt5(mt5)
    ok = 0
    for k, s in enumerate(ls, 1):
        ja = s.visible
        mt5.symbol_select(s.name, True)
        b = velas(mt5, s.name, 2600)[:-1]             # descarta o dia em formação
        if not ja:
            mt5.symbol_select(s.name, False)
        if b:
            ok += 1
            with open(os.path.join(CSV_MT5, re.sub(r'[\\/:*?"<>|]', "_", s.name) + ".csv"), "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["dia", *"ohlcv"])
                w.writerows(b)
        if k % 50 == 0 or k == len(ls):
            print(f"  {k}/{len(ls)} · {ok} com histórico", flush=True)
    mt5.shutdown()
    print(f"gravado em {CSV_MT5} — agora:  python acoes_mundo.py backtest --csv-dir dados/acoes_mt5")
    return 0 if ok else 1


def anotar(**k) -> None:
    os.makedirs(os.path.dirname(DIARIO), exist_ok=True)
    novo = not os.path.exists(DIARIO)
    campos = ["hora_utc", "acao", "simbolo", "lote", "preco", "stop", "alvo", "motivo", "resultado"]
    with open(DIARIO, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, campos)
        if novo:
            w.writeheader()
        w.writerow({"hora_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), **k})


def lote(mt5, info, preco: float, valor: float) -> float:
    """Maior lote cujo valor NOCIONAL (na moeda da conta) cabe em `valor` — sem alavancagem. 0 se nem o mínimo cabe."""
    if not info.trade_tick_size or not info.trade_tick_value:
        return 0.0
    por_lote = preco / info.trade_tick_size * info.trade_tick_value
    passo = info.volume_step or 1.0
    v = math.floor(valor / por_lote / passo + 1e-9) * passo
    v = min(v, info.volume_max or v)
    return round(v, 8) if v >= info.volume_min and v > 0 else 0.0


def preencher(mt5, info) -> int:
    fm = int(info.filling_mode or 0)
    return mt5.ORDER_FILLING_FOK if fm & 1 else mt5.ORDER_FILLING_IOC if fm & 2 else mt5.ORDER_FILLING_RETURN


def ordem(mt5, req: dict, enviar: bool, motivo: str) -> bool:
    compra = "position" not in req
    txt = f"{'COMPRA' if compra else 'VENDE'} {req['volume']:g} {req['symbol']} a {req['price']:g}" + (f" · stop {req['sl']:g} · alvo {req['tp'] or 'sem'}" if compra else "") + f" · {motivo}"
    if not enviar:
        print("  [não enviado] " + txt)
        return False
    exigir_demo(mt5)                                    # confere de novo a cada ordem: a conta pode ser trocada no terminal
    res = mt5.order_send(req)
    ok = res is not None and res.retcode in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_DONE_PARTIAL)
    det = "ok" if ok else f"recusada: {getattr(res, 'retcode', mt5.last_error())} {getattr(res, 'comment', '')}"
    print(f"  {txt} → {det}", flush=True)
    anotar(acao="compra" if compra else "venda", simbolo=req["symbol"], lote=req["volume"], preco=req["price"], stop=req.get("sl", ""),
           alvo=req.get("tp", ""), motivo=motivo, resultado=det)
    return ok


def minhas(mt5) -> list:
    return [p for p in (mt5.positions_get() or []) if p.magic == MAGICO]


def mercado_vivo(mt5, nome: str, relogio: dict) -> bool:
    """O tick mudou desde a última olhada? Compara com ele mesmo, então não depende do fuso do servidor."""
    t = mt5.symbol_info_tick(nome)
    if t is None or t.bid <= 0 or t.ask <= 0:
        return False
    antes = relogio.get(nome)
    relogio[nome] = t.time_msc
    return antes is not None and t.time_msc > antes


def gerir(mt5, r: Regra, enviar: bool, relogio: dict) -> None:
    """Alvo e stop ficam no servidor da corretora (valem com o PC desligado). Aqui só o prazo máximo."""
    for p in minhas(mt5):
        dia = datetime.fromtimestamp(p.time, timezone.utc).strftime("%Y-%m-%d")
        pregoes = sum(b.dia >= dia for b in velas(mt5, p.symbol, r.prazo + 5))
        vivo = mercado_vivo(mt5, p.symbol, relogio)
        if pregoes > r.prazo and vivo:                  # sai na abertura do pregão seguinte ao último do prazo
            info, t = mt5.symbol_info(p.symbol), mt5.symbol_info_tick(p.symbol)
            ordem(mt5, {"action": mt5.TRADE_ACTION_DEAL, "symbol": p.symbol, "volume": p.volume, "type": mt5.ORDER_TYPE_SELL, "position": p.ticket,
                        "price": t.bid, "deviation": 50, "magic": MAGICO, "comment": "acoes prazo", "type_time": mt5.ORDER_TIME_GTC,
                        "type_filling": preencher(mt5, info)}, enviar, f"prazo de {r.prazo} pregões")


def procurar(mt5, r: Regra) -> list[tuple[str, float, str]]:
    """(símbolo, volume relativo, dia do sinal) das ações cujo ÚLTIMO pregão fechado foi uma explosão."""
    out = []
    ls, sem = acoes_mt5(mt5), 0
    for k, s in enumerate(ls, 1):
        if k % 100 == 0:
            print(f"  examinando {k}/{len(ls)} ações…", end="\r", flush=True)
        if not s.visible:
            mt5.symbol_select(s.name, True)
        b = velas(mt5, s.name, 40)
        sem += len(b) < 23
        # b[-1] pode ser o pregão em andamento ou o último já encerrado; sem saber, avalia as duas e quem decide é a entrada
        achou = [(s.name, f, b[i].dia) for i in (len(b) - 2, len(b) - 1) if i >= 21 and (f := sinal(b, i, r)) is not None]
        out += achou
        if not s.visible and not achou:
            mt5.symbol_select(s.name, False)
    print(f"  examinadas {len(ls)} ações · {sem} sem histórico suficiente" + " " * 10, flush=True)
    return sorted(out, key=lambda x: -x[1])


def entrar(mt5, cands, r: Regra, a, relogio: dict, tentados: set) -> None:
    conta = mt5.account_info()
    pos = minhas(mt5)
    pend = {p.symbol for p in (mt5.positions_get() or [])}   # não empilha sobre posição de nenhum robô
    livres = a.vagas - len(pos)
    for nome, forca, dia in cands:
        if livres <= 0 or nome in pend or (nome, dia) in tentados:
            continue
        b = velas(mt5, nome, 40)
        # só entra no pregão SEGUINTE ao do sinal, com a barra do sinal já fechada e reavaliada
        if len(b) < 23 or b[-2].dia != dia or sinal(b, len(b) - 2, r) is None or not mercado_vivo(mt5, nome, relogio):
            continue
        info, t = mt5.symbol_info(nome), mt5.symbol_info_tick(nome)
        if (t.ask - t.bid) / t.ask > a.spread_max or abs(t.ask / b[-1].o - 1) > a.desvio_max:
            continue                                      # spread largo, ou o preço já se afastou da abertura testada
        v = lote(mt5, info, t.ask, min(conta.equity / a.vagas, conta.margin_free))
        if not v:
            tentados.add((nome, dia))
            print(f"  {nome}: o lote mínimo não cabe numa vaga de {conta.equity / a.vagas:,.0f}")
            continue
        sl, tp = round(t.ask * (1 - r.stop), info.digits), round(t.ask * (1 + r.alvo), info.digits) if r.alvo else 0.0
        tentados.add((nome, dia))
        if ordem(mt5, {"action": mt5.TRADE_ACTION_DEAL, "symbol": nome, "volume": v, "type": mt5.ORDER_TYPE_BUY, "price": t.ask, "sl": sl, "tp": tp,
                       "deviation": 50, "magic": MAGICO, "comment": "acoes explosao", "type_time": mt5.ORDER_TIME_GTC,
                       "type_filling": preencher(mt5, info)}, a.enviar, f"explosão de {dia}, volume {forca:.1f}x") or not a.enviar:
            livres -= 1


def cmd_operar(a) -> int:
    r = Regra(gatilho=a.gatilho, alvo=a.alvo, stop=a.stop, prazo=a.prazo)
    mt5 = conectar()
    c = exigir_demo(mt5)
    if a.enviar and not mt5.terminal_info().trade_allowed:
        mt5.shutdown()
        sys.exit("O botão Algotrading está desligado no MT5 — ligue e rode de novo.")
    print(f"conta DEMO {c.server} · patrimônio {c.equity:,.2f} {c.currency} · {a.vagas} vagas · {r.texto()}")
    print("ENVIANDO ordens na demo" if a.enviar else "modo ensaio: nada é enviado (use --enviar)")
    relogio: dict = {}
    tentados: set = set()
    cands: list = []
    pico, ultima = c.equity, 0.0
    try:
        while True:
            c = mt5.account_info()
            if c is None:
                print("  sem resposta do terminal — tentando de novo", flush=True)
                time.sleep(a.intervalo)
                continue
            pico = max(pico, c.equity)
            if time.time() - ultima > 1800:
                cands, ultima = procurar(mt5, r), time.time()
                print(f"[{datetime.now():%d/%m %H:%M}] patrimônio {c.equity:,.2f} · abertas {len(minhas(mt5))}/{a.vagas} · explosões: "
                      + (", ".join(f"{n} ({f:.1f}x)" for n, f, _ in cands[:8]) or "nenhuma"), flush=True)
            gerir(mt5, r, a.enviar, relogio)
            if os.path.exists(os.path.join(AQUI, "STOP_TRADING")):
                pass                                      # não abre nada novo; as abertas seguem com stop, alvo e prazo
            elif c.equity < pico * (1 - a.queda_max):
                print(f"  queda de {1 - c.equity / pico:.0%} desde o pico: sem novas compras", flush=True)
            else:
                entrar(mt5, cands, r, a, relogio, tentados)
            time.sleep(a.intervalo)
    except KeyboardInterrupt:
        print("\nencerrado — as posições abertas continuam com stop e alvo na corretora")
    finally:
        mt5.shutdown()
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description="Ações do mundo: scanner, backtest e operação em conta DEMO do MT5")
    sub = p.add_subparsers(dest="cmd", required=True)
    paises = lambda s: [x for x in s.split(",") if x in PAISES] or p.error("países: " + ",".join(PAISES))  # noqa: E731
    pad = Regra()
    s = sub.add_parser("scan", help="ações explodindo agora no mundo")
    s.add_argument("--paises", type=paises, default=list(PAISES))
    s.add_argument("--gatilho", type=float, default=pad.gatilho)
    s.add_argument("--min-usd", type=float, default=5e6, help="giro mínimo do dia em dólares")
    s.add_argument("--top", type=int, default=30)
    s.set_defaults(f=cmd_scan)
    b = sub.add_parser("backtest", help="a regra teria funcionado?")
    b.add_argument("--paises", type=paises, default=list(PAISES))
    b.add_argument("--por-pais", type=int, default=60)
    b.add_argument("--csv-dir")
    b.add_argument("--capital", type=float, default=11000)
    b.add_argument("--vagas", type=int, default=5)
    b.add_argument("--juros", type=float, default=JUROS_CFD, help="juros noturnos de CFD ao ano; 0 = ação de verdade")
    b.set_defaults(f=cmd_backtest)
    sub.add_parser("simbolos", help="ações oferecidas pela corretora").set_defaults(f=cmd_simbolos)
    sub.add_parser("baixar", help="histórico D1 da corretora em CSV").set_defaults(f=cmd_baixar)
    o = sub.add_parser("operar", help="roda a regra na conta DEMO do MT5")
    o.add_argument("--enviar", action="store_true", help="envia de verdade (só conta demo)")
    o.add_argument("--gatilho", type=float, default=pad.gatilho)
    o.add_argument("--alvo", type=float, default=pad.alvo)
    o.add_argument("--stop", type=float, default=pad.stop)
    o.add_argument("--prazo", type=int, default=pad.prazo)
    o.add_argument("--vagas", type=int, default=5)
    o.add_argument("--spread-max", type=float, default=0.004)
    o.add_argument("--desvio-max", type=float, default=0.01, help="distância máxima entre o preço e a abertura do dia")
    o.add_argument("--queda-max", type=float, default=0.15, help="para de comprar após esta queda desde o pico")
    o.add_argument("--intervalo", type=int, default=30)
    o.set_defaults(f=cmd_operar)
    a = p.parse_args(argv)
    if a.cmd == "operar" and not (0 < a.stop < 1 and 0 <= a.alvo < 5 and a.prazo >= 1 and a.vagas >= 1):
        p.error("stop e alvo são frações (0.05 = 5 %); prazo e vagas ≥ 1")
    return a.f(a)


if __name__ == "__main__":
    raise SystemExit(main())
