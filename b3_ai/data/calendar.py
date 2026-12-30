"""Agenda dos eventos que mexem com o mercado mundial e, por tabela, com o brasileiro.

Fontes reais: calendário oficial do Fed (reuniões do FOMC, com as datas passadas para medir o efeito histórico),
Banco Central (próxima decisão do Copom — a série da Selic meta é publicada até o dia da reunião) e o arquivo opcional
`dados/agenda.json` para o que você quiser acrescentar (CPI, PCE, balanços...). O payroll entra pela regra da
"primeira sexta-feira do mês" e vem marcado como data estimada.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta

from .http import DataError, fetch, get_json

FOMC_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
MONTHS = {m: i + 1 for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August", "September",
                                          "October", "November", "December"])}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})

WHY = {
    "fomc": "Decisão de juros dos EUA: define o custo do dinheiro no mundo. Juro mais alto ou discurso duro fortalece o dólar e tira "
            "fluxo de emergentes (pressão no mini índice, alta no mini dólar); corte ou tom brando faz o contrário. "
            "Sai por volta das 16h de Brasília, com a B3 aberta; a entrevista do presidente do Fed vem 30 min depois.",
    "copom": "Decisão da Selic: sai depois do fechamento (após 18h30), então o efeito aparece na abertura do pregão seguinte, "
             "principalmente nos juros futuros, bancos, varejo e construção.",
    "payroll": "Emprego dos EUA (payroll): dado forte adia cortes de juros do Fed (dólar e Treasuries sobem); fraco faz o oposto. "
               "Sai às 10h30 de Brasília e costuma dar o tom do dia.",
}


def _easter(y: int) -> date:
    """Domingo de Páscoa (algoritmo gregoriano anônimo)."""
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    return date(y, month, (h + l_ - 7 * m + 114) % 31 + 1)


def b3_holidays(y: int) -> set[str]:
    """Dias sem pregão na B3: feriados nacionais (inclui 20/11, Consciência Negra, desde 2024), Carnaval (segunda e terça),
    Sexta-feira Santa, Corpus Christi, 24/12 e 31/12. Datas extras (ex.: feriado novo) em B3AI_FERIADOS=AAAA-MM-DD,AAAA-MM-DD.
    Confira o calendário oficial da B3 para o ano: esta lista segue a regra geral."""
    e = _easter(y)
    days = {date(y, 1, 1), date(y, 4, 21), date(y, 5, 1), date(y, 9, 7), date(y, 10, 12), date(y, 11, 2), date(y, 11, 15),
            date(y, 12, 25), date(y, 12, 24), date(y, 12, 31), e - timedelta(days=48), e - timedelta(days=47), e - timedelta(days=2),
            e + timedelta(days=60)}
    if y >= 2024:
        days.add(date(y, 11, 20))
    out = {d.isoformat() for d in days}
    out |= {x.strip() for x in os.environ.get("B3AI_FERIADOS", "").split(",") if x.strip().startswith(str(y))}
    return out


def is_b3_day(d: date) -> bool:
    return d.weekday() < 5 and d.isoformat() not in b3_holidays(d.year)


def ash_wednesday(d: date) -> bool:
    """Quarta-feira de Cinzas: a B3 só abre às 13h (pregão encurtado depois do Carnaval)."""
    return d == _easter(d.year) - timedelta(days=46)


def session_start_min(d: date) -> int:
    """Minuto do dia (Brasília) em que o mini índice abre: 9h, ou 13h na Quarta-feira de Cinzas."""
    return 13 * 60 if ash_wednesday(d) else 9 * 60


def us_dst(d: "date | str") -> bool:
    """Horário de verão dos EUA: do 2º domingo de março ao 1º domingo de novembro (regra desde 2007).
    Feito à mão porque o Python no Windows não traz a base de fusos (zoneinfo precisa do pacote tzdata)."""
    d = date.fromisoformat(d) if isinstance(d, str) else d
    mar1, nov1 = date(d.year, 3, 1), date(d.year, 11, 1)
    start = mar1 + timedelta(days=(6 - mar1.weekday()) % 7 + 7)       # 2º domingo de março
    end = nov1 + timedelta(days=(6 - nov1.weekday()) % 7)             # 1º domingo de novembro
    return start <= d < end


def us_to_brt(d: "date | str", hour: int, minute: int = 0) -> str:
    """Hora de Nova York → hora de Brasília (sem horário de verão desde 2019): +1 h no verão americano, +2 h no inverno."""
    h = hour + (1 if us_dst(d) else 2)
    return f"{h:02d}:{minute:02d}"


def is_holiday_eve(d: date) -> bool:
    """Véspera de feriado: o próximo pregão depois de `d` não é o dia útil seguinte normal (pula um feriado, além do fim de semana)."""
    n = d + timedelta(days=1)
    while not is_b3_day(n):
        n += timedelta(days=1)
    return (n - d).days > (3 if d.weekday() == 4 else 1)


def parse_fomc(html_text: str) -> list[dict]:
    """Datas de decisão (último dia de cada reunião) de todos os anos listados na página."""
    out = []
    heads = [(m.start(), int(m.group(1))) for m in re.finditer(r"(\d{4}) FOMC Meetings", html_text)]
    for i, (pos, year) in enumerate(heads):
        nxt = min([p for p, _ in heads if p > pos] or [len(html_text)])
        seg = html_text[pos:nxt]
        months = re.findall(r"fomc-meeting__month[^>]*>\s*(?:<strong>)?\s*([A-Za-z/]+)", seg)
        days = re.findall(r"fomc-meeting__date[^>]*>\s*([^<]+)", seg)
        for mo, dy in zip(months, days):
            if "unscheduled" in dy.lower() or "notation" in dy.lower():
                continue
            nums = re.findall(r"\d+", dy)
            mname = mo.split("/")[-1].strip()
            if not nums or mname not in MONTHS:
                continue
            try:
                out.append({"data": date(year, MONTHS[mname], int(nums[-1])).isoformat(), "projecoes": "*" in dy})
            except ValueError:
                continue
    return sorted(out, key=lambda x: x["data"])


def fetch_fomc() -> list[dict]:
    return parse_fomc(fetch(FOMC_URL, timeout=25, retries=1))


COPOM_URLS = ("https://api.bcb.gov.br/dados/serie/bcdata.sgs.432/dados/ultimos/1?formato=json",
              "https://api.bcb.gov.br/dados/serie/bcdata.sgs.432/dados/ultimos/2?formato=json",
              "https://api.bcb.gov.br/dados/serie/bcdata.sgs.432/dados?formato=json&dataInicial={ini}&dataFinal={fim}")


def next_copom() -> str | None:
    """Próxima reunião do Copom: a série 432 (meta Selic) já traz os dias até a próxima decisão, então a última data dela
    é a data da reunião. O servidor do BC às vezes responde 304 sem motivo a um dos formatos de pedido: tenta os outros."""
    t = date.today()
    last: Exception = DataError("sem resposta")
    rows = None
    for u in COPOM_URLS:
        try:
            rows = get_json(u.format(ini=(t - timedelta(days=10)).strftime("%d/%m/%Y"), fim=(t + timedelta(days=150)).strftime("%d/%m/%Y")),
                            timeout=12, retries=0)
            break
        except DataError as e:
            last = e
    if rows is None:
        raise last
    try:
        d = datetime.strptime(rows[-1]["data"], "%d/%m/%Y").date()
    except (KeyError, IndexError, ValueError, TypeError):
        return None
    return d.isoformat() if d >= date.today() else None


def first_fridays(start: date, months: int = 3) -> list[str]:
    out = []
    y, m = start.year, start.month
    for _ in range(months):
        d = date(y, m, 1)
        d += timedelta(days=(4 - d.weekday()) % 7)
        if d.month == 1 and d.day == 1:
            d += timedelta(days=7)         # 1º de janeiro é feriado nos EUA: o payroll sai na sexta seguinte
        if d >= start:
            out.append(d.isoformat())
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def load_manual(data_dir: str) -> list[dict]:
    path = os.path.join(data_dir, "agenda.json")
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            rows = json.load(f)
    except (OSError, json.JSONDecodeError):
        return []
    out = []
    for r in rows if isinstance(rows, list) else rows.get("eventos", []):
        if isinstance(r, dict) and r.get("data") and r.get("evento"):
            out.append({"data": str(r["data"])[:10], "hora": r.get("hora", ""), "pais": r.get("pais", ""), "evento": r["evento"],
                        "impacto": r.get("impacto", "alto"), "porque": r.get("porque", ""), "fonte": "dados/agenda.json",
                        "estimada": False, "tipo": "manual"})
    return out


def build(data_dir: str, horizon_days: int = 60) -> dict:
    """{"eventos": próximos eventos ordenados, "fomc_passados": datas para o estudo histórico, "erros": [...]}"""
    today = date.today()
    limit = (today + timedelta(days=horizon_days)).isoformat()
    events, errors, past = [], [], []
    try:
        for f in fetch_fomc():
            if f["data"] < today.isoformat():
                past.append(f["data"])
            elif f["data"] <= limit:
                events.append({"data": f["data"], "hora": "≈" + us_to_brt(f["data"], 14, 0), "pais": "EUA", "tipo": "fomc", "impacto": "muito alto",
                               "evento": "Decisão de juros dos EUA (Fed/FOMC)" + (" + projeções econômicas" if f["projecoes"] else ""),
                               "porque": WHY["fomc"], "fonte": "Federal Reserve", "estimada": False})
    except DataError as e:
        errors.append(f"agenda do Fed: {e}")
    try:
        c = next_copom()
        if c and c <= limit:
            events.append({"data": c, "hora": "após 18:30", "pais": "Brasil", "tipo": "copom", "impacto": "muito alto",
                           "evento": "Decisão da Selic (Copom)", "porque": WHY["copom"], "fonte": "Banco Central", "estimada": False})
    except DataError as e:
        errors.append(f"agenda do Copom: {e}")
    for d in first_fridays(today):
        if d <= limit:
            events.append({"data": d, "hora": us_to_brt(d, 8, 30), "pais": "EUA", "tipo": "payroll", "impacto": "alto",
                           "evento": "Payroll — emprego dos EUA", "porque": WHY["payroll"],
                           "fonte": "regra da 1ª sexta-feira (confira a data oficial)", "estimada": True})
    events += [e for e in load_manual(data_dir) if today.isoformat() <= e["data"] <= limit]
    for e in events:
        e["dias"] = (date.fromisoformat(e["data"]) - today).days
    events.sort(key=lambda e: (e["data"], e.get("hora", "")))
    return {"eventos": events, "fomc_passados": past, "erros": errors}


def win_expiry(y: int, m: int) -> date:
    """Vencimento do mini índice (meses pares): quarta-feira mais próxima do dia 15; se não houver pregão, o seguinte."""
    c = date(y, m, 15)
    d = min((c + timedelta(days=k) for k in range(-3, 4) if (c + timedelta(days=k)).weekday() == 2), key=lambda x: abs((x - c).days))
    while not is_b3_day(d):
        d += timedelta(days=1)
    return d


def win_roll_days(years) -> set[str]:
    """Dia do vencimento do mini índice e o pregão seguinte: a série contínua troca de contrato num deles (no TradingView, no
    próprio vencimento) e a "abertura" sai com um gap artificial — a diferença de preço entre os contratos, +1,4 % em média
    no histórico de 2019 a 2026."""
    out = set()
    for y in years:
        for m in (2, 4, 6, 8, 10, 12):
            e = win_expiry(y, m)
            d = e + timedelta(days=1)
            while not is_b3_day(d):
                d += timedelta(days=1)
            out |= {e.isoformat(), d.isoformat()}
    return out
