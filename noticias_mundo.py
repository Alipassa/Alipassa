#!/usr/bin/env python3
"""NOTÍCIAS MUNDO — quem ainda NÃO reagiu à notícia? Mapa líder → afetados, teste histórico e diário de previsões. Não envia ordens.

    python noticias_mundo.py radar       quem deu um salto agora, qual a notícia, e quais afetados ainda não andaram (anota no diário)
    python noticias_mundo.py avaliar     confere as previsões já vencidas do diário: acertou mais que o acaso?
    python noticias_mundo.py testar      10 anos: depois de um salto do líder, os afetados que ficaram parados andam?

O diário (dados/previsoes.csv) só vale se a previsão for escrita ANTES: a entrada é sempre a primeira abertura depois do registro.
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import re
import statistics
import sys
import urllib.parse
import urllib.request
from bisect import bisect_left, bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html import unescape
from typing import NamedTuple, Optional

import acoes_mundo as am

# Mapa econômico escrito ANTES de olhar os resultados. líder → [(afetado, sinal)]; -1 = o que ajuda o líder prejudica o afetado
ELOS: dict[str, list[tuple[str, int]]] = {
    # semicondutores e IA
    "NVDA": [("AMD", 1), ("AVGO", 1), ("MU", 1), ("SMCI", 1), ("DELL", 1), ("VRT", 1), ("ASML.AS", 1), ("IFX.DE", 1), ("0981.HK", 1), ("GEV", 1)],
    "MU": [("WDC", 1), ("STX", 1), ("LRCX", 1), ("AMAT", 1), ("ASML.AS", 1)],
    "ASML.AS": [("AMAT", 1), ("LRCX", 1), ("KLAC", 1), ("AIXA.DE", 1)],
    "TSM": [("ASML.AS", 1), ("AMAT", 1), ("KLAC", 1), ("0981.HK", 1), ("NVDA", 1)],
    "005930.KS": [("MU", 1), ("LRCX", 1), ("ASML.AS", 1), ("WDC", 1)],
    "TXN": [("ADI", 1), ("NXPI", 1), ("ON", 1), ("MCHP", 1), ("IFX.DE", 1)],
    # nuvem, software, consumo digital
    "MSFT": [("ORCL", 1), ("SAP.DE", 1), ("NOW", 1), ("CRM", 1)],
    "CRM": [("NOW", 1), ("SAP.DE", 1), ("ADBE", 1), ("WDAY", 1), ("SGE.L", 1)],
    "ACN": [("IBM", 1), ("CTSH", 1), ("CAP.PA", 1)],
    "META": [("GOOGL", 1), ("PINS", 1), ("SNAP", 1), ("TTD", 1)],
    "AMZN": [("SHOP", 1), ("EBAY", 1), ("ZAL.DE", 1)],
    "AAPL": [("QCOM", 1), ("SWKS", 1), ("CRUS", 1), ("2382.HK", 1)],
    # carros
    "TSLA": [("ALB", 1), ("1211.HK", 1), ("RIVN", 1)],
    "F": [("GM", 1), ("STLAM.MI", 1), ("VOW3.DE", 1), ("BMW.DE", 1), ("APTV", 1)],
    "VOW3.DE": [("BMW.DE", 1), ("MBG.DE", 1), ("RNO.PA", 1), ("CON.DE", 1), ("FR.PA", 1)],
    # luxo e esporte
    "MC.PA": [("RMS.PA", 1), ("KER.PA", 1), ("CFR.SW", 1), ("BRBY.L", 1), ("EL", 1), ("MONC.MI", 1)],
    "NKE": [("ADS.DE", 1), ("PUM.DE", 1), ("JD.L", 1), ("LULU", 1), ("UAA", 1), ("DKS", 1)],
    # bancos
    "JPM": [("BAC", 1), ("C", 1), ("BARC.L", 1), ("DBK.DE", 1), ("BNP.PA", 1)],
    "HSBA.L": [("STAN.L", 1), ("0005.HK", 1), ("BARC.L", 1), ("2388.HK", 1)],
    # saúde
    "NVO": [("LLY", 1), ("ZEAL.CO", 1), ("DVA", -1), ("RMD", -1)],
    "LLY": [("NVO", 1), ("RMD", -1), ("DVA", -1)],
    "UNH": [("ELV", 1), ("CI", 1), ("HUM", 1), ("CVS", 1), ("CNC", 1)],
    "TMO": [("DHR", 1), ("SRT3.DE", 1), ("DIM.PA", 1), ("LONN.SW", 1), ("A", 1)],
    # indústria, transporte, construção
    "CAT": [("DE", 1), ("CMI", 1), ("VOLV-B.ST", 1), ("SAND.ST", 1), ("EPI-A.ST", 1)],
    "FDX": [("UPS", 1), ("DHL.DE", 1), ("DSV.CO", 1), ("ODFL", 1)],
    "BA": [("AIR.PA", -1), ("SAF.PA", 1), ("RR.L", 1), ("HWM", 1)],
    "RHM.DE": [("BA.L", 1), ("HO.PA", 1), ("SAAB-B.ST", 1), ("LDO.MI", 1), ("LMT", 1), ("HAG.DE", 1)],
    "SHW": [("AKZA.AS", 1), ("PPG", 1)],
    "CRH": [("HEI.DE", 1), ("HOLN.SW", 1), ("VMC", 1), ("MLM", 1)],
    "DHI": [("LEN", 1), ("PHM", 1), ("PSN.L", 1), ("HD", 1), ("MAS", 1)],
    # consumo, varejo, viagem
    "WMT": [("TGT", 1), ("COST", 1), ("KR", 1), ("DG", 1)],
    "KO": [("PEP", 1), ("CCH.L", 1)],
    "DGE.L": [("RI.PA", 1), ("BF-B", 1), ("CPR.MI", 1), ("STZ", 1)],
    "BKNG": [("EXPE", 1), ("ABNB", 1), ("MAR", 1), ("IHG.L", 1), ("AC.PA", 1)],
    "DAL": [("UAL", 1), ("AAL", 1), ("IAG.L", 1), ("LHA.DE", 1), ("AF.PA", 1), ("QAN.AX", 1)],
    # China
    "0700.HK": [("NTES", 1), ("PDD", 1), ("9988.HK", 1), ("PRX.AS", 1)],
    "9988.HK": [("JD", 1), ("PDD", 1), ("3690.HK", 1), ("BIDU", 1)],
    # matérias-primas
    "CL=F": [("SHEL.L", 1), ("BP.L", 1), ("TTE.PA", 1), ("XOM", 1), ("OXY", 1), ("SLB", 1), ("HAL", 1), ("WDS.AX", 1), ("STO.AX", 1), ("0883.HK", 1),
             ("EQNR", 1), ("DAL", -1), ("UAL", -1), ("LHA.DE", -1), ("IAG.L", -1), ("EZJ.L", -1), ("QAN.AX", -1), ("CCL", -1)],
    "GC=F": [("NEM", 1), ("B", 1), ("NST.AX", 1), ("EVN.AX", 1), ("FRES.L", 1), ("AEM", 1)],
    "HG=F": [("FCX", 1), ("ANTO.L", 1), ("GLEN.L", 1), ("BHP.AX", 1), ("S32.AX", 1), ("SFR.AX", 1), ("SCCO", 1)],
    "NG=F": [("EQT", 1), ("AR", 1), ("LNG", 1), ("BAS.DE", -1), ("YAR.OL", 1), ("CF", -1)],
    "BTC-USD": [("COIN", 1), ("MSTR", 1), ("MARA", 1), ("RIOT", 1)],
    "FMG.AX": [("RIO.L", 1), ("BHP.AX", 1), ("VALE", 1), ("RIO.AX", 1)],
}
INDICE = {"": "SPY", "L": "^FTSE", "DE": "^GDAXI", "PA": "^FCHI", "AS": "^AEX", "AX": "^AXJO", "HK": "^HSI", "SW": "^SSMI", "MI": "FTSEMIB.MI",
          "MC": "^IBEX", "ST": "^OMX", "CO": "^OMXC25", "OL": "OBX.OL", "KS": "^KS11"}
# pregão em horas UTC (abre, fecha), arredondado contra nós; commodity e cripto "fecham" no fim do dia UTC
PREGAO = {"": (13.5, 21), "HK": (1.5, 8.2), "AX": (-1, 6.2), "KS": (0, 6.6)}
EUROPA = (7, 16.6)


def mercado(s: str) -> str:
    return s.rpartition(".")[2] if "." in s else ""


def horas(s: str) -> tuple[float, float]:
    if s.endswith("=F") or s.endswith("-USD"):
        return 0, 24
    return PREGAO.get(mercado(s), EUROPA)


def referencia(s: str) -> Optional[str]:
    return None if s.endswith("=F") or s.endswith("-USD") else INDICE.get(mercado(s))


class Caso(NamedTuple):
    dia: str
    lider: str
    afetado: str
    sinal: int          # direção esperada do afetado (+1 compra, -1 venda)
    choque: float       # salto anormal do líder
    ja: float           # quanto o afetado já andou NA DIREÇÃO esperada antes da entrada (descontado o índice)
    esperado: float     # quanto costuma andar junto (beta passado × salto)
    ret: dict           # prazo → retorno na direção, descontado o índice, antes de custo
    bruto: dict


class Serie:
    def __init__(self, bars):
        self.b, self.dias = bars, [x.dia for x in bars]

    def ate(self, dia: str) -> int:
        return bisect_right(self.dias, dia) - 1


def carregar(anos: int = 10, validade: float = 7 * 86400) -> dict[str, Serie]:
    nomes = set(ELOS) | {a for v in ELOS.values() for a, _ in v}
    nomes |= {r for r in map(referencia, nomes) if r}

    def um(y):
        try:
            b = am.historico(y, anos, validade)
            return y, Serie(b) if len(b) > 300 else None
        except (RuntimeError, KeyError, IndexError, TypeError):
            return y, None
    with ThreadPoolExecutor(8) as ex:
        d = dict(ex.map(um, sorted(nomes)))
    falta = [k for k, v in d.items() if v is None]
    if falta:
        print("sem histórico: " + ", ".join(falta))
    return {k: v for k, v in d.items() if v}


def anormais(s: Serie, idx: Optional[Serie]) -> list[float]:
    out = [0.0]
    for k in range(1, len(s.b)):
        r = s.b[k].c / s.b[k - 1].c - 1 if s.b[k - 1].c > 0 else 0
        if idx:
            i, j = idx.ate(s.dias[k]), idx.ate(s.dias[k - 1])
            if j >= 0:
                r -= idx.b[i].c / idx.b[j].c - 1
        out.append(r)
    return out


PRAZOS = (1, 5, 20)


def casos(d: dict[str, Serie], z_min: float = 3.0, minimo: float = 0.03) -> list[Caso]:
    an = {k: anormais(s, d.get(referencia(k) or "")) for k, s in d.items()}
    out = []
    for lider, elos in ELOS.items():
        if lider not in d:
            continue
        L, al = d[lider], an[lider]
        saltos = []
        for k in range(61, len(L.b)):
            dp = statistics.pstdev(al[k - 60:k])
            if dp > 0 and abs(al[k]) >= max(minimo, z_min * dp) and abs(al[k]) < 0.6:
                saltos.append(k)
        for af, sg in elos:
            if af not in d or referencia(af) not in d:
                continue
            A, I, aa = d[af], d[referencia(af)], an[af]
            for k in saltos:
                dia = L.dias[k]
                # primeira abertura do afetado DEPOIS do fechamento do líder
                mesmo_dia = horas(af)[0] >= horas(lider)[1]
                e = bisect_left(A.dias, dia) if mesmo_dia else bisect_right(A.dias, dia)
                a0 = A.ate(L.dias[k - 1])                      # último fechamento do afetado antes do salto
                i = I.ate(A.dias[e]) if e < len(A.b) else -1
                if e >= len(A.b) or a0 < 60 or e <= a0 or i < 0 or I.dias[i] != A.dias[e]:
                    continue
                i0 = I.ate(A.dias[a0])
                direcao = sg * (1 if al[k] > 0 else -1)
                ja = direcao * ((A.b[e].o / A.b[a0].c - 1) - (I.b[i].o / I.b[i0].c - 1))
                # beta do passado, casando por data
                xs, ys = [], []
                for q in range(max(1, k - 250), k):
                    m = A.ate(L.dias[q])
                    if m > 0 and A.dias[m] == L.dias[q]:
                        xs.append(al[q])
                        ys.append(aa[m])
                sxx = sum(x * x for x in xs)
                beta = sum(x * y for x, y in zip(xs, ys)) / sxx if sxx else 0
                ret, bruto = {}, {}
                for p in PRAZOS:
                    f = e + p - 1
                    if f < len(A.b):
                        g = I.ate(A.dias[f])
                        ra = A.b[f].c / A.b[e].o - 1
                        if abs(ra) < 1.5:
                            bruto[p] = direcao * ra
                            ret[p] = direcao * (ra - (I.b[g].c / I.b[i].o - 1))
                out.append(Caso(A.dias[e], lider, af, direcao, al[k], ja, abs(beta * al[k]), ret, bruto))
    return out


def medir(cs: list[Caso], p: int) -> tuple[int, float, float, float]:
    """n, média, acerto, t — agrupando por semana, porque casos da mesma semana não são independentes."""
    v = [(c.dia, c.ret[p]) for c in cs if p in c.ret]
    if len(v) < 10:
        return len(v), 0, 0, 0
    sem: dict[str, list[float]] = {}
    for dia, r in v:
        y, w, _ = datetime.fromisoformat(dia).isocalendar()
        sem.setdefault(f"{y}{w // (1 if p < 20 else 4)}", []).append(r)
    m = [statistics.fmean(x) for x in sem.values()]
    ep = statistics.stdev(m) / math.sqrt(len(m)) if len(m) > 1 else 0
    return len(v), statistics.fmean(r for _, r in v), sum(r > 0 for _, r in v) / len(v), statistics.fmean(m) / ep if ep else 0


GRUPOS = [
    ("todos", lambda c: True),
    ("ainda parado (< 1/3 do esperado)", lambda c: c.esperado >= 0.01 and c.ja < c.esperado / 3),
    ("andou CONTRA o esperado", lambda c: c.esperado >= 0.01 and c.ja < 0),
    ("já reagiu (> esperado)", lambda c: c.esperado >= 0.01 and c.ja > c.esperado),
    ("outro país", lambda c: mercado(c.lider) != mercado(c.afetado)),
    ("outro país e parado", lambda c: mercado(c.lider) != mercado(c.afetado) and c.esperado >= 0.01 and c.ja < c.esperado / 3),
    ("líder caiu, parado", lambda c: c.choque < 0 and c.esperado >= 0.01 and c.ja < c.esperado / 3),
    ("líder subiu, parado", lambda c: c.choque > 0 and c.esperado >= 0.01 and c.ja < c.esperado / 3),
]


def cmd_testar(a) -> int:
    d = carregar()
    cs = casos(d)
    corte = sorted(c.dia for c in cs)[0:1][0][:4]
    corte = str(int(corte) + 6) + "-01-01"
    print(f"{len(cs)} casos · {min(c.dia for c in cs)} → {max(c.dia for c in cs)} · retorno na direção esperada, descontado o índice do país, ANTES de custos")
    print(f"antes de {corte} = 1ª parte; depois = 2ª parte (confirmação)\n")
    print(f"{'grupo':<36}{'prazo':>6} | {'n':>6}{'média':>8}{'acerto':>7}{'t':>6} | {'n':>6}{'média':>8}{'acerto':>7}{'t':>6}")
    for nome, f in GRUPOS:
        g = [c for c in cs if f(c)]
        for p in PRAZOS:
            x, y = medir([c for c in g if c.dia < corte], p), medir([c for c in g if c.dia >= corte], p)
            print(f"{nome if p == 1 else '':<36}{p:>5}d | " + " | ".join(f"{n:>6}{m:>+8.2%}{h:>7.0%}{t:>+6.1f}" for n, m, h, t in (x, y)))
    return 0


# ============================================================================ diário de previsões
DIARIO = os.path.join(am.AQUI, "dados", "previsoes.csv")
CAMPOS = ["criado_utc", "origem", "ativo", "direcao", "prazo", "confianca", "ja_andou", "motivo", "fonte"]


def ler_diario() -> list[dict]:
    if not os.path.exists(DIARIO):
        return []
    with open(DIARIO, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def registrar(novas: list[dict]) -> int:
    """Não repete previsão do mesmo ativo, direção e origem enquanto a anterior ainda corre."""
    velhas, agora, n = ler_diario(), datetime.now(timezone.utc), 0
    os.makedirs(os.path.dirname(DIARIO), exist_ok=True)
    novo = not os.path.exists(DIARIO)
    with open(DIARIO, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, CAMPOS)
        if novo:
            w.writeheader()
        for x in novas:
            if any((v["origem"], v["ativo"], v["direcao"]) == (x["origem"], x["ativo"], x["direcao"])
                   and datetime.fromisoformat(v["criado_utc"]) + timedelta(days=int(v["prazo"]) * 1.5) > agora for v in velhas):
                continue
            x = {"criado_utc": agora.isoformat(timespec="seconds"), **x}
            w.writerow(x)
            velhas.append({k: str(v) for k, v in x.items()})
            n += 1
    return n


def momento(dia: str, hora: float) -> datetime:
    return datetime.fromisoformat(dia).replace(tzinfo=timezone.utc) + timedelta(hours=hora)


def conferir(v: dict, s: Serie, idx: Serie, agora: datetime) -> Optional[dict]:
    """None = ainda não abriu depois do registro. `fechada` só quando o último pregão do prazo terminou."""
    criado, (abre, fecha) = datetime.fromisoformat(v["criado_utc"]), horas(v["ativo"])
    e = next((k for k, d in enumerate(s.dias) if momento(d, abre) > criado), None)
    if e is None:
        return None
    f = min(e + int(v["prazo"]) - 1, len(s.b) - 1)
    i, j = idx.ate(s.dias[e]), idx.ate(s.dias[f])
    if i < 0 or idx.dias[i] != s.dias[e]:
        return None
    lado = 1 if v["direcao"] == "COMPRA" else -1
    bruto = lado * (s.b[f].c / s.b[e].o - 1)
    fechada = f == e + int(v["prazo"]) - 1 and momento(s.dias[f], fecha) < agora
    return {"entrada": s.dias[e], "bruto": bruto, "alem": bruto - lado * (idx.b[j].c / idx.b[i].o - 1), "fechada": fechada}


def cmd_avaliar(a) -> int:
    vs = ler_diario()
    if not vs:
        print("diário vazio — rode o radar primeiro")
        return 0
    nomes = {v["ativo"] for v in vs}
    nomes |= {r for r in map(referencia, nomes) if r}

    def um(y):
        try:
            return y, Serie(am.historico(y, 2, 900))
        except (RuntimeError, KeyError, IndexError, TypeError):
            return y, None
    with ThreadPoolExecutor(8) as ex:
        d = dict(ex.map(um, sorted(nomes)))
    agora, placar = datetime.now(timezone.utc), {}
    print(f"{'registro':<12}{'origem':<8}{'ativo':<10}{'lado':<8}{'prazo':>5}{'resultado':>11}{'além do índice':>16}  situação")
    for v in vs:
        s, idx = d.get(v["ativo"]), d.get(referencia(v["ativo"]) or "")
        r = conferir(v, s, idx, agora) if s and idx else None
        txt = f"{r['bruto']:>+11.1%}{r['alem']:>+16.1%}  {'ENCERRADA' if r['fechada'] else 'em andamento'}" if r else f"{'—':>11}{'—':>16}  " + ("aguardando a abertura" if s and idx else "sem preço")
        print(f"{v['criado_utc'][:10]:<12}{v['origem']:<8}{v['ativo']:<10}{v['direcao']:<8}{v['prazo']:>4}d{txt}")
        if r and r["fechada"]:
            placar.setdefault(v["origem"], []).append(r["alem"])
    print()
    for o, xs in placar.items():
        n, k = len(xs), sum(x > 0 for x in xs)
        sorte = sum(math.comb(n, q) for q in range(k, n + 1)) / 2 ** n
        print(f"{o}: {k} acertos em {n} ({k / n:.0%}) · média além do índice {statistics.fmean(xs):+.2%} antes de custos · chance de ser só sorte: {sorte:.0%}")
        if n < 200:
            print(f"  ainda é pouco para concluir: faltam {200 - n} previsões encerradas para 200")
    if not placar:
        print("nenhuma previsão encerrada ainda")
    return 0


def manchetes(busca: str, n: int = 2) -> list[str]:
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": busca + " when:4d", "hl": "en-US", "gl": "US", "ceid": "US:en"})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=am.UA), timeout=20) as r:
            x = r.read().decode("utf-8", "replace")
    except OSError:
        return []
    return [unescape(t) for t in re.findall(r"<item><title>(.*?)</title>", x, re.S)[:n]]


def nome_empresa(y: str) -> str:
    try:
        m = am.http_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(y)}?range=1d&interval=1d")["chart"]["result"][0]["meta"]
        return m.get("shortName") or m.get("longName") or y
    except (RuntimeError, KeyError, IndexError, TypeError):
        return y


def cmd_radar(a) -> int:
    d = carregar(2, 1800)
    an = {k: anormais(s, d.get(referencia(k) or "")) for k, s in d.items()}
    limite = (datetime.now(timezone.utc) - timedelta(days=a.dias)).strftime("%Y-%m-%d")
    novas, achou = [], False
    for lider, elos in ELOS.items():
        if lider not in d:
            continue
        L, al = d[lider], an[lider]
        saltos = [k for k in range(61, len(L.b)) if L.dias[k] >= limite and abs(al[k]) >= max(0.03, a.z * statistics.pstdev(al[k - 60:k]))]
        if not saltos:
            continue
        k, achou = saltos[-1], True
        nome = nome_empresa(lider)
        print(f"\n{nome} ({lider}) {al[k]:+.1%} além do índice em {L.dias[k]}")
        for m in manchetes(nome):
            print(f"   notícia: {m[:140]}")
        for af, sg in elos:
            ref = referencia(af)
            if af not in d or ref not in d:
                continue
            A, aa = d[af], an[af]
            a0, passado = A.ate(L.dias[k - 1]), {x: r for x, r in zip(A.dias, aa)}
            par = [(al[q], passado[L.dias[q]]) for q in range(max(1, k - 250), k) if L.dias[q] in passado]
            sxx = sum(x * x for x, _ in par)
            esperado = abs(sum(x * y for x, y in par) / sxx * al[k]) if sxx else 0
            lado = sg * (1 if al[k] > 0 else -1)
            ja = lado * sum(aa[a0 + 1:])
            parado = esperado >= 0.01 and ja < esperado / 3
            print(f"   {'COMPRA' if lado > 0 else 'VENDA':<7}{af:<9} costuma andar {esperado:.1%} · já andou {ja:+.1%}  " + ("<- ainda parado" if parado else "descartado: " + ("ligação fraca" if esperado < 0.01 else "já reagiu")))
            if parado:
                novas.append({"origem": "radar", "ativo": af, "direcao": "COMPRA" if lado > 0 else "VENDA", "prazo": 5, "confianca": 50,
                              "ja_andou": f"{ja:+.1%}", "motivo": f"{lider} {al[k]:+.1%} em {L.dias[k]}; esperado {esperado:.1%}", "fonte": "mapa líder-afetado"})
    if not achou:
        print("nenhum líder deu um salto fora do normal nos últimos dias")
    print(f"\n{registrar(novas)} previsões novas anotadas em {DIARIO} — nenhuma ordem foi enviada")
    print("Aviso: no teste de 10 anos esta regra funcionou até 2022 e parou de funcionar depois. É observação, não recomendação.")
    return 0


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("testar").set_defaults(f=cmd_testar)
    sub.add_parser("avaliar").set_defaults(f=cmd_avaliar)
    r = sub.add_parser("radar")
    r.add_argument("--dias", type=int, default=5)
    r.add_argument("--z", type=float, default=2.5, help="tamanho do salto em desvios-padrão")
    r.set_defaults(f=cmd_radar)
    a = p.parse_args(argv)
    return a.f(a)


if __name__ == "__main__":
    raise SystemExit(main())
