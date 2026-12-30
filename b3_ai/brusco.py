"""Movimento brusco: o que o mini índice e o mini dólar fizeram DEPOIS de cada ⚡ no histórico de 1 minuto.

Refaz a mesma regra do aviso ao vivo (preço andou 4 desvios da volatilidade de 1 min em 1, 2 ou 3 minutos; um aviso por
ativo a cada 10 min) nas barras de 1 minuto do MetaTrader (~8 meses) e mede, a +5, +15, +30 e +60 min, se o movimento
CONTINUOU ou VOLTOU. Separa por tamanho do movimento, horário e se o preço já vinha andando para o mesmo lado.

Um padrão só é chamado de "costuma continuar" ou "costuma voltar" quando:
  * o grupo tem pelo menos 30 casos;
  * a proporção passa de 50 % com folga (z = 2,5 — são vários grupos testados juntos);
  * as DUAS metades do histórico apontam o mesmo lado.
Sem isso, o aviso diz "sem padrão confirmado". Ao vivo o aviso sai no meio do minuto (pelos negócios); aqui ele sai no
fechamento da barra de 1 min — a medida é uma aproximação, um pouco mais atrasada que o aviso real.
"""

from __future__ import annotations

import math
import statistics as st
from datetime import datetime, timedelta, timezone
from typing import Optional

BRT = timezone(timedelta(hours=-3))
Z_TRIGGER = 4.0
COOLDOWN_MIN = 10
HORIZ = (5, 15, 30, 60)
PRINCIPAL = 15                # horizonte que decide o rótulo
N_MIN = 30
Z_PADRAO = 2.5
SIG_WIN = 600                 # retornos de 1 min usados na volatilidade (≈ 1 pregão)
POINT = {"WIN": 0.2, "WDO": 10.0}
COST = {"WIN": 2.6, "WDO": 12.6}


def _sessions(bars: list[tuple]) -> list[list[tuple]]:
    out, cur, last = [], [], None
    for b in bars:
        d = datetime.fromtimestamp(b[0], BRT).date()
        if d != last:
            if cur:
                out.append(cur)
            cur, last = [], d
        cur.append(b)
    if cur:
        out.append(cur)
    return out


def hora_grupo(ts: float) -> str:
    t = datetime.fromtimestamp(ts, BRT)
    m = t.hour * 60 + t.minute
    return "abertura (até 10h30)" if m < 10 * 60 + 30 else "fim do dia (depois das 16h30)" if m >= 16 * 60 + 30 else "meio do dia"


def tamanho_grupo(z: float) -> str:
    return "6 desvios ou mais" if abs(z) >= 6 else "4 a 6 desvios"


def antes_grupo(side: int, antes5: Optional[float], sig: float) -> str:
    """O preço já vinha andando para o mesmo lado nos 5 min antes da arrancada (mais de 1,5 desvio de 5 min)?"""
    if antes5 is None or not sig:
        return "sem informação"
    return "já vinha andando para o mesmo lado" if side * antes5 >= 1.5 * sig * math.sqrt(5) else "veio do nada ou contra"


def events(bars: list[tuple], z_trig: float = Z_TRIGGER) -> list[dict]:
    """Os ⚡ que a regra do painel teria disparado nas barras de 1 min, com o que veio depois (em %, a favor do movimento)."""
    rets: list[float] = []
    out = []
    for s in _sessions(bars):
        c = [b[4] for b in s]
        sig = st.pstdev(rets[-SIG_WIN:]) if len(rets) >= 200 else None
        last = -10 ** 9
        if sig:
            for i in range(1, len(s)):
                if i - last < COOLDOWN_MIN:
                    continue
                for w in (1, 2, 3):
                    if i - w < 0 or not c[i - w]:
                        continue
                    ch = c[i] / c[i - w] - 1
                    z = ch / (sig * math.sqrt(w))
                    if abs(z) < z_trig:
                        continue
                    side = 1 if ch > 0 else -1
                    last = i
                    antes5 = (c[i - w] / c[i - w - 5] - 1) if i - w - 5 >= 0 else None
                    fut = {h: (side * (c[i + h] / c[i] - 1) if i + h < len(s) else None) for h in HORIZ}
                    out.append({"ts": s[i][0], "lado": side, "z": z, "preco": c[i], "sig": sig, "antes5": antes5,
                                "hora": hora_grupo(s[i][0]), "tamanho": tamanho_grupo(z), "antes": antes_grupo(side, antes5, sig),
                                "fut": fut})
                    break
        rets += [c[i] / c[i - 1] - 1 for i in range(1, len(c)) if c[i - 1]]
    return out


