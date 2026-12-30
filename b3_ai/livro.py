"""Livro de ofertas (profundidade) do mini índice e do mini dólar: gravação ao vivo e o teste "antecipa o movimento?".

GRAVAÇÃO: com o MetaTrader, o painel lê o livro do contrato em negociação a cada ~10 s e guarda, POR MINUTO, em
dados/livro/<ATIVO>_<AAAA-MM-DD>.jsonl:
  * desequilíbrio compra × venda nos 1, 5 e 10 primeiros níveis: (compra − venda) / (compra + venda), de −1 a +1;
  * a maior "parede" de cada lado nos 10 níveis (preço, quantidade, quantas vezes o nível típico, distância em pontos);
  * melhor compra, melhor venda e preço médio.
Nada é enviado: o painel só LÊ o livro.

TESTE (python -m b3_ai --fonte mt5 livro / estudo_livro.bat), com a régua de sempre:
  * a cada 5 min (no fechamento de cada candle de 5 min), os fatores do livro e do fluxo de agressão;
  * alvos: o PRÓXIMO candle de 5 min, a próxima hora e um ⚡ nos 15 min seguintes;
  * cada regra (fator acima/abaixo do limiar → seguir ou ir contra) é escolhida nos primeiros 60 % dos pregões e
    conferida nos 40 % finais; só passa com folga estatística corrigida para o número de regras testadas e com o
    custo descontado. Com menos de 30 pregões gravados, o relatório diz quantos faltam.
"""

from __future__ import annotations

import json
import math
import os
import statistics as st
from datetime import datetime, timedelta, timezone
from typing import Optional

BRT = timezone(timedelta(hours=-3))
DIAS_MIN = 30
POINT = {"WIN": 0.2, "WDO": 10.0}
COST = {"WIN": 2.6, "WDO": 12.6}
TICK = {"WIN": 5.0, "WDO": 0.5}


# ============================================================================ resumo de uma leitura do livro
def summarize(book: dict, key: str) -> Optional[dict]:
    """Uma leitura do livro → desequilíbrios e paredes."""
    c, v = book.get("compra") or [], book.get("venda") or []
    if not c or not v:
        return None

    def imb(n: int) -> float:
        b, a = sum(q for _, q in c[:n]), sum(q for _, q in v[:n])
        return (b - a) / (b + a) if b + a else 0.0
    lv = [q for _, q in c[:10]] + [q for _, q in v[:10]]
    med = st.median(lv) if lv else 0.0
    bid, ask = c[0][0], v[0][0]

    def wall(side: list, sgn: int) -> Optional[dict]:
        if not side or not med:
            return None
        p, q = max(side[:10], key=lambda x: x[1])
        return {"preco": p, "qtd": q, "vezes": q / med, "dist": round(abs(p - (bid if sgn > 0 else ask)) / TICK.get(key, 1.0))}
    return {"bid": bid, "ask": ask, "mid": (bid + ask) / 2, "imb1": imb(1), "imb5": imb(5), "imb10": imb(10),
            "compra10": sum(q for _, q in c[:10]), "venda10": sum(q for _, q in v[:10]),
            "parede_compra": wall(c, 1), "parede_venda": wall(v, -1), "simbolo": book.get("simbolo", "")}


