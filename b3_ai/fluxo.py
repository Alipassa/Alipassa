"""Fluxo de agressão do mini índice (times & trades do MetaTrader): quem está apertando o botão — comprador ou vendedor.

Cada negócio da B3 tem um lado agressor: quem aceitou o preço da oferta (compra agressora) ou da demanda (venda agressora).
O saldo entre os dois (o "delta") mostra quem está empurrando o preço, algo que o gráfico e as notícias não mostram.

O que este módulo faz:

* `collect`  : baixa do MetaTrader os negócios de cada pregão (o contrato em negociação em cada dia) e guarda um resumo a cada
               5 min em dados/fluxo/ (compras e vendas agressoras, lotes grandes, preço). Só baixa os dias que faltam.
* `study`    : testa, com custo, se o fluxo antecipa o mini índice — no resto do dia e nos 30 min seguintes. Escolhe a regra na
               1ª metade dos dias e confere na 2ª. Grava o resultado em dados/fluxo_estudo.json.
* `LiveFlow` : o saldo de hoje, ao vivo, para o painel. Só vira sinal se o estudo aprovar a regra.

Somente leitura: nada aqui envia ordens.
"""

from __future__ import annotations

import json
import math
import os
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from . import simulate as SIM, stats as st
from .data import calendar as cal

FLAG_BUY, FLAG_SELL = 32, 64          # TICK_FLAG_BUY / TICK_FLAG_SELL do MetaTrader 5
LOTE_GRANDE = 50                      # contratos num só negócio: "players grandes"
BUCKET = 300                          # 5 min
ABRE, FECHA = 9 * 60, 18 * 60 + 25    # pregão do mini índice (horário de Brasília)
HORARIOS = (9 * 60 + 15, 9 * 60 + 30, 10 * 60, 10 * 60 + 30, 11 * 60, 12 * 60)
LIMIARES = (0.03, 0.05, 0.08, 0.12)
MESES = {2: "G", 4: "J", 6: "M", 8: "Q", 10: "V", 12: "Z"}
MIN_DIAS = 30


def hm(m: int) -> str:
    return f"{m // 60}h{m % 60:02d}"


# ============================================================================= contratos
def win_contracts(d: date) -> list[str]:
    """Contratos do mini índice que podem ser o mais negociado em `d`: o que vence a seguir e o próximo."""
    out = []
    y, m = d.year, d.month + (d.month % 2)            # próximo mês par (o próprio, se par)
    if m > 12:
        y, m = y + 1, 2
    for _ in range(3):
        e = cal.win_expiry(y, m)
        if e >= d:
            out.append((f"WIN{MESES[m]}{y % 100:02d}"))
        m += 2
        if m > 12:
            y, m = y + 1, 2
        if len(out) == 2:
            break
    return out


# ============================================================================= agregação
class Agg:
    """Resumo a cada 5 min, alimentado aos poucos. O lado agressor vem do MetaTrader (B3); sem ele, regra de tick: negócio na
    oferta ou acima do último preço = compra agressora, na demanda ou abaixo = venda; sem mudança, repete o anterior."""

    def __init__(self, shift_s: int = 0) -> None:
        self.shift = shift_s                 # segundos a somar ao horário do servidor para chegar ao de Brasília
        self.B: dict[int, dict] = {}
        self.by_flag: Optional[bool] = None
        self.last_p: Optional[float] = None
        self.last_s = 0

    def add(self, times_s, prices, vols, flags, bids=None, asks=None) -> None:
        n = len(prices)
        if not n:
            return
        if self.by_flag is None:
            self.by_flag = sum(1 for f in flags if int(f) & (FLAG_BUY | FLAG_SELL)) >= 0.5 * n
        B = self.B
        for i in range(n):
            p = float(prices[i])
            if p <= 0:
                continue
            f = int(flags[i])
            if self.by_flag:
                sd = 1 if f & FLAG_BUY else -1 if f & FLAG_SELL else 0
            else:
                ak = float(asks[i]) if asks is not None else 0.0
                bd = float(bids[i]) if bids is not None else 0.0
                if ak > 0 and p >= ak:
                    sd = 1
                elif bd > 0 and p <= bd:
                    sd = -1
                elif self.last_p is not None and p != self.last_p:
                    sd = 1 if p > self.last_p else -1
                else:
                    sd = self.last_s
                self.last_p, self.last_s = p, sd
            mod = ((int(times_s[i]) + self.shift) % 86400) // 60
            if mod < ABRE or mod > FECHA + 5:
                continue
            k = mod - mod % 5
            v = float(vols[i])
            t = int(times_s[i])
            b = B.get(k)
            if b is None:
                b = B[k] = {"m": k, "o": p, "h": p, "l": p, "c": p, "vb": 0.0, "vs": 0.0, "bb": 0.0, "bs": 0.0, "n": 0, "_a": t, "_z": t}
            if p > b["h"]:
                b["h"] = p
            if p < b["l"]:
                b["l"] = p
            if t < b["_a"]:                  # negócio mais antigo chegando depois (busca do trecho que faltava)
                b["o"], b["_a"] = p, t
            if t >= b["_z"]:
                b["c"], b["_z"] = p, t
            b["n"] += 1
            if sd > 0:
                b["vb"] += v
                if v >= LOTE_GRANDE:
                    b["bb"] += v
            elif sd < 0:
                b["vs"] += v
                if v >= LOTE_GRANDE:
                    b["bs"] += v

    def result(self) -> dict:
        return {"buckets": [{x: y for x, y in self.B[k].items() if x[0] != "_"} for k in sorted(self.B)],
                "lado": None if self.by_flag is None else "B3" if self.by_flag else "regra de tick"}