def _stats(evs: list[dict], asset: str) -> dict:
    r: dict = {"n": len(evs)}
    for h in HORIZ:
        v = [e["fut"][h] for e in evs if e["fut"][h] is not None]
        if not v:
            r[h] = {"n": 0}
            continue
        cont = sum(1 for x in v if x > 0) / len(v)
        pts = [x * e["preco"] for x, e in zip(v, [e for e in evs if e["fut"][h] is not None])]
        r[h] = {"n": len(v), "continuou": cont, "voltou": sum(1 for x in v if x < 0) / len(v),
                "media_pct": st.mean(v) * 100, "media_pts": st.mean(pts),
                "seguir_rs": st.mean(pts) * POINT[asset] - COST[asset]}
    return r


def _padrao(evs: list[dict], stats: dict) -> str:
    s = stats.get(PRINCIPAL) or {}
    n = s.get("n", 0)
    if n < N_MIN:
        return "poucos casos"
    p = s["continuou"]
    half = len(evs) // 2
    halves = []
    for part in (evs[:half], evs[half:]):
        v = [e["fut"][PRINCIPAL] for e in part if e["fut"][PRINCIPAL] is not None]
        halves.append(sum(1 for x in v if x > 0) / len(v) if v else 0.5)
    se = math.sqrt(max(p * (1 - p), 1e-9) / n)
    if p - Z_PADRAO * se > 0.5 and all(x > 0.5 for x in halves):
        return "costuma CONTINUAR"
    if p + Z_PADRAO * se < 0.5 and all(x < 0.5 for x in halves):
        return "costuma VOLTAR"
    return "sem padrão confirmado"


GRUPOS = (("tamanho", "Tamanho do movimento"), ("hora", "Horário"), ("antes", "Antes da arrancada"))


def study(bars: list[tuple], asset: str) -> Optional[dict]:
    """Tabela completa: todos os ⚡ e cada grupo, com o padrão (ou a falta dele)."""
    evs = events(bars)
    if not evs:
        return None
    first, last = datetime.fromtimestamp(bars[0][0], BRT), datetime.fromtimestamp(bars[-1][0], BRT)
    tot = _stats(evs, asset)
    out = {"ativo": asset, "n": len(evs), "desde": first.strftime("%d/%m/%Y"), "ate": last.strftime("%d/%m/%Y"),
           "dias": len({datetime.fromtimestamp(b[0], BRT).date() for b in bars}),
           "todos": dict(tot, padrao=_padrao(evs, tot), nome="todos os movimentos bruscos"), "grupos": [],
           "sig1m": st.pstdev([bars[i][4] / bars[i - 1][4] - 1 for i in range(max(1, len(bars) - SIG_WIN), len(bars)) if bars[i - 1][4]])}
    try:
        out["pre"] = precursor_study(bars)
    except Exception:  # noqa: BLE001
        out["pre"] = None
    for campo, titulo in GRUPOS:
        for val in sorted({e[campo] for e in evs}):
            sub = [e for e in evs if e[campo] == val]
            for lado, nome_lado in ((1, "de alta"), (-1, "de queda"), (0, "")):
                part = [e for e in sub if lado == 0 or e["lado"] == lado]
                if not part:
                    continue
                s = _stats(part, asset)
                out["grupos"].append(dict(s, campo=campo, valor=val, lado=lado, titulo=titulo,
                                          nome=f"{val}" + (f" · {nome_lado}" if nome_lado else ""), padrao=_padrao(part, s)))
    return out