class Recorder:
    """Junta as leituras de cada minuto (média dos desequilíbrios, maior parede) e grava o minuto quando ele fecha."""

    def __init__(self, data_dir: str) -> None:
        self.data_dir = data_dir
        self.cur: dict[str, dict] = {}
        self.last: dict[str, dict] = {}
        self.dias_cache: tuple[float, int] = (0.0, 0)
        self.hist: dict[str, list[dict]] = {}

    def history(self, key: str) -> list[dict]:
        """Os últimos minutos FECHADOS deste pregão (para o sinal ao vivo e o gráfico)."""
        return self.hist.get(key, [])

    def add(self, key: str, ts: float, s: dict) -> Optional[dict]:
        self.last[key] = dict(s, ts=ts)
        m = int(ts // 60) * 60
        cur = self.cur.get(key)
        done = None
        if cur and cur["m"] != m:
            done = self._close(key, cur)
            cur = None
        if not cur:
            cur = self.cur[key] = {"m": m, "n": 0, "imb1": 0.0, "imb5": 0.0, "imb10": 0.0, "pc": None, "pv": None}
        cur["n"] += 1
        for f in ("imb1", "imb5", "imb10"):
            cur[f] += s[f]
        cur["mid"], cur["sym"] = s["mid"], s.get("simbolo", "")
        for f, src in (("pc", "parede_compra"), ("pv", "parede_venda")):
            w = s.get(src)
            if w and (cur[f] is None or w["vezes"] > cur[f]["vezes"]):
                cur[f] = w
        return done

    def _close(self, key: str, cur: dict) -> dict:
        row = {"ts": cur["m"], "mid": cur["mid"], "n": cur["n"], "sym": cur.get("sym", ""),
               **{f: round(cur[f] / cur["n"], 4) for f in ("imb1", "imb5", "imb10")},
               "pc": cur["pc"], "pv": cur["pv"]}
        day = datetime.fromtimestamp(cur["m"], BRT).strftime("%Y-%m-%d")
        h = [x for x in self.hist.get(key, []) if datetime.fromtimestamp(x["ts"], BRT).strftime("%Y-%m-%d") == day]
        self.hist[key] = (h + [row])[-600:]
        path = os.path.join(self.data_dir, "livro")
        try:
            os.makedirs(path, exist_ok=True)
            with open(os.path.join(path, f"{key}_{day}.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row) + "\n")
        except OSError:
            pass
        return row

    def dias(self) -> int:
        """Pregões gravados (WIN), relido no máximo a cada 10 min."""
        t, n = self.dias_cache
        if __import__("time").time() - t > 600:
            n = len(days_available(self.data_dir, "WIN"))
            self.dias_cache = (__import__("time").time(), n)
        return n


def days_available(data_dir: str, key: str, min_rows: int = 120) -> list[str]:
    p = os.path.join(data_dir, "livro")
    if not os.path.isdir(p):
        return []
    out = []
    for f in sorted(os.listdir(p)):
        if f.startswith(key + "_") and f.endswith(".jsonl"):
            try:
                with open(os.path.join(p, f), encoding="utf-8") as fh:
                    if sum(1 for _ in fh) >= min_rows:       # ≥ 2 h de livro gravado no dia
                        out.append(f[len(key) + 1:-6])
            except OSError:
                pass
    return out


def load_day(data_dir: str, key: str, day: str) -> list[dict]:
    rows = []
    try:
        with open(os.path.join(data_dir, "livro", f"{key}_{day}.jsonl"), encoding="utf-8") as fh:
            for ln in fh:
                try:
                    rows.append(json.loads(ln))
                except ValueError:
                    pass
    except OSError:
        pass
    return sorted({r["ts"]: r for r in rows}.values(), key=lambda r: r["ts"])


# ============================================================================ o teste
FATORES = {
    "imb1": "desequilíbrio no 1º nível (média dos últimos 5 min)",
    "imb5": "desequilíbrio nos 5 primeiros níveis (média dos últimos 5 min)",
    "imb10": "desequilíbrio nos 10 primeiros níveis (média dos últimos 5 min)",
    "parede": "parede grande (5x o nível típico) mais perto de um lado que do outro",
    "fluxo5": "saldo do fluxo de agressão nos últimos 5 min",
    "fluxo15": "saldo do fluxo de agressão nos últimos 15 min",
    "livro_fluxo": "livro (5 níveis) e fluxo (15 min) apontando o mesmo lado",
}
ALVOS = {"c5": "próximo candle de 5 min", "h60": "próxima hora", "brusco": "⚡ nos 15 min seguintes, a favor"}
QUANT = (0.2, 0.1)                 # limiares testados: os 20 % e os 10 % mais extremos de cada fator


def _samples(key: str, days: list[str], data_dir: str, m1: dict, flow: dict, brusco_ts: dict) -> list[dict]:
    """Um ponto a cada 5 min de pregão: fatores (livro + fluxo) e o que veio depois (pelas barras de 1 min)."""
    out = []
    for day in days:
        rows = load_day(data_dir, key, day)
        bars = m1.get(day) or []
        if len(rows) < 60 or len(bars) < 120:
            continue
        close_at = {int(b[0] // 60) * 60: b[4] for b in bars}
        fb = flow.get(day) or {}
        for i in range(5, len(rows)):
            t = rows[i]["ts"] + 60                    # fim do minuto i
            if int(t // 60) % 5:
                continue                              # só no fechamento de cada candle de 5 min
            win = rows[i - 4:i + 1]
            p0 = close_at.get(t - 60)
            p5, p60 = close_at.get(t + 4 * 60), close_at.get(t + 59 * 60)
            if not p0:
                continue
            f = {k: st.mean(r[k] for r in win) for k in ("imb1", "imb5", "imb10")}
            r = rows[i]
            pc, pv = r.get("pc") or {}, r.get("pv") or {}
            big_c, big_v = (pc.get("vezes") or 0) >= 5, (pv.get("vezes") or 0) >= 5
            f["parede"] = (1.0 if big_c and (not big_v or pc["dist"] < pv["dist"]) else
                           -1.0 if big_v and (not big_c or pv["dist"] < pc["dist"]) else 0.0)
            mm = datetime.fromtimestamp(t, BRT)
            mins = mm.hour * 60 + mm.minute
            f["fluxo5"] = fb.get(mins - 5)
            f15 = [fb.get(mins - 5 * j) for j in (1, 2, 3)]
            f["fluxo15"] = st.mean(f15) if all(x is not None for x in f15) else None
            f["livro_fluxo"] = ((f["imb5"] + f["fluxo15"]) / 2 if f["fluxo15"] is not None and f["imb5"] * f["fluxo15"] > 0 else
                                0.0 if f["fluxo15"] is not None else None)
            ev = [s for s in brusco_ts.get(day, []) if t <= s[0] < t + 15 * 60]
            out.append({"dia": day, "ts": t, "p0": p0, "f": f,
                        "c5": (p5 - p0) if p5 else None, "h60": (p60 - p0) if p60 else None,
                        "brusco": ev[0][1] if ev else 0})
    return out


def _flow_by_day(data_dir: str) -> dict:
    """Saldo do fluxo de agressão por bloco de 5 min (início do bloco em minutos do dia), por pregão."""
    from . import fluxo
    out = {}
    for d in fluxo.load_days(data_dir):
        m = {}
        for b in d["buckets"]:
            tot = (b.get("vb") or 0) + (b.get("vs") or 0)
            if tot:
                m[int(b["m"])] = ((b.get("vb") or 0) - (b.get("vs") or 0)) / tot
        out[d["data"]] = m
    return out


def study(data_dir: str, key: str, m1_bars: list[tuple]) -> dict:
    from . import brusco
    days = days_available(data_dir, key)
    res: dict = {"ativo": key, "dias": len(days), "dias_min": DIAS_MIN, "gerado": datetime.now(BRT).strftime("%d/%m/%Y %H:%M"),
                 "periodo": f"{days[0]} a {days[-1]}" if days else "", "regras": [], "aprovadas": []}
    if len(days) < DIAS_MIN:
        res["veredito"] = f"gravando: {len(days)} de {DIAS_MIN} pregões — ainda não dá para testar"
        return res
    m1: dict = {}
    for b in m1_bars:
        m1.setdefault(datetime.fromtimestamp(b[0], BRT).strftime("%Y-%m-%d"), []).append(b)
    bts: dict = {}
    for e in brusco.events(m1_bars):
        bts.setdefault(datetime.fromtimestamp(e["ts"], BRT).strftime("%Y-%m-%d"), []).append((e["ts"], e["lado"]))
    S = _samples(key, days, data_dir, m1, _flow_by_day(data_dir) if key == "WIN" else {}, bts)
    cut_day = days[int(len(days) * 0.6)]
    A, B = [s for s in S if s["dia"] < cut_day], [s for s in S if s["dia"] >= cut_day]
    res["amostras"] = {"descoberta": len(A), "teste": len(B), "corte": cut_day}
    tested = []
    for fk in FATORES:
        vals = sorted(abs(s["f"][fk]) for s in A if s["f"].get(fk) is not None and s["f"][fk] != 0)
        if len(vals) < 50:
            continue
        for q in (QUANT[:1] if fk == "parede" else QUANT):
            thr = vals[int((1 - q) * (len(vals) - 1))] if fk != "parede" else 0.5
            for ak in ALVOS:
                pick = lambda P: [s for s in P if s["f"].get(fk) is not None and abs(s["f"][fk]) >= thr and s[ak] is not None]  # noqa: E731
                a = pick(A)
                if len(a) < 30:
                    continue
                if ak == "brusco":
                    hit_a = sum(1 for s in a if s["brusco"] and s["brusco"] * s["f"][fk] > 0) / len(a)
                    base_a = sum(1 for s in A if s["brusco"]) / max(1, len(A)) / 2
                    sentido = 1
                else:
                    fav = [math.copysign(1, s["f"][fk]) * s[ak] for s in a]
                    sentido = 1 if st.mean(fav) >= 0 else -1          # seguir o fator ou ir contra: decidido na descoberta
                    hit_a = sum(1 for x in fav if sentido * x > 0) / len(fav)
                tested.append((fk, q, thr, ak, sentido, hit_a, len(a)))
    m = max(1, len(tested))
    z = 1.645 + 0.0 if m == 1 else _z_bonf(0.05 / m)
    for fk, q, thr, ak, sentido, hit_a, na in tested:
        b = [s for s in B if s["f"].get(fk) is not None and abs(s["f"][fk]) >= thr and s[ak] is not None]
        row = {"fator": FATORES[fk], "fk": fk, "limiar": thr, "quantil": q, "alvo": ALVOS[ak], "ak": ak,
               "sentido": "seguir" if sentido > 0 else "contra", "descoberta": {"n": na, "acerto": hit_a}, "teste": {"n": len(b)}}
        if len(b) >= 30:
            if ak == "brusco":
                hit = sum(1 for s in b if s["brusco"] and s["brusco"] * s["f"][fk] > 0) / len(b)
                base = sum(1 for s in B if s["brusco"]) / max(1, len(B)) / 2
                ok = hit - z * math.sqrt(max(hit * (1 - hit), 1e-9) / len(b)) > base and hit >= 2 * base
                row["teste"].update(acerto=hit, base=base, aprovada=ok)
            else:
                fav = [sentido * math.copysign(1, s["f"][fk]) * s[ak] for s in b]
                hit = sum(1 for x in fav if x > 0) / len(fav)
                liq = st.mean(fav) * POINT[key] - COST[key]
                ok = hit - z * math.sqrt(max(hit * (1 - hit), 1e-9) / len(b)) > 0.5 and liq > 0
                row["teste"].update(acerto=hit, liq_medio=liq, aprovada=ok)
            if ok:
                res["aprovadas"].append(row)
        res["regras"].append(row)
    res["testadas"] = m
    res["veredito"] = (f"✅ {len(res['aprovadas'])} regra(s) aprovada(s) nos 40% finais dos pregões" if res["aprovadas"] else
                       f"⚪ nenhuma das {m} regras passou no teste — livro e fluxo não anteciparam o movimento nestes {len(days)} pregões")
    return res


def _z_bonf(alpha_one_sided: float) -> float:
    """z para um nível unilateral (inversa da normal por bisseção, sem depender de scipy)."""
    lo, hi = 0.0, 8.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if 0.5 * math.erfc(mid / math.sqrt(2)) > alpha_one_sided:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def save_study(data_dir: str, res: dict) -> None:
    try:
        with open(os.path.join(data_dir, f"livro_estudo_{res['ativo']}.json"), "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=1)
    except OSError:
        pass


def load_study(data_dir: str, key: str) -> Optional[dict]:
    try:
        with open(os.path.join(data_dir, f"livro_estudo_{key}.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def live_signal(res: Optional[dict], key: str, rec: "Recorder", fl15: Optional[float]) -> Optional[dict]:
    """Ao vivo: alguma regra APROVADA está ligada agora? (fatores dos últimos 5 min do livro + fluxo de 15 min)."""
    if not res or not res.get("aprovadas"):
        return None
    hist = rec.history(key)
    if len(hist) < 5:
        return None
    f = {k: st.mean(r[k] for r in hist[-5:]) for k in ("imb1", "imb5", "imb10")}
    f["fluxo15"] = fl15
    f["livro_fluxo"] = (f["imb5"] + fl15) / 2 if fl15 is not None and f["imb5"] * fl15 > 0 else 0.0
    for r in res["aprovadas"]:
        if r["ak"] == "brusco":
            continue
        v = f.get(r["fk"])
        if v is not None and abs(v) >= r["limiar"]:
            lado = int(math.copysign(1, v)) * (1 if r["sentido"] == "seguir" else -1)
            return {"lado": lado, "regra": r, "valor": v,
                    "texto": f"{r['fator']} = {v:+.2f} → {'COMPRA' if lado > 0 else 'VENDA'} para o {r['alvo']} "
                             f"(teste: {r['teste']['acerto'] * 100:.0f}% em {r['teste']['n']} casos, R$ {r['teste']['liq_medio']:+.2f} por contrato)"}
    return None


def report(res_all: list[dict]) -> str:
    L = ["# Livro de ofertas + fluxo de agressão — antecipa o movimento?", ""]
    for r in res_all:
        L += [f"## {r['ativo']} — {r['veredito']}", "", f"Pregões com livro gravado: {r['dias']} ({r.get('periodo') or '—'}). Gerado em {r['gerado']}.", ""]
        if r.get("regras"):
            L += [f"Regras testadas: {r['testadas']} (escolhidas nos 60% iniciais, conferidas nos 40% finais; folga corrigida para {r['testadas']} testes).", "",
                  "| Fator | Limiar | Alvo | Sentido | Descoberta | Teste | Resultado |", "| --- | ---: | --- | --- | --- | --- | --- |"]
            for x in r["regras"]:
                t = x["teste"]
                tt = (f"{t['acerto'] * 100:.0f}% em {t['n']}" + (f", R$ {t['liq_medio']:+.2f}" if "liq_medio" in t else f" (normal {t['base'] * 100:.0f}%)"))  if "acerto" in t else f"{t['n']} casos (poucos)"
                L.append(f"| {x['fator']} | {x['limiar']:.2f} | {x['alvo']} | {x['sentido']} | {x['descoberta']['acerto'] * 100:.0f}% em {x['descoberta']['n']} | {tt} | "
                         f"{'✅ aprovada' if t.get('aprovada') else '—'} |")
            L.append("")
    L += ["Uma regra aprovada vira sinal no painel e é conferida ao vivo como as outras. Sem regra aprovada, o livro aparece só como "
          "contexto. Rode de novo todo mês: com mais pregões gravados o teste fica mais confiável.", ""]
    return "\n".join(L)