def aggregate(times_s, prices, vols, flags, bids=None, asks=None, shift_s: int = 0) -> dict:
    """Negócios de um pregão → {"buckets": [...], "lado": "B3" | "regra de tick"}."""
    a = Agg(shift_s)
    a.add(times_s, prices, vols, flags, bids, asks)
    return a.result()


def _columns(ticks: Any) -> Optional[tuple]:
    """Ticks do MetaTrader (array com campos) ou lista de dicts → colunas (t_s, preço, volume, flags, bid, ask)."""
    if ticks is None or len(ticks) == 0:
        return None
    names = getattr(getattr(ticks, "dtype", None), "names", None)
    if names:
        vol = "volume_real" if "volume_real" in names else "volume"
        g = lambda c: ticks[c].tolist() if c in names else None  # noqa: E731
        return ([int(x) // 1000 for x in g("time_msc")], g("last"), g(vol), g("flags"), g("bid"), g("ask"), g("time_msc"))
    vol = "volume_real" if "volume_real" in ticks[0] else "volume"
    return ([int(t["time_msc"]) // 1000 for t in ticks], [t["last"] for t in ticks], [t[vol] for t in ticks],
            [t["flags"] for t in ticks], [t.get("bid", 0) for t in ticks], [t.get("ask", 0) for t in ticks],
            [int(t["time_msc"]) for t in ticks])


def aggregate_ticks(ticks: Any, shift_s: int = 0) -> dict:
    c = _columns(ticks)
    if not c:
        return {"buckets": [], "lado": None}
    return aggregate(*c[:6], shift_s=shift_s)


# ============================================================================= coleta (MetaTrader)
def _dir(data_dir: str) -> str:
    p = os.path.join(data_dir, "fluxo")
    os.makedirs(p, exist_ok=True)
    return p


def load_days(data_dir: str) -> list[dict]:
    p = os.path.join(data_dir, "fluxo")
    if not os.path.isdir(p):
        return []
    out = []
    for f in sorted(os.listdir(p)):
        if f.startswith("WIN_") and f.endswith(".json"):
            try:
                with open(os.path.join(p, f), encoding="utf-8") as fh:
                    d = json.load(fh)
                if d.get("buckets"):
                    out.append(d)
            except (OSError, ValueError):
                pass
    return out


def fetch_day(mt5: Any, sym: str, day0: datetime, wait: float = 2.0) -> Any:
    """Negócios de um pregão (day0 = 0h do dia no horário do servidor). O terminal baixa o histórico de negócios do servidor da
    corretora sob demanda: a 1ª pedida pode voltar vazia ou só com parte do dia. Insiste algumas vezes e, se ainda faltar o começo,
    tenta também pela contagem (copy_ticks_from)."""
    import time
    a, b = day0 + timedelta(hours=8, minutes=50), day0 + timedelta(hours=18, minutes=40)
    best = None
    for k in range(4):
        t = mt5.copy_ticks_range(sym, a, b, mt5.COPY_TICKS_TRADE)
        if t is not None and len(t) and (best is None or len(t) > len(best)):
            best = t
        c = _columns(best) if best is not None else None
        if c and (c[0][0] - int(a.timestamp())) < 30 * 60:      # já começa perto da abertura
            return best
        if wait and k < 3:
            time.sleep(wait * (k + 1))
    try:
        t = mt5.copy_ticks_from(sym, a, 4_000_000, mt5.COPY_TICKS_TRADE)
        if t is not None and len(t):
            c = _columns(t)
            keep = [i for i, x in enumerate(c[0]) if x < int(b.timestamp())]
            if len(keep) > (len(best) if best is not None else 0):
                best = t[: keep[-1] + 1] if hasattr(t, "dtype") else [t[i] for i in keep]
    except Exception:  # noqa: BLE001
        pass
    return best


def diagnose(mt5: Any, offset_h: float, days: int = 8) -> str:
    """O que o MetaTrader entrega de negócios do mini índice: por dia, contrato, quantidade, primeiro e último negócio, erro."""
    import time
    srv = timedelta(hours=offset_h + 3)
    L = [f"Diagnóstico do fluxo — {datetime.now():%d/%m/%Y %H:%M}", f"fuso do servidor detectado: UTC{offset_h:+.0f}"]
    try:
        ti = mt5.terminal_info()
        L.append(f"terminal: {getattr(ti, 'name', '?')} · conectado={getattr(ti, 'connected', '?')} · "
                 f"máx. barras no gráfico={getattr(ti, 'maxbars', '?')}")
    except Exception:  # noqa: BLE001
        pass
    today = date.today()
    n = 0
    for back in range(0, 40):
        d = today - timedelta(days=back)
        if not cal.is_b3_day(d):
            continue
        n += 1
        if n > days:
            break
        t0 = datetime(d.year, d.month, d.day, tzinfo=timezone.utc) + srv
        for sym in win_contracts(d):
            ok = mt5.symbol_select(sym, True)
            if not ok:
                L.append(f"{d} {sym}: símbolo não disponível ({mt5.last_error()})")
                continue
            for k in range(3):
                t = mt5.copy_ticks_range(sym, t0 + timedelta(hours=8, minutes=50), t0 + timedelta(hours=18, minutes=40), mt5.COPY_TICKS_TRADE)
                c = _columns(t)
                if c:
                    fl = sum(1 for f in c[3] if int(f) & (FLAG_BUY | FLAG_SELL))
                    f0 = datetime.fromtimestamp(c[0][0], tz=timezone.utc).strftime("%H:%M:%S")
                    f1 = datetime.fromtimestamp(c[0][-1], tz=timezone.utc).strftime("%H:%M:%S")
                    L.append(f"{d} {sym} tentativa {k + 1}: {len(c[0]):,} negócios, primeiro {f0}, último {f1} (horário do servidor), "
                             f"com lado agressor {fl / len(c[0]) * 100:.0f}%".replace(",", "."))
                else:
                    L.append(f"{d} {sym} tentativa {k + 1}: nenhum negócio ({mt5.last_error()})")
                time.sleep(2)
            try:
                t = mt5.copy_ticks_from(sym, t0 + timedelta(hours=8, minutes=50), 100, mt5.COPY_TICKS_TRADE)
                c = _columns(t)
                L.append(f"{d} {sym} pela contagem: " + (f"primeiro negócio {datetime.fromtimestamp(c[0][0], tz=timezone.utc):%d/%m %H:%M:%S}"
                                                         if c else f"nada ({mt5.last_error()})"))
            except Exception as e:  # noqa: BLE001
                L.append(f"{d} {sym} pela contagem: erro {e}")
    return "\n".join(L)


def collect(mt5: Any, data_dir: str, days: int = 120, log=print, offset_h: float = -3.0, wait: float = 2.0) -> dict:
    """Baixa os pregões que faltam (até `days` dias corridos para trás). `mt5` é o módulo MetaTrader5 já inicializado;
    `offset_h` é o fuso do servidor (B3: -3, horário de Brasília)."""
    srv = timedelta(hours=offset_h + 3)           # horário do servidor = Brasília + srv
    shift = int(-srv.total_seconds())
    folder = _dir(data_dir)
    today = date.today()
    got = skipped = empty = 0
    lado = set()
    for back in range(days, -1, -1):
        d = today - timedelta(days=back)
        if not cal.is_b3_day(d):
            continue
        path = os.path.join(folder, f"WIN_{d.isoformat()}.json")
        if os.path.exists(path) and d < today:
            skipped += 1
            continue
        t0 = datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
        best, best_v = None, -1.0
        for sym in win_contracts(d):                      # o contrato mais negociado no dia
            if not mt5.symbol_select(sym, True):
                continue
            r = mt5.copy_rates_range(sym, mt5.TIMEFRAME_D1, t0, t0 + timedelta(hours=23))
            v = float(r[-1]["real_volume"]) if r is not None and len(r) else 0.0
            if v > best_v:
                best, best_v = sym, v
        if not best:
            empty += 1
            continue
        ticks = fetch_day(mt5, best, t0 + srv, wait=wait)
        ag = aggregate_ticks(ticks, shift)
        if not ag["buckets"]:
            empty += 1
            if back <= 10 or empty <= 3:
                log(f"  {d.isoformat()} {best}: o MetaTrader não entregou negócios ({mt5.last_error()})")
            continue
        lado.add(ag["lado"])
        rec = {"data": d.isoformat(), "simbolo": best, "lado": ag["lado"], "buckets": ag["buckets"]}
        if d < today:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(rec, fh)
        got += 1
        bk = ag["buckets"]
        log(f"  {d.isoformat()} {best}: {sum(b['n'] for b in bk):,} negócios, de {hm(bk[0]['m'])} a {hm(bk[-1]['m'] + 5)}".replace(",", "."))
    return {"baixados": got, "ja_tinha": skipped, "sem_dados": empty, "lado": sorted(x for x in lado if x)}


# ============================================================================= estudo
def _cum(bk: list[dict], until: int) -> tuple[float, float, float, float, Optional[float]]:
    """Até o minuto `until` (exclusive): saldo, volume, saldo dos lotes grandes, saldo dos últimos 15 min e o preço."""
    sel = [b for b in bk if b["m"] < until]
    if not sel:
        return 0.0, 0.0, 0.0, 0.0, None
    dl = sum(b["vb"] - b["vs"] for b in sel)
    vol = sum(b["vb"] + b["vs"] for b in sel)
    big = sum(b["bb"] - b["bs"] for b in sel)
    last15 = sum(b["vb"] - b["vs"] for b in sel if b["m"] >= until - 15)
    return dl, vol, big, last15, sel[-1]["c"]


def _price_at(bk: list[dict], m: int) -> Optional[float]:
    sel = [b for b in bk if b["m"] < m]
    return sel[-1]["c"] if sel else None


def _eval(rows: list[tuple[str, int, float]]) -> dict:
    """rows: (data, lado, pontos a favor do lado comprado). → n, acerto, ganho líquido médio, t."""
    rows = [r for r in rows if r[1]]
    if not rows:
        return {"n": 0}
    v = [s * p * SIM.POINT["WIN"] - SIM.cost("WIN") for _d, s, p in rows]
    n = len(v)
    m = st.mean(v)
    sd = st.std(v) or 1e-9
    return {"n": n, "acerto": sum(1 for x in v if x > 0) / n, "liq": m, "t": m / (sd / math.sqrt(n))}


def _rules(days: list[dict]) -> dict[str, list[tuple[str, int, float]]]:
    """Todas as variações testadas → linhas (data, lado, resultado em pontos)."""
    R: dict[str, list] = {}
    for d in days:
        bk = d["buckets"]
        if len(bk) < 60:
            continue
        close = bk[-1]["c"]
        op = bk[0]["o"]
        for T in HORARIOS:
            dl, vol, big, _l15, pT = _cum(bk, T)
            if not vol or pT is None:
                continue
            x, fut = dl / vol, close - pT
            for th in LIMIARES:
                s = 1 if x >= th else -1 if x <= -th else 0
                R.setdefault(f"fav|{T}|{th}", []).append((d["data"], s, fut))
                R.setdefault(f"contra|{T}|{th}", []).append((d["data"], -s, fut))
                mv = pT - op                                       # absorção: preço para um lado, agressão para o outro
                R.setdefault(f"diverg|{T}|{th}", []).append((d["data"], s if s and mv * s < 0 else 0, fut))
            bg = big / vol
            for th in (0.01, 0.02, 0.04):
                s = 1 if bg >= th else -1 if bg <= -th else 0
                R.setdefault(f"grandes|{T}|{th}", []).append((d["data"], s, fut))
        # curto prazo: saldo dos últimos 15 min → próximos 30 min (a cada 15 min, 10h às 17h)
        for T in range(10 * 60, 17 * 60 + 1, 15):
            dl, vol, _b, l15, pT = _cum(bk, T)
            p30 = _price_at(bk, T + 30)
            if pT is None or p30 is None:
                continue
            v15 = sum(b["vb"] + b["vs"] for b in bk if T - 15 <= b["m"] < T) or 1
            for th in LIMIARES:
                s = 1 if l15 / v15 >= th * 2 else -1 if l15 / v15 <= -th * 2 else 0
                R.setdefault(f"curto|{T}|{th}", []).append((d["data"], s, p30 - pT))
    return R


NOMES = {"fav": "a favor do saldo acumulado desde a abertura, até o fechamento",
         "contra": "contra o saldo acumulado (exaustão), até o fechamento",
         "diverg": "absorção: preço foi para um lado e a agressão para o outro → segue a agressão, até o fechamento",
         "grandes": "a favor do saldo dos lotes grandes (50+ contratos), até o fechamento",
         "curto": "saldo dos últimos 15 min → próximos 30 min"}


def _family(key: str) -> tuple[str, int]:
    f, T, _th = key.split("|")
    return f, int(T)


def study(days: list[dict], gaps: Optional[dict[str, dict]] = None) -> dict:
    """Escolhe, na 1ª metade dos dias, o limiar de cada variação com o resultado mais firme (maior t); confere na 2ª. `gaps`: {data: ficha do gap forte}."""
    days = sorted(days, key=lambda d: d["data"])
    out: dict = {"dias": len(days), "periodo": [days[0]["data"], days[-1]["data"]] if days else None,
                 "lado": sorted({d.get("lado") for d in days if d.get("lado")}), "regras": [], "escolhida": None}
    if len(days) < MIN_DIAS:
        out["veredito"] = f"poucos pregões ({len(days)}); são precisos pelo menos {MIN_DIAS}"
        return out
    cut = days[len(days) // 2]["data"]
    out["corte"] = cut
    R = _rules(days)
    fams: dict[tuple, list[str]] = {}
    for k in R:
        fams.setdefault(_family(k), []).append(k)
    for (f, T), keys in sorted(fams.items()):
        best, best_e = None, None
        for k in keys:
            e1 = _eval([r for r in R[k] if r[0] < cut])
            if e1["n"] >= 10 and (best_e is None or e1["t"] > best_e["t"]):
                best, best_e = k, e1
        if not best:
            continue
        e2 = _eval([r for r in R[best] if r[0] >= cut])
        if not e2["n"]:
            continue
        # critério duro (dezenas de variações testadas): forte já na 1ª metade e de novo na 2ª, com casos suficientes
        ok = bool(best_e["t"] >= 1.5 and e2["liq"] > 0 and e2["acerto"] >= 0.55 and e2["n"] >= 20 and e2["t"] >= 2.0)
        out["regras"].append({"chave": best, "familia": f, "nome": NOMES[f], "horario": T, "limiar": float(best.split("|")[2]),
                              "teste1": best_e, "teste2": e2, "aprovada": ok})
    aprov = [r for r in out["regras"] if r["aprovada"]]
    # muitas variações testadas: exige que a aprovada seja a melhor da 2ª metade por t, e marca o risco de sorte
    if aprov:
        out["escolhida"] = max(aprov, key=lambda r: r["teste2"]["t"])
    out["testadas"] = len(out["regras"])
    if gaps:
        out["gap"] = _gap_flow(days, gaps)
    out["veredito"] = ("✅ uma regra passou na 2ª metade — confira ao vivo antes de usar (foram testadas muitas variações)"
                       if out["escolhida"] else "❌ nenhuma regra de fluxo passou na 2ª metade: o fluxo fica como contexto, sem sinal")
    return out


def _gap_flow(days: list[dict], gaps: dict[str, dict]) -> dict:
    """Gap forte com e sem o fluxo das primeiras barras confirmando a devolução (alvo no gap fechado, senão o fechamento)."""
    res: dict[str, list[tuple[str, int, float]]] = {"todos": [], "fluxo a favor da devolução": [], "fluxo contra a devolução": []}
    for d in days:
        t = gaps.get(d["data"])
        if not t:
            continue
        g = SIM.gap_result(t, target_fill=1.0)
        dl, vol, _b, _l, _p = _cum(d["buckets"], 9 * 60 + 30)
        x = dl / vol if vol else 0.0
        res["todos"].append((d["data"], 1, g))
        if x * t["side"] > 0.03:
            res["fluxo a favor da devolução"].append((d["data"], 1, g))
        elif x * t["side"] < -0.03:
            res["fluxo contra a devolução"].append((d["data"], 1, g))
    return {k: _eval(v) for k, v in res.items()}


def report(S: dict, coleta: Optional[dict] = None) -> str:
    r = lambda v: "—" if v is None else f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")  # noqa: E731
    pc = lambda v: "—" if v is None else f"{v * 100:.0f}%"  # noqa: E731
    L = ["# Fluxo de agressão do mini índice — estudo", ""]
    if coleta:
        L += [f"Coleta: {coleta['baixados']} pregões baixados agora, {coleta['ja_tinha']} já guardados, {coleta['sem_dados']} sem dados no "
              f"MetaTrader. Lado agressor: {', '.join(coleta.get('lado') or ['—'])}.", ""]
    if S.get("periodo"):
        L += [f"Período: {S['periodo'][0]} a {S['periodo'][1]} ({S['dias']} pregões). Regra escolhida até {S.get('corte', '—')} e "
              "conferida depois. Custo de R$ 2,60 por contrato (ida e volta) já descontado.", ""]
    if "regra de tick" in (S.get("lado") or []):
        L += ["⚠ O MetaTrader não informou o lado agressor em parte dos negócios: nesses dias o lado foi estimado pela regra de tick "
              "(alta de preço = compra), que é menos precisa.", ""]
    L += [f"**{S.get('veredito', '')}**", ""]
    if S.get("regras"):
        L += ["| Variação | Horário | Limiar | 1ª metade | 2ª metade (não vista) | Passou? |", "| --- | --- | ---: | --- | --- | --- |"]
        for x in S["regras"]:
            a, b = x["teste1"], x["teste2"]
            L.append(f"| {x['nome']} | {hm(x['horario'])} | {x['limiar']:.2f} | {a['n']} ops, {pc(a['acerto'])}, {r(a['liq'])} | "
                     f"{b['n']} ops, {pc(b['acerto'])}, **{r(b['liq'])}** | {'✅' if x['aprovada'] else '❌'} |")
        L.append("")
    if S.get("gap"):
        L += ["## Gap forte com o fluxo até 9h30", "", "| Caso | Operações | Acerto | Ganho médio líquido |", "| --- | ---: | ---: | ---: |"]
        for k, e in S["gap"].items():
            L.append(f"| {k} | {e.get('n', 0)} | {pc(e.get('acerto'))} | {r(e.get('liq'))} |")
        L.append("")
    L += ["## Como ler", "",
          "- Limiar = saldo (compras − vendas agressoras) dividido pelo volume. 0,05 = 5% mais agressão de um lado.",
          "- Foram testadas dezenas de variações: alguma passa por sorte. Por isso uma regra aprovada aqui ainda é conferida ao vivo "
          "pelo painel antes de virar sinal forte.",
          "- Rode de novo a cada mês: o MetaTrader guarda só alguns meses de negócios, e os dias baixados ficam em dados/fluxo/, "
          "então o histórico cresce a cada rodada.", ""]
    return "\n".join(L)


def save(data_dir: str, S: dict) -> None:
    S = {**S, "gerado": datetime.now().isoformat(timespec="minutes")}
    with open(os.path.join(data_dir, "fluxo_estudo.json"), "w", encoding="utf-8") as f:
        json.dump(S, f, ensure_ascii=False, indent=1)


def load_study(data_dir: str) -> Optional[dict]:
    try:
        with open(os.path.join(data_dir, "fluxo_estudo.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ============================================================================= ao vivo
def save_live(data_dir: str, day: str, sym: str, lado: Optional[str], buckets: list[dict]) -> None:
    """O painel guarda o fluxo do dia enquanto roda: o histórico cresce mesmo que o MetaTrader não entregue os dias antigos."""
    if not buckets:
        return
    path = os.path.join(_dir(data_dir), f"WIN_{day}.json")
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                old = json.load(fh)
            if old.get("buckets") and old["buckets"][0]["m"] <= buckets[0]["m"] and len(old["buckets"]) >= len(buckets):
                return                                   # o que já está guardado é mais completo
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"data": day, "simbolo": sym, "lado": lado, "buckets": buckets, "fonte": "painel ao vivo"}, fh)
    except (OSError, ValueError):
        pass


class LiveFlow:
    """Saldo de agressão do pregão de hoje, lido do MetaTrader aos poucos (só os negócios novos a cada ciclo)."""

    def __init__(self) -> None:
        self.day = ""
        self.sym = ""
        self.last_msc = 0
        self.first_msc = 0
        self.backfill_ts = 0.0
        self.agg = Agg()

    def update(self, mt5: Any, sym: str, now_utc: float, offset_h: float = -3.0) -> Optional[dict]:
        srv = (offset_h + 3) * 3600
        brt_now = now_utc - 3 * 3600
        day = datetime.fromtimestamp(brt_now, tz=timezone.utc).strftime("%Y-%m-%d")
        if day != self.day or sym != self.sym:
            self.day, self.sym, self.last_msc, self.first_msc, self.backfill_ts, self.agg = day, sym, 0, 0, 0.0, Agg(int(-srv))
        if self.last_msc:
            start = datetime.fromtimestamp(self.last_msc / 1000, tz=timezone.utc)
        else:
            start = datetime.fromisoformat(day).replace(tzinfo=timezone.utc) + timedelta(hours=8, minutes=50, seconds=srv)
        new = mt5.copy_ticks_range(sym, start, datetime.fromtimestamp(brt_now + srv + 120, tz=timezone.utc), mt5.COPY_TICKS_TRADE)
        c = _columns(new)
        if c:
            keep = [i for i, ms in enumerate(c[6]) if ms >= self.last_msc]
            if keep:
                sub = [[col[i] for i in keep] if col is not None else None for col in c[:6]]
                self.agg.add(*sub)
                self.last_msc = max(c[6]) + 1
                self.first_msc = min(self.first_msc or c[6][keep[0]], min(c[6][i] for i in keep))
        self._backfill(mt5, sym, day, srv, brt_now)
        return self.summary(brt_now)

    def _backfill(self, mt5: Any, sym: str, day: str, srv: float, brt_now: float) -> None:
        """Se o terminal ainda não tinha baixado o começo do pregão na 1ª leitura, pede de novo o trecho que falta (a cada 2 min)."""
        if not self.first_msc:
            return
        first_m = int(((self.first_msc // 1000 - srv) % 86400) // 60)
        now_m = int((brt_now % 86400) // 60)
        if first_m <= ABRE + 3 or now_m < ABRE + 5 or brt_now - self.backfill_ts < 120:
            return
        self.backfill_ts = brt_now
        start = datetime.fromisoformat(day).replace(tzinfo=timezone.utc) + timedelta(hours=8, minutes=50, seconds=srv)
        old = mt5.copy_ticks_range(sym, start, datetime.fromtimestamp(self.first_msc / 1000, tz=timezone.utc), mt5.COPY_TICKS_TRADE)
        c = _columns(old)
        if not c:
            return
        keep = [i for i, ms in enumerate(c[6]) if ms < self.first_msc]
        if keep:
            self.agg.add(*[[col[i] for i in keep] if col is not None else None for col in c[:6]])
            self.first_msc = min(c[6][i] for i in keep)

    def summary(self, brt_now: float) -> Optional[dict]:
        ag = self.agg.result()
        bk = ag["buckets"]
        if not bk:
            return None
        now_m = int((brt_now % 86400) // 60)
        dl, vol, big, l15, _p = _cum(bk, now_m + 1)
        v15 = sum(b["vb"] + b["vs"] for b in bk if b["m"] >= now_m + 1 - 15) or 0.0
        half: dict[int, float] = {}
        for b in bk:
            half[b["m"] - b["m"] % 30] = half.get(b["m"] - b["m"] % 30, 0.0) + b["vb"] - b["vs"]
        return {"simbolo": self.sym, "lado": ag["lado"], "compras": sum(b["vb"] for b in bk), "vendas": sum(b["vs"] for b in bk),
                "saldo": dl, "saldo_pct": dl / vol if vol else 0.0, "grandes": big, "grandes_pct": big / vol if vol else 0.0,
                "saldo_15": l15, "saldo_15_pct": l15 / v15 if v15 else 0.0, "negocios": sum(b["n"] for b in bk),
                "meia_hora": [[m, round(v)] for m, v in sorted(half.items())], "minuto": now_m, "buckets": bk,
                "preco_abertura": bk[0]["o"], "ultimo": bk[-1]["c"], "primeiro_minuto": bk[0]["m"]}