def leitura(st_: Optional[dict], lado: int, z: float, ts: float, antes5: Optional[float], sig1m: Optional[float]) -> Optional[dict]:
    """Para um ⚡ novo: o grupo mais informativo dele no histórico. Prefere um grupo com padrão confirmado; senão, todos
    os movimentos do mesmo lado. Devolve o texto curto (para o título) e o completo."""
    if not st_:
        return None
    meu = {"tamanho": tamanho_grupo(z), "hora": hora_grupo(ts), "antes": antes_grupo(lado, antes5, sig1m or 0)}
    cands = [g for g in st_["grupos"] if g["valor"] == meu.get(g["campo"]) and g["lado"] in (lado, 0)]
    conf = [g for g in cands if g["padrao"] in ("costuma CONTINUAR", "costuma VOLTAR")]
    # com padrão: o de mais casos; sem padrão: todos os movimentos do mesmo lado
    g = max(conf, key=lambda x: x["n"]) if conf else next((x for x in st_["grupos"] if x["campo"] == "tamanho"
                                                            and x["valor"] == meu["tamanho"] and x["lado"] == lado), None) or st_["todos"]
    s = g.get(PRINCIPAL) or {}
    if not s.get("n"):
        return None
    lado_txt = "alta" if lado > 0 else "queda"
    desc = "" if g is st_["todos"] else f" ({g['valor']})"
    base = (f"No seu histórico ({st_['desde']} a {st_['ate']}), movimentos bruscos de {lado_txt}{desc} "
            f"continuaram em {s['continuou'] * 100:.0f}% e voltaram em {s['voltou'] * 100:.0f}% dos casos em {PRINCIPAL} min "
            f"({s['n']} casos; média {s['media_pts']:+.0f} pts a favor do movimento).")
    extra = []
    for h in (5, 60):
        x = g.get(h) or {}
        if x.get("n"):
            extra.append(f"{h} min: continuou {x['continuou'] * 100:.0f}%")
    curto = (f"{g['padrao']} ({(s['continuou'] if 'CONTINUAR' in g['padrao'] else s['voltou']) * 100:.0f}% em {PRINCIPAL} min, {s['n']} casos)"
             if g["padrao"] in ("costuma CONTINUAR", "costuma VOLTAR") else
             f"poucos casos no histórico ({s['n']})" if g["padrao"] == "poucos casos" else f"sem padrão confirmado ({s['n']} casos)")
    return {"padrao": g["padrao"], "curto": curto, "grupo": g["nome"], "n": s["n"],
            "texto": base + (" Outros prazos — " + "; ".join(extra) + "." if extra else "") +
            (" Padrão confirmado nas duas metades do histórico." if g["padrao"] in ("costuma CONTINUAR", "costuma VOLTAR")
             else " Poucos casos: ainda não dá para dizer para que lado costuma ir." if g["padrao"] == "poucos casos"
             else " Sem padrão confirmado: o histórico não diz para que lado vai.")}


# ======================================================================== pré-aviso: risco de ⚡ nos próximos 15 min
JANELA = 15                    # minutos olhados para trás (preço e volume) e para a frente (o ⚡ veio?)
PRE_SIGMA = 2.0                # preço já andou isso (em desvios de 15 min)
VOL_QUANT = 0.90               # volume dos últimos 15 min acima do 90º percentil do histórico
RAZAO_MIN = 2.0                # o pré-aviso só existe se a chance de ⚡ for pelo menos o dobro da normal


def _minute_rows(bars: list[tuple]) -> tuple[list[dict], list[float]]:
    """Para cada minuto do pregão: movimento e volume dos 15 min anteriores, e se veio ⚡ nos 15 seguintes (e de que lado)."""
    evs = events(bars)
    ev_at = {e["ts"]: e["lado"] for e in evs}
    rows, rets, vols_hist = [], [], []
    for s in _sessions(bars):
        c, v, ts = [b[4] for b in s], [b[5] for b in s], [b[0] for b in s]
        sig = st.pstdev(rets[-SIG_WIN:]) if len(rets) >= 200 else None
        if sig:
            for i in range(JANELA + 5, len(s) - 1):
                vol15 = sum(v[i - JANELA + 1:i + 1])
                pre = (c[i] / c[i - JANELA] - 1) / (sig * math.sqrt(JANELA))
                fut = [ev_at[t] for t in ts[i + 1:i + 1 + JANELA] if t in ev_at]
                rows.append({"ts": ts[i], "pre": pre, "vol15": vol15, "ev": fut[0] if fut else 0})
        vols_hist += [sum(v[j - JANELA + 1:j + 1]) for j in range(JANELA, len(v), JANELA)]
        rets += [c[i] / c[i - 1] - 1 for i in range(1, len(c)) if c[i - 1]]
    return rows, vols_hist


def _episodes(rows: list[dict], cond) -> list[dict]:
    """Conta EPISÓDIOS (o 1º minuto em que a condição liga depois de 15 min desligada), não minutos repetidos."""
    out, last = [], -10 ** 12
    for r in rows:
        if cond(r):
            if r["ts"] - last > JANELA * 60:
                out.append(r)
            last = r["ts"]
    return out


def precursor_study(bars: list[tuple]) -> Optional[dict]:
    rows, vols = _minute_rows(bars)
    if len(rows) < 2000 or not vols:
        return None
    vq = sorted(vols)[int(VOL_QUANT * (len(vols) - 1))]
    base_eps = rows[::JANELA]                                    # minutos "quaisquer", espaçados de 15 min
    base = sum(1 for r in base_eps if r["ev"]) / len(base_eps)
    conds = {"preco": ("preço já andou mais de 2 desvios nos últimos 15 min", lambda r: abs(r["pre"]) >= PRE_SIGMA),
             "volume": ("volume dos últimos 15 min muito acima do normal (10% maiores)", lambda r: r["vol15"] >= vq),
             "ambos": ("preço andando E volume muito acima do normal", lambda r: abs(r["pre"]) >= PRE_SIGMA and r["vol15"] >= vq)}
    out = {"base": base, "vol_limiar": vq, "grupos": {}}
    for key, (nome, f) in conds.items():
        eps = _episodes(rows, f)
        n = len(eps)
        hits = [e for e in eps if e["ev"]]
        p = len(hits) / n if n else 0.0
        same = sum(1 for e in hits if e["ev"] * e["pre"] > 0)
        half = n // 2
        ph = [sum(1 for e in part if e["ev"]) / len(part) if part else 0.0 for part in (eps[:half], eps[half:])]
        ok = bool(n >= N_MIN and base > 0 and p >= RAZAO_MIN * base and all(x >= 1.5 * base for x in ph)
                  and p - Z_PADRAO * math.sqrt(max(p * (1 - p), 1e-9) / n) > base)
        out["grupos"][key] = {"nome": nome, "n": n, "com_brusco": len(hits), "chance": p, "razao": p / base if base else None,
                              "mesmo_lado": same / len(hits) if hits else None, "metades": ph, "confirmado": ok}
    return out


def risco_agora(pst: Optional[dict], bars_recent: list[tuple], sig1m: Optional[float]) -> Optional[dict]:
    """Ao vivo pelas barras de 1 min: a situação dos últimos 15 min bate com um grupo CONFIRMADO do estudo?"""
    if not pst or not sig1m or len(bars_recent) < JANELA + 1:
        return None
    c = [b[4] for b in bars_recent]
    return risco(pst, (c[-1] / c[-1 - JANELA] - 1) / (sig1m * math.sqrt(JANELA)), sum(b[5] for b in bars_recent[-JANELA:]))


def risco(pst: Optional[dict], pre: float, vol15: Optional[float]) -> Optional[dict]:
    """`pre` = movimento dos últimos 15 min em desvios; `vol15` = volume dos últimos 15 min (None = desconhecido)."""
    if not pst:
        return None
    agora = {"preco": abs(pre) >= PRE_SIGMA, "volume": vol15 is not None and vol15 >= pst["vol_limiar"]}
    agora["ambos"] = agora["preco"] and agora["volume"]
    for key in ("ambos", "preco", "volume"):
        g = pst["grupos"].get(key) or {}
        if agora.get(key) and g.get("confirmado"):
            lado = (1 if pre > 0 else -1) if abs(pre) >= 0.5 else 0
            ml = g.get("mesmo_lado")
            return {"grupo": key, "nome": g["nome"], "lado": lado, "pre_sigma": pre, "chance": g["chance"], "base": pst["base"],
                    "razao": g["razao"], "n": g["n"], "mesmo_lado": ml,
                    "texto": f"⚡ RISCO ELEVADO de movimento brusco nos próximos 15 min: {g['nome']}. No seu histórico, em {g['n']} situações "
                             f"assim veio um ⚡ em {g['chance'] * 100:.0f}% das vezes ({g['razao']:.1f}x o normal de {pst['base'] * 100:.0f}%)"
                             + (f"; quando veio, foi para o mesmo lado do preço em {ml * 100:.0f}%" if ml is not None and lado else "")
                             + ". Não é ordem de entrada: é para ficar atento e proteger posições."}
    return None
