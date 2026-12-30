"""Motor do B3 AI: coleta dados reais, roda os modelos e monta o estado (JSON) do painel e do relatório."""

from __future__ import annotations

import math
import os
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Optional

from . import alerts, analogs, bc_watch, fluxo, market_b3, model as M, news_ai, opinion, patterns, simulate, stats as st, technical as T
from . import brusco, livro
from .data import bcb, calendar as cal, focus, mt5 as mt5feed, mt5_calendar as mcal, news, tradingview as tv, yahoo
from .data.http import DataError
from .memory import Memory
from .universe import ASSETS, BY_KEY, FACTORS, TARGETS

# abertura: líder do exterior durante a noite → direção do gap. (símbolo do líder, sinal, nome)
OPEN_LEADER = {"WIN": ("OANDA:SPX500USD", 1, "S&P 500"), "WDO": ("FX_IDC:USDMXN", 1, "dólar × peso mexicano")}
DAILY_BARS = 1800
INTRA_BARS = 5000
ES = BY_KEY["ES"].tv
SOM_NIVEIS = ("tudo", "importantes", "desligado")
FEED_IMPORTANTE = {"ESTRATÉGIA", "BANCO CENTRAL", "MOVIMENTO BRUSCO", "RISCO DE BRUSCO", "LIVRO + FLUXO", "DADO DIVULGADO", "ALERTA"}
FEED_ICONE = {"CONTEXTO": "🌐", "ALERTA": "🚨", "ATENÇÃO": "⚠️", "AGENDA": "📅", "REVERSÃO": "🔄", "ESTRATÉGIA": "🎯", "BANCO CENTRAL": "🏦",
              "MOVIMENTO BRUSCO": "⚡", "RISCO DE BRUSCO": "⚡", "LIVRO + FLUXO": "📖", "DADO DIVULGADO": "📊", "NOTÍCIA": "📰"}
WEEKDAYS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]


SHIFT_MIN, SHIFT_MAX = 0.30, 0.70


def open_hit(b: dict, est: dict, k: float = 20.0) -> float:
    """Acerto da direção da abertura para a faixa de movimento do exterior, sem otimismo de amostra:
    usa a 2ª metade (fora da amostra) quando ela tem casos, senão o histórico todo, e encolhe para 50 % como se
    houvesse `k` casos a mais de cara ou coroa (faixas com poucos casos ficam perto de 50 %)."""
    if (b.get("n2") or 0) >= 15 and b.get("acerto2") is not None:
        h, n = b["acerto2"], b["n2"]
    elif (b.get("n") or 0) >= 1 and b.get("acerto") is not None:
        h, n = b["acerto"], b["n"]
    else:
        h, n = est.get("acerto") or 0.5, est.get("n") or 0
    return (h * n + 0.5 * k) / (n + k)


def staleness(now: float, session_open: bool, mt5: bool, tick_ts: Optional[float], last5_ts: Optional[float],
              delay_s: float = 0.0) -> str:
    """Dado congelado com o pregão aberto pelo relógio: devolve o aviso (vazio = dado fresco ou pregão fechado).
    MetaTrader: último negócio com mais de 3 min. Fonte pública: barra de 5 min mais velha que o atraso normal + 20 min."""
    if not session_open:
        return ""
    if mt5:
        ref = tick_ts or ((last5_ts + 300) if last5_ts else None)
        age = now - ref if ref else None
        if age is None or age > 180:
            quando = f" chegou há {age / 60:.0f} min ({brt(ref).strftime('%H:%M')})" if age is not None else " não chegou"
            return (f"MetaTrader PARADO: o último negócio do mini índice{quando}, com o pregão aberto. Preço, gráfico e sinais "
                    "estão CONGELADOS — confira a conexão do terminal antes de operar.")
        return ""
    age = now - (last5_ts + 300) - delay_s if last5_ts else None
    if age is None or age > 20 * 60:
        return ("Fonte pública PARADA: o mini índice não atualiza há " + (f"{(age + delay_s) / 60:.0f} min" if age is not None else "muito tempo")
                + " com o pregão aberto. Os números do painel estão velhos.")
    return ""


def closed_bars(bars: list[tuple], tf_min: int, now: float, delay_s: float = 0.0) -> list[tuple]:
    """Só as barras já FECHADAS: os modelos foram validados com barras completas, então a barra em formação (ou a última
    barra de um feed atrasado, que ainda está se formando no atraso) não entra no sinal nem na previsão."""
    end = now - delay_s
    i = len(bars)
    while i and bars[i - 1][0] + tf_min * 60 > end:
        i -= 1
    return bars[:i] if i < len(bars) else bars


def bars5_ok(b: list[tuple]) -> bool:
    return len(b) > 10


def brt(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, tz=M.BRT)


def next_sessions(last_date: str, n: int) -> str:
    """Data do n-ésimo pregão depois de `last_date`, pulando fins de semana e feriados da B3."""
    d = datetime.strptime(last_date, "%Y-%m-%d")
    while n > 0:
        d += timedelta(days=1)
        if cal.is_b3_day(d.date()):
            n -= 1
    return d.strftime("%Y-%m-%d")


def fmt_date(iso: str) -> str:
    d = datetime.strptime(iso, "%Y-%m-%d")
    return f"{WEEKDAYS[d.weekday()]} {d.day:02d}/{d.month:02d}"


class Engine:
    def __init__(self, data_dir: str = "dados", with_news: bool = True, fonte: str = "") -> None:
        self.fonte = (fonte or os.environ.get("B3AI_FONTE") or "web").lower()
        self.mt5 = mt5feed.MT5Feed() if self.fonte == "mt5" else None
        self.delays: dict[str, int] = {}     # atraso (s) de cada série, informado pelo feed
        self.tv_every = max(30, int(os.environ.get("B3AI_TV_SEG", "60")))   # intervalo mínimo entre leituras da fonte pública
        self._tv_cache: tuple[float, dict, dict] = (0.0, {}, {})
        self._tv_try, self._tv_fails, self._mt5_ok = 0.0, 0, False
        self.rt: dict = {}            # dados em tempo real do MetaTrader no ciclo atual (vazio = feed público)
        self.parado = ""              # aviso de dado congelado com o pregão aberto (vazio = dado fresco)
        self._tv_seen: dict = {}      # (símbolo, tf) → hora da última leitura boa de cada série pública
        self.data_dir = data_dir
        self._agenda_cache: tuple[float, dict] = (0.0, {})
        self._open_cache: tuple[float, dict] = (0.0, {})
        self.mem = Memory(f"{data_dir}/b3_ai.db")
        self.bc = bc_watch.Watcher(self.mem)
        self.brusco: dict = {}          # estudo do ⚡ no histórico de 1 min do MetaTrader (refeito 1× por dia)
        self._brusco_dia = ""
        self.brusco_risco: dict = {}
        self.livro_rec = livro.Recorder(self.data_dir)
        self._fl15: Optional[float] = None
        self._vol15: dict = {}
        self._mt5_paths: Optional[dict] = None
        self.with_news = with_news
        self.lock = threading.Lock()
        self.state: dict = {"ok": False, "erro": "primeira leitura em andamento…"}
        self.b3: dict = {"resumo": None, "papeis": []}
        self._daily_cache: dict = {}
        self._intra_cache: dict = {}
        self._news_cache: tuple[float, Optional[dict], list[str]] = (0.0, None, [])
        self._news_items: list[dict] = []
        self._news_try, self._news_busy = 0.0, False
        self._news_thread: Optional[threading.Thread] = None
        self._news_first = True
        self._bcb_cache: tuple[float, dict] = (0.0, {})
        self.etapa, self.etapa_ts, self.ciclo_ts, self.ciclos = "iniciando", time.time(), time.time(), 0
        self._b3_ts = 0.0
        self.b3_rt = self.b3_rt_liq = self.b3_liq = 0     # papéis da tabela com preço do MetaTrader (total e entre os líquidos)
        self._b3_rows: list[dict] = []
        self._b3_scan_ts = 0.0
        self._focus_cache: tuple[float, dict] = (0.0, {})
        self._alerts_sent: set[str] = set()
        # novidades: tudo o que aparece de novo (notícia relevante ou aviso), com som no Windows
        self._feed: list[dict] = []
        self._feed_seen: set[str] = set()
        self._feed_primed = False
        self._quick_try = 0.0
        self._beep_ts = 0.0
        self.som = (os.environ.get("B3AI_SOM") or "tudo").strip().lower()
        if self.som not in SOM_NIVEIS:
            self.som = "tudo"
        self.ai: dict = {}           # última análise escrita pelo analista com IA (sob demanda)

    def _step(self, nome: str) -> None:
        """Marca a etapa do ciclo (aparece no painel e na janela preta): mostra se está carregando ou travado, e onde."""
        now = time.time()
        if self.ciclos == 0:
            print(f"[b3-ai] {self.etapa} ... {now - self.etapa_ts:.1f}s", flush=True)
        self.etapa, self.etapa_ts = nome, now

    # ------------------------------------------------------------------ coleta
    def _history(self) -> tuple[dict, list[str]]:
        """Histórico público (TradingView). Para não ser cortado por excesso de pedidos, é relido no máximo a cada
        `tv_every` segundos; entre uma leitura e outra — e quando a fonte falha — vale a última leitura boa. Com o
        MetaTrader ativo, WIN e WDO não são pedidos aqui (vêm do terminal a cada ciclo). Yahoo só entra sem nada em cache."""
        notes: list[str] = []
        now = time.time()
        ts, cached, delays = self._tv_cache
        wait = self.tv_every * (2 ** min(self._tv_fails, 4))            # falhou: espera 2×, 4×... até 16× antes de tentar de novo
        if cached and now - self._tv_try < wait:
            self.delays = dict(delays)
            if self._tv_fails:
                notes.append(f"fonte pública do exterior instável: usando a leitura de {max(1, round((now - ts) / 60))} min atrás "
                             "(mini índice, mini dólar e ações seguem pelo MetaTrader)" if self.mt5 is not None else
                             f"fonte pública instável: usando a leitura de {max(1, round((now - ts) / 60))} min atrás")
            return dict(cached), notes
        self._tv_try = now
        skip_targets = self.mt5 is not None and self._mt5_ok
        reqs = [(a.tv, "1D", DAILY_BARS) for a in ASSETS]
        reqs += [(ES, "5", INTRA_BARS), (ES, "15", INTRA_BARS)]
        if not skip_targets:
            reqs += [(a.tv, "1D", DAILY_BARS) for a in TARGETS.values()]
            reqs += [(TARGETS[k].tv, tf, INTRA_BARS) for k in TARGETS for tf in ("5", "15")]
        try:
            d: dict[str, int] = {}
            h = tv.fetch_history(reqs, delays=d)
            if not skip_targets and (TARGETS["WIN"].tv, "1D") not in h:
                raise DataError("histórico do WIN não veio")
            missing = sorted({s_ for s_, tf, _ in reqs if (s_, tf) not in h})
            fetched = set(h)
            if cached:                                   # série que faltou nesta leitura: mantém a anterior
                for key, bars in cached.items():
                    h.setdefault(key, bars)
            elif missing:
                notes.append("sem histórico: " + ", ".join(missing))
            self._age_series(h, fetched, d, now)
            self._tv_cache, self._tv_fails, self.delays = (now, h, d), 0, d
            return dict(h), notes
        except DataError as e:
            self._tv_fails += 1
            if cached and now - ts < 6 * 3600:
                self.delays = dict(delays)
                notes.append(f"fonte pública do exterior falhou ({e}); usando a leitura de {max(1, round((now - ts) / 60))} min atrás e "
                             "tentando de novo em seguida")
                return dict(cached), notes
            notes.append(f"TradingView (histórico) falhou: {e} — usando Yahoo (diário, sem intraday; WIN≈Ibovespa, WDO≈USD/BRL)")
        h = {}
        for a in list(TARGETS.values()) + ASSETS:
            if not a.yahoo:
                continue
            try:
                h[(a.tv, "1D")] = yahoo.fetch_daily(a.yahoo)
            except DataError as e:
                notes.append(f"Yahoo {a.yahoo}: {e}")
        if (TARGETS["WIN"].tv, "1D") not in h and not skip_targets:
            raise DataError("; ".join(notes[-3:]) or "sem dados de mercado")
        return h, notes

    def _age_series(self, h: dict, fetched: set, delays: dict, now: float) -> None:
        """Cada série guarda a hora da última leitura BOA. Uma série reaproveitada (não veio nesta leitura) não ganha o
        carimbo novo: com mais de 20 min, entra em `delays` com a idade real e o painel a mostra como atrasada."""
        for key in h:
            if key in fetched:
                self._tv_seen[key] = now
                continue
            age = now - self._tv_seen.get(key, now)
            if age > 20 * 60:
                delays[key[0]] = max(int(delays.get(key[0]) or 0), int(age))

    def _news(self) -> tuple[Optional[dict], list[str]]:
        """Notícias: devolve na hora a última leitura e, se ela tem mais de 30 min, dispara a busca em segundo plano (as
        buscas vão uma a uma, com pausa, para o Google Notícias não recusar). Falha de feed não vira aviso no topo enquanto
        houver notícias de menos de 3 horas."""
        if not self.with_news:
            return None, []
        self._news_kick()
        ts, cached, _errs = self._news_cache
        now = time.time()
        if cached is None and self._news_thread is not None and self._news_first:
            self._news_thread.join(max(0.0, self._news_try + 35 - now))   # 1ª leitura: espera até 35 s desde o início
            self._news_first = False
            ts, cached, _errs = self._news_cache
            now = time.time()
        every = 1800 if cached is not None else 300
        notes = []
        if cached is None and not self._news_busy:
            wait = max(1, round((self._news_try + every - now) / 60))
            notes.append(f"notícias indisponíveis no momento (as fontes não responderam); nova tentativa em {wait} min")
        elif cached is not None and now - ts > 3 * 3600:
            notes.append(f"notícias desatualizadas: última leitura há {(now - ts) / 3600:.0f} h (a fonte está recusando os pedidos)")
        return cached, notes

    def _news_kick(self) -> None:
        """Dispara a busca de notícias em segundo plano se já é hora (30 min; 5 min enquanto não houver nenhuma)."""
        if not self.with_news or self._news_busy:
            return
        every = 1800 if self._news_cache[1] is not None else 300
        if time.time() - self._news_try > every:
            self._news_busy, self._news_try = True, time.time()
            self._news_thread = threading.Thread(target=self._news_refresh, name="b3-ai-noticias", daemon=True)
            self._news_thread.start()
        elif self._news_cache[1] is not None and time.time() - self._quick_try > self.NEWS_QUICK:
            self._news_busy, self._quick_try = True, time.time()     # checagem rápida: só InfoMoney e G1
            self._news_thread = threading.Thread(target=self._news_quick, name="b3-ai-noticias-rapidas", daemon=True)
            self._news_thread.start()

    NEWS_QUICK = 120          # segundos entre as checagens rápidas de manchetes (feeds diretos, sem Google)

    def _news_quick(self) -> None:
        try:
            items, _errs = news.fetch_direct(previous=self._news_items)
            if items:
                self._news_items = items
                ts, _c, errs = self._news_cache
                self._news_cache = (ts, news_ai.analyze(items), errs)
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._news_busy = False

    def _news_refresh(self) -> None:
        try:
            items, errs = news.fetch_news(previous=self._news_items)
            if items and len(items) > 0 and (len(errs) < 12 or not self._news_items):
                self._news_items = items
                self._news_cache = (time.time(), news_ai.analyze(items), errs)
            elif items:                        # rodada quase toda recusada: mantém o que tinha, só acrescenta o novo
                self._news_items = items
                self._news_cache = (self._news_cache[0] or time.time(), news_ai.analyze(items), errs)
        except Exception:  # noqa: BLE001 — notícias nunca derrubam o painel
            pass
        finally:
            self._news_busy = False

    def _bcb(self) -> dict:
        ts, cached = self._bcb_cache
        if cached and time.time() - ts < 6 * 3600:
            return cached
        try:
            snap = bcb.snapshot()
            if snap:
                self._bcb_cache = (time.time(), snap)
                return snap
        except Exception:  # noqa: BLE001
            pass
        return cached

    def _opening(self) -> dict:
        """Estudo da abertura (refeito a cada 6 h) + barras recentes de 1 h dos líderes para a leitura ao vivo."""
        ts, cached = self._open_cache
        try:
            if not cached or time.time() - ts > 6 * 3600:
                reqs = [(TARGETS[k].tv, "60", 5000) for k in TARGETS] + [(v[0], "60", 5000) for v in OPEN_LEADER.values()]
                h = tv.fetch_history(reqs)
                cached = {"estudo": {k: M.opening_study(h.get((TARGETS[k].tv, "60"), []), h.get((OPEN_LEADER[k][0], "60"), []), OPEN_LEADER[k][1])
                                     for k in TARGETS}}
                self._open_cache = (time.time(), cached)
            if not cached.get("lider") or time.time() - cached.get("lider_ts", 0) > self.tv_every:
                live = tv.fetch_history([(v[0], "60", 120) for v in OPEN_LEADER.values()])
                cached["lider"] = {k: live.get((OPEN_LEADER[k][0], "60"), []) for k in TARGETS}
                cached["lider_ts"] = time.time()
        except Exception:  # noqa: BLE001 — sem o estudo, o quadro só fica sem a linha de abertura
            cached = cached or {"estudo": {}, "lider": {}}
        return cached

    def _open_row(self, k: str, op: dict, close_ts: float, close_px: float, alvo: str) -> Optional[dict]:
        est, lb = (op.get("estudo") or {}).get(k), (op.get("lider") or {}).get(k) or []
        if not est or len(lb) < 5:
            return None
        a = M._at(lb, close_ts, 3600)
        if not a:
            return None
        x = OPEN_LEADER[k][1] * (lb[-1][4] / a - 1)
        b = next((i for i in est["bins"] if abs(x) < i["ate"] * est["sd"]), est["bins"][-1])
        hit = open_hit(b, est)
        p = 0.5 if x == 0 else st.clamp(hit if x > 0 else 1 - hit, 0.05, 0.95)
        gap = est["beta"] * x
        dv = est.get("devolve")
        nota = f"{OPEN_LEADER[k][2]} {x * 100:+.2f}% desde o fechamento da B3 → gap esperado {gap * 100:+.2f}%. É a direção da ABERTURA, não do pregão"
        if dv:
            nota += f"; depois de gap grande, o pregão fechou CONTRA o gap em {dv['pct'] * 100:.0f}% de {dv['n']} casos"
        row = {"horizonte": "Abertura", "tipo": "abertura", "alvo": alvo, "p_alta": p, "p_queda": 1 - p, "base": 0.5, "k": None,
               "oos_n": b["n2"], "oos_acerto": b["acerto2"], "oos_acerto_conv": est["acerto2"], "oos_n_conv": est["n2"], "amostra": est["n"],
               "motivos": [], "faixas": M.bands(p, est["gap_sd"]), "sigma_pct": est["gap_sd"] * 100,
               "faixa_min": close_px * (1 + gap - est["gap_sd"]), "faixa_max": close_px * (1 + gap + est["gap_sd"]), "ref": close_px,
               "validado": bool(b["n"] >= 25 and (b["acerto2"] or 0) > 0.6), "nota": nota, "ajuste_exterior": gap * 100,
               "confianca": f"estimativa conservadora: ~{hit * 100:.0f}% (frequência fora da amostra em {b.get('n2') or b['n']} casos desse "
                            "tamanho, puxada para 50% enquanto há poucos casos)"}
        row["sinal"] = "ABERTURA EM ALTA" if p >= 0.55 else "ABERTURA EM QUEDA" if p <= 0.45 else "ABERTURA INDEFINIDA"
        return row

    def _calendar(self) -> dict:
        """Calendário econômico exportado pelo robô B3AI_Calendario no MetaTrader (lido a cada ciclo; é só um arquivo)."""
        if self.mt5 is not None and self._mt5_paths is None and self.rt:
            try:
                self._mt5_paths = self.mt5.paths()
            except Exception:  # noqa: BLE001
                self._mt5_paths = {}
        return mcal.read((self._mt5_paths or {}).get("comum"))

    def _merge_calendar(self, agenda: dict, calm: dict, now: float) -> None:
        """Acrescenta à agenda os eventos de importância ALTA do calendário do MetaTrader (14 dias), sem repetir Fed/Copom."""
        if not calm.get("ok"):
            return
        today = brt(now).date()
        oficiais = {(e["data"], e["tipo"]) for e in agenda["eventos"]}
        # com o calendário do MetaTrader cobrindo os EUA, ele é a fonte do payroll: a data estimada (1ª sexta) sai da agenda
        tem_payroll = any(e["pais"] == "US" for e in calm["eventos"])
        novos = []
        for e in calm["eventos"]:
            if e["importancia"] < 3 or e["ts"] < now - 60 or e["ts"] > now + 14 * 86400:
                continue
            dt = brt(e["ts"])
            data = dt.strftime("%Y-%m-%d")
            nome = re.sub(rf"^({re.escape(e['pais_nome'])}|{re.escape(e['pais'])})\s*[-–:]\s*", "", e["nome"])   # "EUA - Confiança..." → "Confiança..."
            low = nome.lower()
            if re.search(r"interest rate decision|fomc|fed funds|selic", low) and ((data, "fomc") in oficiais or (data, "copom") in oficiais):
                continue
            dias = (dt.date() - today).days
            novos.append({"data": data, "hora": dt.strftime("%H:%M"), "pais": e["pais_nome"], "tipo": "mt5", "impacto": "muito alto",
                          "evento": nome, "fonte": "MetaTrader (calendário)", "estimada": False, "ts": e["ts"], "dias": dias,
                          "quando": "HOJE" if dias == 0 else "amanhã" if dias == 1 else f"em {dias} dias", "dia_semana": fmt_date(data),
                          "porque": f"Esperado: {mcal.fmt(e['esperado'], e['unidade'])} · anterior: {mcal.fmt(e['anterior'], e['unidade'])}."})
        if tem_payroll:
            agenda["eventos"] = [x for x in agenda["eventos"] if not (x.get("tipo") == "payroll" and x.get("dias", 99) <= 21)]
        agenda["eventos"] = sorted(agenda["eventos"] + novos, key=lambda x: (x["data"], x.get("hora", "")))
        agenda["calendario_mt5"] = True

    def _calendar_alerts(self, calm: dict, now: float) -> list[dict]:
        """Aviso 30 min antes de cada evento de alta importância e, depois da divulgação, a surpresa (divulgado × esperado)."""
        out = []
        for e in calm.get("eventos", []):
            if e["importancia"] < 3:
                continue
            u = e["unidade"]
            base = f"{e['pais_nome']}: {e['nome']}"
            if 0 < e["ts"] - now <= 1800 and e["divulgado"] is None:
                out.append({"nivel": "AGENDA", "lado": 0, "ativo": "WDO", "prob": 0.0, "horizonte": "evento",
                            "titulo": f"EM {max(1, round((e['ts'] - now) / 60))} MIN ({brt(e['ts']).strftime('%H:%M')}): {base}",
                            "texto": f"Esperado {mcal.fmt(e['esperado'], u)}, anterior {mcal.fmt(e['anterior'], u)}. Evento de alto impacto: espere "
                                     "movimento brusco na divulgação; o painel mostra a surpresa assim que o valor sair.",
                            "chave": f"cal|antes|{e['valor_id']}"})
            elif e["divulgado"] is not None and 0 <= now - e["ts"] <= 1800:
                eff = mcal.effect_on(e)
                sur = ""
                if e["esperado"] is not None:
                    diff = e["divulgado"] - e["esperado"]
                    sur = "ACIMA do esperado" if diff > 0 else "ABAIXO do esperado" if diff < 0 else "IGUAL ao esperado"
                seta = lambda v: "▲" if v > 0 else "▼" if v < 0 else "■"  # noqa: E731
                efeito = (f" → mini dólar {seta(eff['WDO'])} · mini índice {seta(eff['WIN'])}" if eff["WDO"] else "")
                out.append({"nivel": "DADO DIVULGADO", "lado": eff["WDO"], "ativo": "WDO", "prob": 1.0, "horizonte": "dado",
                            "titulo": f"{base}: {mcal.fmt(e['divulgado'], u)} (esperado {mcal.fmt(e['esperado'], u)}){' — ' + sur if sur else ''}{efeito}",
                            "texto": f"Divulgado às {brt(e['ts']).strftime('%H:%M')}; anterior {mcal.fmt(e['anterior'], u)}. "
                                     + (f"Pelo calendário do MetaTrader, o resultado é {'positivo' if eff['WDO'] * (1 if e['moeda'] == 'USD' else -1) > 0 else 'negativo'} "
                                        f"para a moeda {e['moeda']}. " if eff["WDO"] else "")
                                     + "O mercado reage em segundos: a direção do aviso é a tendência típica, não uma garantia. Registrado para medir o que acontece depois.",
                            "chave": f"cal|depois|{e['valor_id']}"})
                if eff["WDO"] and now - e["ts"] <= 600:
                    self.bc.record(f"cal|{e['valor_id']}", f"dado econômico ({e['pais_nome']})", "WDO", e["nome"], eff["WDO"],
                                   f"{base}: {mcal.fmt(e['divulgado'], u)} vs {mcal.fmt(e['esperado'], u)} esperado", e["ts"], now)
        return out

    def _agenda(self, d: "M.DailyData") -> dict:
        """Próximos eventos de alto impacto + o que o mini índice fez nos dias de decisão do Fed (medido)."""
        ts, cached = self._agenda_cache
        if not cached or time.time() - ts > 6 * 3600:
            try:
                cached = cal.build(self.data_dir)
                self._agenda_cache = (time.time(), cached)
            except Exception as e:  # noqa: BLE001 — agenda nunca derruba o ciclo
                cached = cached or {"eventos": [], "fomc_passados": [], "erros": [f"agenda: {e}"]}
        idx = {dt: i for i, dt in enumerate(d.dates)}
        ev = [idx[x] for x in cached.get("fomc_passados", []) if x in idx and 60 < idx[x] < len(d.dates) - 1]
        estudo = None
        if len(ev) >= 12:
            evset = set(ev)
            normal = [abs(d.ret[i]) for i in range(min(ev), len(d.ret)) if i not in evset]
            dia, seg = [d.ret[i] for i in ev], [d.ret[i + 1] for i in ev]
            estudo = {"n": len(ev), "abs_dia": st.mean([abs(x) for x in dia]) * 100, "abs_seguinte": st.mean([abs(x) for x in seg]) * 100,
                      "abs_normal": st.mean(normal) * 100, "pct_alta_dia": sum(1 for x in dia if x > 0) / len(dia),
                      "pct_alta_seguinte": sum(1 for x in seg if x > 0) / len(seg),
                      "maior_queda": min(dia + seg) * 100, "maior_alta": max(dia + seg) * 100}
        today = brt(time.time()).date()
        eventos = []
        for e in cached.get("eventos", []):
            dias = (datetime.strptime(e["data"], "%Y-%m-%d").date() - today).days
            if dias >= 0:
                eventos.append({**e, "dias": dias, "quando": "HOJE" if dias == 0 else "amanhã" if dias == 1 else f"em {dias} dias",
                                "dia_semana": fmt_date(e["data"])})
        return {"eventos": eventos, "fomc_historico": estudo, "erros": cached.get("erros", [])}

    LONG_TV = {"WIN": "BMFBOVESPA:WIN1!"}

    def _long_daily(self, k: str, d: "M.DailyData", complete: bool) -> list[tuple]:
        """Diário mais longo do TradingView (desde 2005 no mini índice) para o histórico longo do gap; sem ele, o do ciclo."""
        done = d.bars if complete else d.bars[:-1]
        sym = self.LONG_TV.get(k)
        if not sym or not done:
            return done
        try:
            longb = tv.fetch_one(sym, "1D", 6000) or []
        except Exception:  # noqa: BLE001
            longb = []
        last = M.bar_date(done[-1][0])
        longb = [b for b in longb if M.bar_date(b[0]) <= last]
        return longb if len(longb) > len(done) else done

    def _gap(self, k: str, bars15: list[tuple], is_open: bool, d: "M.DailyData", complete: bool) -> Optional[dict]:
        """Estratégia de devolução de gap: resultado histórico com custos (refeito 1× por pregão), gap de hoje e registro de
        cada ocorrência na memória (operação de papel), conferida no fechamento."""
        cache = self._daily_cache.setdefault("gap", {})
        if k not in cache:
            # só pregões COMPLETOS: com o pregão aberto, a sessão de hoje (ainda pela metade) ficaria no resultado histórico
            hoje = brt(time.time()).strftime("%Y-%m-%d")
            done15 = [b for b in bars15 if brt(b[0]).strftime("%Y-%m-%d") < hoje] if is_open else bars15
            try:
                sk = simulate.skip_for(k, done15)
                cache[k] = {"todos": simulate.summarize("devolução de gap grande", k, simulate.gap_fade(done15, skip=sk)),
                            "tiers": simulate.gap_tiers(k, simulate.gap_trades(done15, skip=sk))}
            except Exception:  # noqa: BLE001
                cache[k] = {"todos": {"n": 0}, "tiers": {}}
            try:                        # histórico longo (diário, até ~21 anos): mostra se a vantagem é de sempre ou só recente
                cache[k]["longo"] = simulate.gap_long(k, self._long_daily(k, d, complete))
            except Exception:  # noqa: BLE001
                cache[k]["longo"] = None
        hist, tiers = cache[k]["todos"], cache[k]["tiers"]
        keys = ("n", "acerto_bruto", "liq_medio", "ic", "total", "pior_queda", "seq_perdas", "veredito")
        out: dict = {"historico": {x: hist.get(x) for x in keys},
                     "forte": {x: (tiers.get("dois") or {}).get(x) for x in keys},          # os dois contextos
                     "fraco": {x: (tiers.get("um") or {}).get(x) for x in keys},            # só um
                     "sem_contexto": {x: (tiers.get("nenhum") or {}).get(x) for x in keys},
                     "comprovado": bool(hist.get("n") and "lucro comprovado" in (hist.get("veredito") or "")), "hoje": None,
                     "longo": cache[k].get("longo")}
        lg = (out["longo"] or {}).get("forte") or {}
        # confiança do sinal forte: forte só se a vantagem também aparece no histórico longo; senão, moderada (vantagem recente)
        out["longo_comprovado"] = bool(lg.get("n") and "lucro comprovado" in (lg.get("veredito") or ""))
        roll = simulate.skip_for(k, [(time.time() - 400 * 86400,), (time.time() + 30 * 86400,)]) or set()
        kc = None
        if k == "WIN":                                  # só testado no mini índice
            today = brt(time.time()).strftime("%Y-%m-%d")
            try:
                kc = simulate.keltner_last([b for b in d.bars if M.bar_date(b[0]) < today])
            except Exception:  # noqa: BLE001
                kc = None
            out["keltner"] = dict(kc, teste=simulate.KELTNER_TESTE) if kc else None
        try:
            st_now = simulate.gap_state(bars15, is_open)
        except Exception:  # noqa: BLE001
            st_now = None
        if st_now:
            st_now["stop_rs"] = st_now["stop_pts"] * simulate.POINT[k]
            st_now["resultado_rs"] = st_now["resultado_pts"] * simulate.POINT[k] if st_now["resultado_pts"] is not None else None
            out["hoje"] = st_now
            st_now["contextos"] = int(st_now["fora_da_faixa"]) + int(st_now["vespera_na_direcao"])
            # regra do sinal: gap grande + os DOIS contextos (fora da faixa de ontem e ontem na mesma direção) = sinal forte;
            # com um só a vantagem medida é pequena (sinal fraco, sem alerta); com nenhum, praticamente zero
            st_now["troca"] = brt(time.time()).strftime("%Y-%m-%d") in roll
            # véspera de feriado: em 21 anos o sinal forte acertou só ~36 % nesses dias (28 casos, ruim nos dois períodos)
            st_now["vespera_feriado"] = cal.is_holiday_eve(brt(time.time()).date())
            # Quarta-feira de Cinzas: abre às 13h depois de 4 dias parado; em 18 anos os gaps grandes devolveram só 4 de 12 vezes
            st_now["cinzas"] = cal.ash_wednesday(brt(time.time()).date())
            st_now["alvo_rs"] = abs(st_now["abertura"] - st_now["alvo"]) * simulate.POINT[k]
            st_now["operar"] = bool(st_now["grande"] and st_now["contextos"] == 2 and not st_now["troca"] and not st_now["vespera_feriado"]
                                  and not st_now["cinzas"])
            st_now["fraco"] = bool(st_now["grande"] and st_now["contextos"] == 1)
            if kc and st_now["lado"]:                # candidata EM OBSERVAÇÃO: abriu fora da banda diária, do lado do gap
                op = st_now["abertura"]
                st_now["keltner"] = dict(kc, fora=bool((st_now["lado"] < 0 and op > kc["sup"]) or (st_now["lado"] > 0 and op < kc["inf"])))
            if st_now["grande"] and not st_now["troca"]:           # registra a operação de papel uma vez por pregão: entrada = abertura, lado = contra o gap
                p_side = 0.75 if st_now["lado"] > 0 else 0.25
                self.mem.record(k, "Devolução de gap", d.dates[-1], st_now["abertura"], p_side)
                if st_now["contextos"] >= 1:
                    self.mem.record(k, "Gap com contexto", d.dates[-1], st_now["abertura"], p_side)
                if st_now["operar"]:
                    self.mem.record(k, "Gap sinal forte", d.dates[-1], st_now["abertura"], p_side)
                    if (st_now.get("keltner") or {}).get("fora"):
                        self.mem.record(k, "Gap + Keltner", d.dates[-1], st_now["abertura"], p_side)
        if not is_open:
            try:
                out["pre"] = simulate.gap_preopen(bars15)
            except Exception:  # noqa: BLE001
                out["pre"] = None
            if out["pre"]:
                t = brt(time.time()).date()
                _n = brt(time.time())
                nxt = t if (cal.is_b3_day(t) and _n.hour * 60 + _n.minute < cal.session_start_min(t)) else t + timedelta(days=1)
                while not cal.is_b3_day(nxt):
                    nxt += timedelta(days=1)
                out["pre"]["troca"] = nxt.isoformat() in roll       # próxima abertura é troca de contrato: gap artificial
                out["pre"]["vespera_feriado"] = cal.is_holiday_eve(nxt)
                out["pre"]["cinzas"] = cal.ash_wednesday(nxt)
        closes = dict(zip(d.dates, d.close))
        last_done = d.dates[-1] if complete else d.dates[-2]
        sess = {brt(x[0][0]).strftime("%Y-%m-%d"): x for x in M.sessions_gap(bars15, 2 * 3600) if x}
        for hz in ("Devolução de gap", "Gap com contexto", "Gap sinal forte", "Gap + Keltner"):
            for due, ref, p in self.mem.pending(k, hz):
                if due in closes and due <= last_done:
                    final = closes[due]
                    i = d.dates.index(due)
                    if i > 0 and due in sess:              # alvo no gap fechado: se o preço tocou o fechamento anterior, a saída foi lá
                        prev, side = d.close[i - 1], (1 if p >= 0.5 else -1)
                        x = sess[due]
                        if (side < 0 and min(b[3] for b in x) <= prev) or (side > 0 and max(b[2] for b in x) >= prev):
                            final = prev
                    self.mem.resolve(k, hz, due, final, ref)
        return out

    def _gap_with_forecast(self, k: str, bars15: list[tuple], is_open: bool, d: "M.DailyData", complete: bool, rows: list[dict]) -> Optional[dict]:
        g = self._gap(k, bars15, is_open, d, complete)
        pre = (g or {}).get("pre")
        ab = next((r for r in rows if r["horizonte"] == "Abertura"), None)
        if pre and ab:                    # o exterior, pela previsão de abertura, aponta para um gap de quanto?
            pre["gap_esperado_pct"] = ab.get("ajuste_exterior")
            exp, need = ab.get("ajuste_exterior") or 0.0, pre["gap_necessario_pct"]
            pre["situacao"] = ("provável" if exp * need > 0 and abs(exp) >= abs(need) else
                               "possível" if exp * need > 0 and abs(exp) >= 0.5 * abs(need) else "improvável")
        return g

    def _patterns(self, k: str, bars15: list[tuple], is_open: bool) -> Optional[dict]:
        """Padrões confirmados: os diários (refeitos quando o pregão muda) + os de dentro do pregão (a cada 20 min)."""
        day = self._daily_cache.get("padroes", {}).get(k)
        if day is None:
            return None
        ck = (k, int(time.time() // 1200), is_open)
        cache = self._daily_cache.setdefault("padroes_sessao", {})
        if ck not in cache:
            try:
                cache[ck] = patterns.mine_session(bars15, is_open)
            except Exception:  # noqa: BLE001
                cache[ck] = {"padroes": [], "testados": 0, "confirmados": 0, "esperado_por_sorte": 0.0, "amostra": 0}
        ses = cache[ck]
        lista = sorted(day["padroes"] + ses["padroes"], key=lambda x: (-x["ativo"], -x["aguarda_abertura"], -x["z"]))
        return {"padroes": lista, "testados": day["testados"] + ses["testados"],
                "confirmados": day.get("confirmados", 0) + ses.get("confirmados", 0),
                "esperado_por_sorte": round(day["esperado_por_sorte"] + ses["esperado_por_sorte"], 1),
                "pregoes": day.get("amostra", 0), "pregoes_intraday": ses.get("amostra", 0)}

    def _delay_text(self) -> str:
        late = sorted({f"{a.name} ({round(self.delays[a.tv] / 60)} min)" for a in ASSETS if self.delays.get(a.tv)})
        intl = ("Mercados internacionais em tempo real" + (", exceto: " + ", ".join(late) if late else "") + ".") if self.delays \
            else "Histórico pelo Yahoo (diário)."
        if self.rt:
            if self.b3_rt:
                acoes = (f" Ações da B3 em tempo real pelo MetaTrader: {self.b3_rt_liq} das {self.b3_liq} ações mais negociadas e "
                         f"{self.b3_rt} papéis no total" + (" (a leitura dos demais continua nas próximas rodadas)."
                                                             if self.b3_rt_liq < self.b3_liq else
                                                             "; os que faltam são papéis sem negócio no último pregão, mostrados com o último dado público."))
            else:
                acoes = " Tabela de ações da B3 com ~15 min de atraso."
            if self.parado:
                return "WIN e WDO pelo MetaTrader 5, mas o terminal PAROU de mandar negócios: dados congelados. " + intl + acoes
            return "WIN e WDO em TEMPO REAL pelo MetaTrader 5 (" + ", ".join(self.rt["simbolos"].values()) + "). " + intl + acoes
        return "WIN, WDO e ações da B3 com ~15 min de atraso (use o MetaTrader 5 para tempo real). " + intl

    def _focus(self) -> dict:
        ts, cached = self._focus_cache
        if cached and time.time() - ts < 6 * 3600:
            return cached
        try:
            f = focus.fetch_focus()
            if f:
                self._focus_cache = (time.time(), f)
                return f
        except Exception:  # noqa: BLE001
            pass
        return cached

    def run_ai(self) -> dict:
        """Opinião do painel sobre os dados atuais (botão "Analisar agora"). Local e gratuita: não chama serviço externo."""
        with self.lock:
            st_now = self.state
        self.ai = {**opinion.build(st_now), "ts": time.time()}
        with self.lock:
            self.state["ia"] = self.ai
        return self.ai

    # ------------------------------------------------------------------ notícias × mercado
    def _enrich_news(self, n: Optional[dict], dd: dict, dres: dict) -> None:
        """Liga cada tema ao mercado: ações atingidas com a variação real do dia e o efeito histórico medido no mini índice."""
        if not n or "WIN" not in dd:
            return
        papeis = {p["t"]: p for p in self.b3.get("papeis", [])}
        d = dd["WIN"]
        cache = self._daily_cache.setdefault("events", {})
        cross = dict(zip(dd["WDO"].dates, dd["WDO"].ret)) if "WDO" in dd else {}
        for w in ("diario", "semanal"):
            for t in n[w]["temas"]:
                imp = news_ai.IMPACT.get(t.get("key", ""))
                if not imp:
                    continue
                ok = tot = 0
                grupos = []
                for lado, sinal in (("ganha", 1), ("perde", -1)):
                    for nome, tickers in imp.get(lado, []):
                        live = [{"t": tk, "c": papeis[tk]["c"]} for tk in tickers if tk in papeis and papeis[tk]["c"] is not None]
                        for x in live:
                            tot += 1
                            ok += 1 if x["c"] * sinal > 0 else 0
                        grupos.append({"lado": lado, "setor": nome, "papeis": live})
                t["impacto"] = {"grupos": grupos, "prazo": imp.get("prazo"), "confirmam": ok, "total": tot}
                px = imp.get("proxy")
                if px:
                    if px not in cache:
                        key, direction = px
                        series = d.ret if key == "SELF" else [cross.get(x, 0.0) for x in d.dates] if key == "CROSS" else d.x.get(key)
                        cache[px] = M.event_study(d, series, direction) if series else None
                    if cache[px]:
                        t["historico"] = {**cache[px], "evento": imp["proxy_nome"]}
        for v in (n.get("analistas") or {}).get("itens", []):
            v["var"] = (papeis.get(v["ticker"]) or {}).get("c") if v.get("ticker") else None
        for c in n.get("empresas", []):
            c["var"] = (papeis.get(c["ticker"]) or {}).get("c")

    @staticmethod
    def _synthesis(s: dict) -> Optional[dict]:
        """Quadro de convergência: quantas frentes independentes apontam para o mesmo lado no mini índice.
        Não é probabilidade — é a contagem do que concorda e do que diverge, para pesar junto com os números."""
        w = s["ativos"].get("WIN")
        if not w:
            return None
        prob = {r["horizonte"]: r for r in w["prob"]}
        P: list[dict] = []

        def add(nome: str, lado: int, detalhe: str) -> None:
            P.append({"pilar": nome, "lado": lado, "detalhe": detalhe})

        for hz in ("Diário", "Semanal"):
            r = prob.get(hz)
            if r:
                add(f"Estatística — {hz.lower()}", 1 if r["p_alta"] >= 0.55 else -1 if r["p_alta"] <= 0.45 else 0,
                    f"{r['p_alta'] * 100:.0f}% alta × {r['p_queda'] * 100:.0f}% queda" + ("" if r["validado"] else " (não validado)"))
        c = w["confronto"]
        novo = bool(c["pos_fechamento"]) and abs(c["pos_fechamento_total"]) >= 0.05
        ext = c["pos_fechamento_total"] if novo else c["implicito"]
        add("Exterior", 1 if ext > 0.15 else -1 if ext < -0.15 else 0,
            f"implica {ext:+.2f}% " + ("desde o fechamento da B3" if novo else "no último pregão"))
        n = s.get("noticias")
        if n:
            sc = n["diario"]["score_ibov"]
            add("Notícias (36 h)", 1 if sc >= 12 else -1 if sc <= -12 else 0, f"score {sc:+d} — {n['diario']['leitura_ibov']}")
            a = n.get("analistas") or {}
            if a.get("total"):
                diff = a["positivas"] - a["negativas"]
                add("Opinião de analistas (manchetes)", 1 if diff >= 3 else -1 if diff <= -3 else 0,
                    f"{a['positivas']} positivas × {a['negativas']} negativas na semana")
        f = s.get("focus") or {}
        rev = {k: (f[k]["itens"][-1].get("revisao") if k in f else None) for k in ("IPCA", "Selic")}
        if rev["IPCA"] is not None and rev["Selic"] is not None:
            lado = -1 if rev["IPCA"] > 0.03 or rev["Selic"] > 0.01 else 1 if rev["IPCA"] < -0.03 and rev["Selic"] <= 0 else 0
            add("Economistas (Focus)", lado, f"em 4 semanas: IPCA {rev['IPCA']:+.2f} p.p., Selic {rev['Selic']:+.2f} p.p. para {f['IPCA']['itens'][-1]['ano']}")
        b = s.get("b3")
        if b and b.get("pct_altas") is not None:
            add("Amplitude da B3", 1 if b["pct_altas"] >= 0.6 else -1 if b["pct_altas"] <= 0.4 else 0,
                f"{b['pct_altas'] * 100:.0f}% das ações em alta; {(b['acima_mm200'] or 0) * 100:.0f}% acima da média de 200")
        lv = w["niveis"]
        if lv["mm20"] and lv["mm200"]:
            up20, up200 = w["preco"] > lv["mm20"], w["preco"] > lv["mm200"]
            add("Tendência técnica", 1 if up20 and up200 else -1 if not up20 and not up200 else 0,
                f"preço {'acima' if up20 else 'abaixo'} da média de 20 e {'acima' if up200 else 'abaixo'} da de 200")
        up, down = sum(1 for x in P if x["lado"] > 0), sum(1 for x in P if x["lado"] < 0)
        if up >= down + 3:
            label, lado = "MAIORIA APONTA ALTA", 1
        elif down >= up + 3:
            label, lado = "MAIORIA APONTA QUEDA", -1
        elif up > down:
            label, lado = "LEVE INCLINAÇÃO DE ALTA", 0
        elif down > up:
            label, lado = "LEVE INCLINAÇÃO DE QUEDA", 0
        else:
            label, lado = "SINAIS DIVIDIDOS", 0
        return {"pilares": P, "alta": up, "queda": down, "neutro": len(P) - up - down, "rotulo": label, "lado": lado}

    def refresh_b3(self) -> list[str]:
        """Tabela da B3: cadastro público (setor, valor de mercado, indicadores; relido a cada ~55 s) com o preço em tempo
        real do MetaTrader por cima, relido a cada ciclo."""
        notes: list[str] = []
        if not self._b3_rows or time.time() - self._b3_scan_ts > 55:
            try:
                self._b3_rows = tv.scan_b3()
                self._b3_scan_ts = time.time()
            except DataError as e:
                if not self._b3_rows:
                    return [f"scanner B3: {e}"]
                notes.append(f"scanner B3: {e} — mantendo o cadastro anterior")
        rows = [dict(r) for r in self._b3_rows]
        self.b3_rt = self.b3_rt_liq = self.b3_liq = 0
        if self.mt5 is not None:
            try:
                liquid = sorted((r for r in rows if r.get("close") is not None and r.get("name")),
                                key=lambda r: -(r.get("Value.Traded") or 0))
                tickers = [r["name"] for r in liquid if r.get("type") == "stock"] + [r["name"] for r in liquid if r.get("type") != "stock"]
                tickers = tickers[:1500]
                seen = sum(1 for t in tickers if t in self.mt5._stocks)
                # enquanto falta ler boa parte da lista, dá mais tempo por rodada (a 1ª leitura de cada papel é a lenta)
                live = self.mt5.stocks(tickers, budget_s=15.0 if seen < 0.8 * len(tickers) else 5.0)
                newest = max((v["ts"] for v in live.values()), default=0)
                for r in rows:
                    is_liq = r.get("type") == "stock" and (r.get("Value.Traded") or 0) >= market_b3.MIN_LIQ
                    self.b3_liq += 1 if is_liq else 0
                    v = live.get(r.get("name"))
                    if not v or newest - v["ts"] > 20 * 3600:      # papel que não negociou no pregão mais recente: mantém o público
                        continue
                    r["close"], r["change"], r["open"], r["high"], r["low"] = v["p"], v["c"], v["o"], v["h"], v["l"]
                    if v["vol"] > 0:
                        r["volume"], r["Value.Traded"] = v["vol"], v["vol"] * v["p"]
                    self.b3_rt += 1
                    self.b3_rt_liq += 1 if is_liq else 0
            except Exception as e:  # noqa: BLE001 — sem MetaTrader a tabela segue com o dado público
                notes.append(f"ações pelo MetaTrader: {e}")
        self.b3 = market_b3.process(rows)
        self.b3["resumo"]["tempo_real"] = self.b3_rt
        self._b3_ts = time.time()
        return notes

    # ------------------------------------------------------------------ blocos do estado
    def _quote(self, a, bars: list[tuple]) -> Optional[dict]:
        if len(bars) < 30:
            return None
        c, pc = bars[-1][4], bars[-2][4]
        chg = (c - pc) * 100 if a.kind == "yield" else (c / pc - 1) * 100   # juros: variação em pontos-base

        def perf(n: int) -> Optional[float]:
            if len(bars) <= n:
                return None
            b = bars[-1 - n][4]
            return (c - b) * 100 if a.kind == "yield" else (c / b - 1) * 100

        return {"key": a.key, "nome": a.name, "grupo": a.group, "tipo": a.kind, "ultimo": c, "var": chg, "var5": perf(5),
                "var21": perf(21), "data": M.bar_date(bars[-1][0]), "fator": a.factor, "porque": a.why,
                "atraso_min": round(self.delays.get(a.tv, 0) / 60),
                "spark": [b[4] for b in bars[-30:]]}

    @staticmethod
    def _levels(bars: list[tuple], complete: bool) -> dict:
        ref = bars[-1] if complete else bars[-2]          # último pregão fechado → pivôs do próximo/atual
        h, l, c = ref[2], ref[3], ref[4]
        p = (h + l + c) / 3
        closes = [b[4] for b in bars]
        sma = lambda n: st.mean(closes[-n:]) if len(closes) >= n else None  # noqa: E731
        return {"pivot": p, "r1": 2 * p - l, "r2": p + (h - l), "s1": 2 * p - h, "s2": p - (h - l),
                "max_ant": h, "min_ant": l, "fech_ant": c, "atr14": st.atr(bars, 14), "rsi14": st.rsi(closes, 14)[-1],
                "mm20": sma(20), "mm50": sma(50), "mm200": sma(200),
                "max20": max(b[2] for b in bars[-20:]), "min20": min(b[3] for b in bars[-20:])}

    @staticmethod
    def _intraday_read(bars: list[tuple]) -> Optional[dict]:
        if len(bars) < 60:
            return None
        closes = [b[4] for b in bars]
        e9, e21 = st.ema(closes[-200:], 9)[-1], st.ema(closes[-200:], 21)[-1]
        i = len(bars) - 1
        while i > 0 and bars[i][0] - bars[i - 1][0] <= 3600:
            i -= 1
        sess = bars[i:]
        vv = sum(b[5] or 1 for b in sess)
        vwap = sum((b[2] + b[3] + b[4]) / 3 * (b[5] or 1) for b in sess) / vv
        c = closes[-1]
        pts = (1 if c > vwap else -1) + (1 if e9 > e21 else -1) + (1 if c > sess[0][1] else -1)
        return {"vwap": vwap, "ema9": e9, "ema21": e21, "rsi": st.rsi(closes[-200:], 14)[-1], "abertura": sess[0][1],
                "max": max(b[2] for b in sess), "min": min(b[3] for b in sess),
                "tendencia": "compradora" if pts >= 2 else "vendedora" if pts <= -2 else "indefinida",
                "acima_vwap": c > vwap, "ema_alta": e9 > e21}

    def _confronto(self, key: str, d: M.DailyData, res: dict) -> dict:
        rows = []
        tot = 0.0
        for a in FACTORS:
            if a.key not in d.x:
                continue
            x, beta = d.x[a.key][-1], res["betas"].get(a.key, 0.0)
            contrib = beta * x
            tot += contrib
            rows.append({"key": a.key, "nome": a.name, "grupo": a.group, "tipo": a.kind,
                         "atraso_min": round(self.delays.get(a.tv, 0) / 60), "var": x * 10000 if a.kind == "yield" else x * 100, "beta": beta, "contrib": contrib * 100,
                         "corr60": st.corr(d.x[a.key][-60:], d.ret[-60:]), "porque": a.why})
        rows.sort(key=lambda r: -abs(r["contrib"]))
        actual = d.ret[-1]
        gap = actual - tot
        z = gap / res["resid_sd"]
        fresh = [{"key": k, "nome": BY_KEY[k].name, "var": v * (10000 if BY_KEY[k].kind == "yield" else 100),
                  "contrib": res["betas"].get(k, 0.0) * v * 100} for k, v in d.fresh.items()]
        nome = "mini índice" if key == "WIN" else "mini dólar"
        if abs(z) < 0.5:
            leitura = f"O {nome} andou em linha com o que o exterior implicava."
        elif gap > 0:
            leitura = (f"O {nome} ficou {gap * 100:+.2f} p.p. ACIMA do que o exterior implicava ({z:+.1f}σ): "
                       "força doméstica (fluxo, notícia local) — ou prêmio que pode ser devolvido se o exterior não acompanhar.")
        else:
            leitura = (f"O {nome} ficou {gap * 100:+.2f} p.p. ABAIXO do que o exterior implicava ({z:+.1f}σ): "
                       "peso doméstico (fiscal, juros, notícia local) — ou atraso que pode ser recuperado.")
        return {"implicito": tot * 100, "realizado": actual * 100, "descolamento": gap * 100, "descolamento_sigma": z,
                "r2": res["r2"], "fatores": rows, "pos_fechamento": fresh,
                "pos_fechamento_total": sum(f["contrib"] for f in fresh), "leitura": leitura, "data": d.dates[-1]}

    def livro_poll(self, now: Optional[float] = None) -> None:
        """Chamado a cada ~10 s pelo laço de negócios: lê o livro de WIN e WDO (só leitura) e grava por minuto."""
        now = now or time.time()
        if self.mt5 is None or not mt5feed.MT5Feed.session_open(now):
            return
        for k in TARGETS:
            try:
                s = livro.summarize(self.mt5.book(k) or {}, k)
            except Exception:  # noqa: BLE001
                s = None
            if s:
                self.livro_rec.add(k, now, s)

    def _livro_state(self) -> dict:
        out = {}
        if self.mt5 is None:
            return out
        for k in TARGETS:
            est = livro.load_study(self.data_dir, k)
            h = self.livro_rec.history(k)
            sig = None
            try:
                sig = livro.live_signal(est, k, self.livro_rec, self._fl15 if k == "WIN" else None)
            except Exception:  # noqa: BLE001
                pass
            out[k] = {"agora": self.livro_rec.last.get(k), "dias": self.livro_rec.dias(), "dias_min": livro.DIAS_MIN,
                      "minutos": [{"ts": r["ts"], "imb5": r["imb5"], "imb10": r["imb10"], "mid": r["mid"]} for r in h[-120:]],
                      "estudo": {x: est.get(x) for x in ("veredito", "dias", "periodo", "gerado", "testadas")} if est else None,
                      "aprovadas": [{x: r[x] for x in ("fator", "alvo", "sentido", "teste")} for r in (est or {}).get("aprovadas", [])],
                      "sinal": sig}
        return out

    def brusco_tick(self, k: str, now: Optional[float] = None) -> bool:
        """A CADA SEGUNDO (chamado pelo laço de negócios do servidor): preço de agora × 15 min atrás, pelos negócios do
        MetaTrader, e o volume dos últimos 15 min da leitura mais recente. True quando um pré-aviso NOVO acabou de ligar."""
        now = now or time.time()
        stdy = self.brusco.get(k) or {}
        pst, sig = stdy.get("pre"), self.bc.sig1m.get(k) or stdy.get("sig1m")
        if not pst or not sig:
            return False
        p_now, p_15 = self.bc.price.get(k), self.bc._price_ago(k, brusco.JANELA * 60, now)
        if not p_now or not p_15:
            return False
        r = brusco.risco(pst, (p_now / p_15 - 1) / (sig * math.sqrt(brusco.JANELA)), self._vol15.get(k))
        cur = getattr(self, "brusco_risco", {}) or {}
        if not r:
            return False
        novo = k not in cur or now - cur[k].get("desde", 0) > brusco.JANELA * 60
        r["desde"] = cur[k]["desde"] if (k in cur and not novo) else now
        cur[k] = r
        self.brusco_risco = cur
        return novo

    def _brusco_risco(self, now: float) -> dict:
        """Pré-aviso: a situação dos últimos 15 min (preço e volume, barras de 1 min do MetaTrader) bate com um grupo que,
        no seu histórico, antecedeu movimentos bruscos bem mais que o normal? Só grupos CONFIRMADOS geram o aviso."""
        out = {}
        if not self.rt or self.mt5 is None:
            return out
        for k in TARGETS:
            stdy = self.brusco.get(k) or {}
            if not (stdy.get("pre") or {}).get("grupos"):
                continue
            try:
                rec = closed_bars(self.mt5.bars(k, "1", 40), 1, now, 0.0)
                self._vol15[k] = sum(b[5] for b in rec[-brusco.JANELA:]) if len(rec) >= brusco.JANELA else None
                r = brusco.risco_agora(stdy["pre"], rec, self.bc.sig1m.get(k) or stdy.get("sig1m"))
            except Exception:  # noqa: BLE001
                r = None
            old = (getattr(self, "brusco_risco", {}) or {}).get(k)
            if not r and old and now - old.get("desde", 0) < 120:
                r = old                    # ligado pelo laço de 1 s há menos de 2 min: mantém até a barra de 1 min confirmar
            if r:
                r.setdefault("desde", old["desde"] if old else now)
                out[k] = r
        return out

    def _brusco_estudo(self) -> None:
        """1× por dia, com o MetaTrader: refaz a regra do ⚡ nas barras de 1 min (~8 meses) e mede o que veio depois."""
        dia = brt(time.time()).strftime("%Y-%m-%d")
        if not self.rt or self.mt5 is None or self._brusco_dia == dia:
            return
        self._brusco_dia = dia
        for k in TARGETS:
            try:
                self.brusco[k] = brusco.study(self.mt5.bars(k, "1"), k)
            except Exception:  # noqa: BLE001 — o estudo é um extra; sem ele o aviso sai como antes
                self.brusco[k] = None

    def _prob_row(self, name: str, kind: str, model: Optional[dict], row: Optional[list[float]], sigma: float, price: float,
                  alvo: str, shift: float = 0.0, nota: str = "", b80: Optional[dict] = None) -> Optional[dict]:
        if model is None or row is None:
            return None
        ap = M.apply_model(model, row)
        p = ap["p_up"]
        if shift and sigma:
            # informação nova do exterior desloca a média — mas esse deslocamento NUNCA foi validado fora da amostra junto com
            # o modelo: fica limitado a 30–70 % (nunca vira ALERTA nem ATENÇÃO sozinho) e a linha deixa de contar como validada
            p = st.clamp(st.phi(st.phi_inv(p) + shift / sigma), min(p, SHIFT_MIN), max(p, SHIFT_MAX))
        ev = model["eval"]
        out = {"horizonte": name, "tipo": kind, "alvo": alvo, "p_alta": p, "p_queda": 1 - p, "base": ap["base"],
               "p_modelo": ap["p_raw"], "k": ev["k"], "oos_n": ev["n"], "oos_acerto": ev["hit"], "oos_skill": ev["skill"],
               "oos_acerto_conv": ev["hit_conv"], "oos_n_conv": ev["n_conv"], "amostra": model["n_train"],
               "motivos": ap["drivers"], "faixas": M.bands(p, sigma), "sigma_pct": sigma * 100,
               "faixa_min": price * (1 - sigma), "faixa_max": price * (1 + sigma), "ref": price, "nota": nota,
               "ajuste_exterior": shift * 100}
        out.update(M.classify(p, ev))
        if b80:
            w = b80["mult"] * sigma
            out.update({"f80_min": price * (1 - w), "f80_max": price * (1 + w), "f80_cobertura": b80["cobertura"], "f80_n": b80["n"]})
        if shift and abs(shift) > 0.25 * sigma:
            out["confianca"] += " · ajustada pelo exterior pós-fechamento (ajuste não validado, limitado a 30–70 %)"
            out["validado"] = False
        return out

    # ------------------------------------------------------------------ ciclo
    def cycle(self) -> dict:
        t0 = self.ciclo_ts = time.time()
        notes: list[str] = []
        self._news_kick()                      # notícias em paralelo com o download do histórico
        self._step("baixando histórico dos mercados internacionais")
        h, n1 = self._history()
        notes += n1
        if self.mt5 is not None or time.time() - self._b3_ts > 55:
            self._step("lendo as ações da B3" + (" no MetaTrader" if self.mt5 is not None else ""))
            notes += self.refresh_b3()
        self._step("lendo notícias")
        news_state, n2 = self._news()
        notes += n2[:1]

        # MetaTrader 5: WIN e WDO em tempo real substituem as séries públicas (que continuam valendo para o exterior)
        self.rt = {}
        if self.mt5 is not None:
            self._step("lendo mini índice e mini dólar no MetaTrader 5")
            try:
                self.rt = self.mt5.snapshot([a.key for a in ASSETS])
                self._mt5_ok = True
                for k, a in TARGETS.items():
                    for tf in ("1D", "5", "15"):
                        h[(a.tv, tf)] = self.rt[(k, tf)]
                for k, bars in self.rt["extras"].items():      # Ibovespa, DI e o que mais a corretora tiver (MT5_<ATIVO>)
                    h[(BY_KEY[k].tv, "1D")] = bars
                    self.delays[BY_KEY[k].tv] = 0
            except Exception as e:  # noqa: BLE001 — sem MetaTrader o painel segue com o dado público
                self.rt = {}
                if self._mt5_ok:                 # o próximo ciclo volta a pedir WIN e WDO à fonte pública
                    self._mt5_ok, self._tv_try = False, 0.0
                notes.append(f"MetaTrader 5 indisponível ({e}) — usando cotações públicas com ~15 min de atraso")
        bar_key = (lambda a: f"MT5:{a.key}") if self.rt else (lambda a: a.tv)   # históricos acumulados separados por fonte
        daily = {a.key: h.get((a.tv, "1D"), []) for a in list(TARGETS.values()) + ASSETS}
        intr = {}
        for k, a in TARGETS.items():
            for tf in ("5", "15"):
                bars = h.get((a.tv, tf), [])
                # MetaTrader já entrega 20 mil barras: não precisa acumular no banco local a cada ciclo
                intr[(k, tf)] = bars if self.rt else (self.mem.merge_bars(bar_key(a), tf, bars) if bars else [])
        for tf in ("5", "15"):
            bars = h.get((ES, tf), [])
            sp = (self.rt.get("sp") or {}).get(tf)       # micro S&P da B3 em tempo real, quando o MetaTrader tem
            intr[("ES", tf)] = sp if sp else (self.mem.merge_bars(ES, tf, bars) if bars else [])

        now = time.time()
        last5 = intr[("WIN", "5")][-1][0] if intr[("WIN", "5")] else 0
        # dado público tem ~15 min de atraso: barra de 5 min com menos de 30 min = pregão em andamento (MT5: 12 min)
        is_open = bool(last5 and now - last5 < (12 if self.rt else 30) * 60)
        # só barras FECHADAS entram em modelo, sinal e registro (o gráfico e o preço seguem com a barra em formação)
        dly = {k: (0.0 if self.rt else float(self.delays.get(TARGETS[k].tv) or 900)) for k in TARGETS}
        dly["ES"] = 0.0 if (self.rt.get("sp") or {}) else float(self.delays.get(ES) or 0)
        intr_c = {key: closed_bars(v, int(key[1]), now, dly.get(key[0], 0.0)) for key, v in intr.items()}
        self.parado = staleness(now, mt5feed.MT5Feed.session_open(now), bool(self.rt),
                                ((self.rt.get("ticks") or {}).get("WIN") or {}).get("ts"), last5 or None, dly["WIN"])
        if self.parado:
            notes.insert(0, self.parado)
        today = brt(now).strftime("%Y-%m-%d")
        win_last = M.bar_date(daily["WIN"][-1][0])
        complete = not (is_open and win_last == today)

        self._step("treinando os modelos diário e semanal")
        kinds = {a.key: a.kind for a in ASSETS}
        fb = {a.key: daily[a.key] for a in FACTORS}
        dd = {k: M.DailyData(daily[k], fb, kinds) for k in TARGETS if len(daily[k]) > 700}
        if "WIN" not in dd:
            raise DataError("histórico diário insuficiente para o WIN")
        # a chave inclui a última data e o nº de barras de CADA alvo: na abertura o WDO pode ganhar a barra do dia alguns
        # segundos depois do WIN, e reaproveitar modelos calculados com uma barra a menos estoura os índices
        dkey = (complete, tuple((k, d.dates[-1], len(d.dates)) for k, d in sorted(dd.items())))
        if self._daily_cache.get("key") != dkey:
            res = {}
            for k, d in dd.items():
                cross = dd.get("WDO" if k == "WIN" else "WIN", d)
                res[k] = M.build_daily(d, daily["VIX"], cross, complete)
            pads = {}
            for k, d in dd.items():
                try:
                    pads[k] = patterns.mine(d, res[k], [b[1] for b in daily[k]], "dólar" if k == "WIN" else "bolsa", complete)
                except Exception as e:  # noqa: BLE001 — a mineração é um extra: falha não derruba o ciclo
                    pads[k] = {"padroes": [], "testados": 0, "esperado_por_sorte": 0.0, "erro": str(e)}
            self._daily_cache = {"key": dkey, "res": res, "padroes": pads}
        elif not complete:   # pregão aberto: mesmos modelos, mas o confronto e os fatores do dia mudam a cada ciclo
            for k, d in dd.items():
                r = self._daily_cache["res"][k]
                cross = dd.get("WDO" if k == "WIN" else "WIN", d)
                r["implied"][-1] = sum(r["betas"][f] * d.x[f][-1] for f in d.factor_keys)
                cmap = dict(zip(cross.dates, cross.ret))
                feats, sig = M.daily_features(d, r["implied"], M.aligned_levels(d, daily["VIX"]), [cmap.get(x, 0.0) for x in d.dates])
                r["feats"][-1], r["sigma"][-1] = feats[-1], sig[-1]
        dres = self._daily_cache["res"]

        self._step("treinando os modelos de 5 min a 1 hora")
        ikey = int(now // 1200)
        if self._intra_cache.get("key") != ikey or not is_open and "res" not in self._intra_cache:
            ires = {}
            for k in TARGETS:
                o = "WDO" if k == "WIN" else "WIN"
                for tf, hz in (("5", {"5 min": 1, "10 min": 2}), ("15", {"30 min": 2, "1 hora": 4})):
                    if intr_c[(k, tf)]:
                        ires[(k, tf)] = M.build_intraday(intr_c[(k, tf)], intr_c[("ES", tf)], intr_c[(o, tf)], int(tf), hz)
            self._intra_cache = {"key": ikey, "res": ires}
        else:   # modelos em cache: só recalcula os fatores da barra atual
            for (k, tf), r in self._intra_cache["res"].items():
                if r:
                    o = "WDO" if k == "WIN" else "WIN"
                    r["f"] = M.intraday_features(intr_c[(k, tf)], intr_c[("ES", tf)], intr_c[(o, tf)])
        ires = self._intra_cache["res"]
        # Banco Central e movimentos bruscos: volatilidade de 1 min, preço atual, notícias e acompanhamento dos eventos
        for k in TARGETS:
            ir = ires.get((k, "5"))
            if ir:
                self.bc.set_sigma(k, ir["f"]["sigma"][-1])
            if intr[(k, "5")]:
                self.bc.set_price(k, ((self.rt.get("ticks") or {}).get(k) or {}).get("ultimo") or intr[(k, "5")][-1][4])
        self._brusco_estudo()
        self.brusco_risco = self._brusco_risco(now) if is_open else {}
        if self.with_news:
            self.bc.poll_news()
        try:
            self.bc.fill_from_bars({k: intr[(k, "5")] for k in TARGETS})
        except Exception:  # noqa: BLE001 — o registro é um extra
            pass

        self._step("montando o quadro de probabilidades")
        opening = self._opening() if not is_open else {}
        ativos = {}
        for k, a in TARGETS.items():
            if k not in dd:
                continue
            d, r = dd[k], dres[k]
            bars = daily[k]
            price = intr[(k, "5")][-1][4] if intr[(k, "5")] else bars[-1][4]
            tick = (self.rt.get("ticks") or {}).get(k)
            if tick and tick["ultimo"]:
                price = tick["ultimo"]
            prev = bars[-2][4]
            conf = self._confronto(k, d, r)
            sig_d = r["sigma"][-1] or st.std(d.ret[-60:])
            shift = conf["pos_fechamento_total"] / 100 if complete else 0.0
            nd, nw = next_sessions(d.dates[-1], 1), next_sessions(d.dates[-1], 5)
            rows = []
            base_ts = intr_c[(k, "5")][-1][0] if intr_c[(k, "5")] else now
            for tf in ("5", "15"):
                ir = ires.get((k, tf))
                if not ir:
                    continue
                f = ir["f"]
                for name, (tfm, hb) in M.HORIZONS_I.items():
                    if str(tfm) != tf or name not in ir["models"]:
                        continue
                    sg = (f["sigma"][-1] or 0.0005) * math.sqrt(hb)
                    alvo = brt(f["ts"][-1] + tfm * 60 * (hb + 1)).strftime("%H:%M") if is_open else "próxima sessão"
                    rows.append(self._prob_row(name, "intraday", ir["models"][name], f["feats"][-1], sg, price, alvo,
                                               nota="" if is_open else "mercado fechado: leitura da última barra negociada",
                                               b80=ir["band80"].get(name)))
            if not complete:
                # fecho de hoje × fechamento ANTERIOR: tabela empírica "o dia já andou z → fecha do mesmo lado em x %"
                t = brt(now)
                frac = st.clamp(1 - ((t.hour * 60 + t.minute) - 540) / 565.0, 0.03, 1.0)
                r_now = price / prev - 1
                per = M.close_persistence(intr[(k, "15")])
                z = r_now / ((per["sd"] if per else sig_d) * math.sqrt(frac))
                b = next((x for x in per["bins"] if abs(z) < x["ate"]), None) if per else None
                hit = b["acerto"] if b and b["n"] >= 30 and b["acerto"] is not None else st.phi(abs(z))
                p_close = st.clamp(hit if z >= 0 else 1 - hit, 0.02, 0.98)
                sg = sig_d * math.sqrt(frac)
                rows.append({"horizonte": "Fecho de hoje", "tipo": "sessao", "alvo": "fechar acima/abaixo do fechamento anterior",
                             "p_alta": p_close, "p_queda": 1 - p_close, "base": 0.5, "k": None, "oos_n": b["n"] if b else None,
                             "oos_acerto": b["acerto"] if b else None, "amostra": None, "motivos": [], "faixas": M.bands(p_close, sg),
                             "sigma_pct": sg * 100, "faixa_min": price * (1 - sg), "faixa_max": price * (1 + sg), "ref": prev,
                             "sinal": "FECHO ABAIXO DO ANTERIOR" if p_close <= 0.45 else "FECHO ACIMA DO ANTERIOR" if p_close >= 0.55 else "FECHO INDEFINIDO",
                             "validado": bool(b and b["n"] >= 30),
                             "confianca": "frequência histórica: quando o dia já andou isso, fechou do mesmo lado nessa proporção",
                             "nota": "referência é o fechamento ANTERIOR, não o preço atual — não indica para onde vai a partir de agora",
                             "ajuste_exterior": 0.0})
            rows.append(self._prob_row("Diário", "diario", r["models"][1], r["feats"][-1], sig_d, bars[-1][4],
                                       fmt_date(nd if complete else next_sessions(today, 1)), shift, b80=r["band80"].get(1)))
            rows.append(self._prob_row("Semanal", "semanal", r["models"][5], r["feats"][-1], sig_d * math.sqrt(5), bars[-1][4],
                                       "até " + fmt_date(nw), shift, b80=r["band80"].get(5)))
            if not is_open and bars5_ok(intr[(k, "5")]):
                orow = self._open_row(k, opening, intr[(k, "5")][-1][0] + 300, intr[(k, "5")][-1][4], "abertura de " + fmt_date(nd) + " × fechamento anterior")
                if orow:
                    gap_days = (datetime.strptime(nd, "%Y-%m-%d").date() - brt(now).date()).days
                    if gap_days > 1 or not cal.is_b3_day(brt(now).date()):
                        orow["nota"] += (f". ATENÇÃO: a próxima abertura é só em {fmt_date(nd)} (fim de semana ou feriado); o exterior ainda vai "
                                         "andar até lá e esta chance vai mudar — confira de novo antes da abertura")
                    rows.insert(0, orow)
            rows = [x for x in rows if x]
            # memória: grava previsões e resolve as vencidas
            self._remember(k, rows, d, intr_c[(k, "5")], base_ts, is_open, complete)
            if k == "WIN":
                self._win_closes = (dict(zip(d.dates, d.close)), d.dates[-1] if complete else d.dates[-2])
            lv = self._levels(bars, complete)
            par = self._parecidos(k, bars, complete, is_open, rows) if k == "WIN" else None
            ativos[k] = {
                "key": k, "nome": a.name, "preco": price, "fech_ant": prev if not complete else bars[-2][4],
                "var": (price / (prev if not complete else bars[-2][4]) - 1) * 100,
                "max": bars[-1][2], "min": bars[-1][3], "abertura": bars[-1][1], "data": d.dates[-1],
                "prob": rows, "confronto": conf, "niveis": lv, "intraday": self._intraday_read(intr[(k, "5")]),
                "analogo": r["analog"], "sigma_dia_pct": sig_d * 100, "parecidos": par,
                "padroes": self._patterns(k, intr_c[(k, "15")], is_open),
                "gap": self._gap_with_forecast(k, intr[(k, "15")], is_open, d, complete, rows),
                "tendencias": T.trends(bars, intr[(k, "5")]), "reversao": T.reversal_read(intr_c[(k, "5")]),
                "candles": {"D1": [list(b[:5]) for b in bars[-180:]],
                            "M15": [list(b[:5]) for b in intr[(k, "15")][-160:]],
                            "M5": [list(b[:5]) for b in intr[(k, "5")][-160:]]},
            }

        if "WIN" in ativos:
            ativos["WIN"]["acoes"] = self._acoes_mini(ativos["WIN"], is_open)
            ativos["WIN"]["fluxo"] = self._fluxo(ativos["WIN"], is_open)
        self._step("cruzando notícias, agenda e alertas")
        self._enrich_news(news_state, dd, dres)
        quotes = [q for q in (self._quote(a, daily[a.key]) for a in ASSETS) if q]
        ny = self._brasil_ny(quotes)
        state = {
            "ok": True, "atualizado": now, "duracao": round(time.time() - t0, 2), "mercado_aberto": is_open,
            "pregao": win_last, "pregao_fechado": complete, "ativos": ativos, "cotacoes": quotes, "brasil_ny": ny,
            "b3": self.b3["resumo"], "noticias": news_state, "bcb": self._bcb(), "focus": self._focus(),
            "ia": self.ai, "placar": self.mem.scoreboard(),
            "historico": self.mem.recent(), "avisos": notes,
            "abertura_estudo": (opening.get("estudo") if opening else (self._open_cache[1] or {}).get("estudo")),
            "tempo_real": bool(self.rt) and not self.parado, "dados_parados": self.parado, "simbolos_mt5": self.rt.get("simbolos"), "atraso": self._delay_text(),
            "aviso_legal": "Probabilidades estatísticas calculadas sobre histórico real e validadas fora da amostra. "
                           "Não são garantia de movimento nem recomendação de investimento. O painel não envia ordens.",
        }
        self._audit_daily = (daily["WIN"], {**fb}, kinds)
        self._audit_bars = {k: daily[k] for k in TARGETS}
        self._sim_intr = intr                                  # barras intraday do ciclo, para a simulação com custos      # insumos para a auditoria refazer os estudos de choque
        if "WDO" in dd:      # dólar local como "choque" para o mini índice (não entra na regressão do exterior)
            cm = dict(zip(dd["WDO"].dates, dd["WDO"].ret))
            dd["WIN"].x["CROSS"] = [cm.get(x, 0.0) for x in dd["WIN"].dates]
        al = alerts.from_rows(ativos)
        ev_cache = self._daily_cache.setdefault("shocks", {})
        shocks: list[dict] = []
        for k, d in dd.items():
            shocks += alerts.from_shocks(k, TARGETS[k].name, d, is_open or bool(d.fresh), ev_cache)
        al += alerts.strongest_shock(shocks)
        for k, a in ativos.items():
            rv = a.get("reversao")
            h = rv["historico"]["30 min"] if rv else None
            if rv and h["acerto"] is not None and h["n"]:
                rv["comprovado"] = h["acerto"] - 1.96 * math.sqrt(h["acerto"] * (1 - h["acerto"]) / h["n"]) > 0.5
            if rv and rv["sinal"] and is_open and rv.get("comprovado"):
                al.append({"nivel": "REVERSÃO", "lado": rv["sinal"], "ativo": k, "prob": h["acerto"] or 0.0, "horizonte": "reversão intraday",
                           "titulo": f"{a['nome']}: {rv['rotulo']}",
                           "texto": f"RSI {rv['rsi']:.0f}, {rv['vwap_z']:+.1f} desvios do VWAP. Nos últimos {h['n']} sinais iguais, o preço foi na "
                                    f"direção do sinal em {(h['acerto'] or 0) * 100:.0f}% das vezes em 30 min.",
                           "chave": f"{k}|rev|{int(rv['ultimo_ts']) // 1800}"})
        for k, a in ativos.items():
            g = a.get("gap") or {}
            hoje, hs = g.get("hoje"), g.get("historico") or {}
            if hoje and hoje.get("operar") and g.get("comprovado"):
                lado = hoje["lado"]
                # números da REGRA que o painel opera (sinal forte com alvo no gap fechado, histórico longo); o recente
                # entra só como complemento, sempre com o número de casos (com poucos casos ele chega a "100 %")
                hs = ((g.get("longo") or {}).get("alvo") or {}) if ((g.get("longo") or {}).get("alvo") or {}).get("n") else hs
                rec = g.get("forte") or {}
                rec_txt = (f" Recente (intradiário deste computador): {rec['acerto_bruto'] * 100:.0f}% em {rec['n']} sinais"
                           + (" — poucos casos, não conclua nada." if rec["n"] < 20 else ".")) if rec.get("n") else ""
                al.append({"nivel": "ESTRATÉGIA", "lado": lado, "ativo": k, "prob": hs.get("acerto_bruto") or 0.0, "horizonte": "devolução de gap",
                           "titulo": f"{a['nome']}: gap grande de {hoje['gap_pct']:+.2f}% na abertura — devolução de gap aponta "
                                     f"{'COMPRA' if lado > 0 else 'VENDA'}, alvo no gap fechado",
                           "texto": "SINAL FORTE: abriu fora da faixa de ontem e ontem fechou na mesma direção do gap. "
                                    f"Gap de {abs(hoje['z']):.1f} desvio: abriu em {hoje['abertura']:,.0f} contra {hoje['fech_ant']:,.0f} do fechamento "
                                    f"anterior. Entrada na abertura ou até 1 hora depois (o resultado histórico foi o mesmo); ALVO no gap fechado, {hoje['alvo']:,.0f} "
                                    f"(≈ R$ {hoje['alvo_rs']:,.0f} por contrato) — se não chegar, saída no fechamento; stop só de "
                                    f"proteção em {hoje['stop_preco']:,.0f} (2 desvios diários, ≈ R$ {hoje['stop_rs']:,.0f} por contrato). Na simulação com custos "
                                    f"(regra com alvo): {hs['n']} operações, {hs['acerto_bruto'] * 100:.0f}% de acerto, média de R$ {hs['liq_medio']:,.2f} por contrato, "
                                    f"pior queda acumulada de R$ {hs['pior_queda']:,.2f} ({hs.get('veredito', '')}). Sem stop, a perda num dia de tendência pode ser grande."
                                    + rec_txt,
                           "chave": f"{k}|gapfade|{a['data']}"})
        agenda = self._agenda(dd["WIN"])
        notes += agenda["erros"][:2]
        calm = self._calendar()
        self._merge_calendar(agenda, calm, now)
        al += self._calendar_alerts(calm, now)
        agenda["calendario"] = {"ok": calm.get("ok", False), "erro": calm.get("erro", ""), "n": len(calm.get("eventos", []))}
        if self.mt5 is not None and calm.get("erro"):
            notes.append(calm["erro"])
        for e in agenda["eventos"]:
            if e["dias"] <= 1 and e["impacto"] == "muito alto" and e.get("tipo") in ("fomc", "copom"):
                h = agenda["fomc_historico"] if e["tipo"] == "fomc" else None
                extra = (f" Nos {h['n']} dias de decisão do Fed desde 2021, o mini índice oscilou em média {h['abs_dia']:.2f}% "
                         f"(contra {h['abs_normal']:.2f}% num dia comum).") if h else ""
                al.append({"nivel": "AGENDA", "lado": 0, "ativo": "WIN", "prob": 0.0, "horizonte": "evento",
                           "titulo": f"{e['quando'].upper()} ({e['dia_semana']}, {e['hora']}): {e['evento']}",
                           "texto": "Evento de impacto muito alto: a direção só se define depois do anúncio e as faixas de preço "
                                    "do quadro tendem a ser estreitas demais nesse dia." + extra,
                           "chave": f"agenda|{e['tipo']}|{e['data']}"})
        state["agenda"] = agenda
        tg_ativos, tg_open, tg_agenda = ativos, is_open, agenda
        for ev in self.mem.bc_events(10):
            age = now - ev["ts"]
            if age > 15 * 60 or ev["origem"].startswith("dado econômico"):
                continue                       # dado econômico já tem o aviso 📊 DADO DIVULGADO; aqui fica só o registro
            lag = (ev["ts"] - ev["ts_pub"]) / 60 if ev.get("ts_pub") else 0
            antes = f" O ativo já tinha andado {ev['antes5'] * 100:+.2f}% nos 5 minutos anteriores." if ev.get("antes5") is not None else ""
            if ev["origem"].startswith("Banco Central"):
                efe = {-1: "dólar tende a CAIR", 1: "dólar tende a SUBIR", 0: "efeito incerto"}[ev["efeito"] or 0]
                al.append({"nivel": "BANCO CENTRAL", "lado": ev["efeito"] or 0, "ativo": "WDO", "prob": 1.0, "horizonte": "intervenção",
                           "titulo": f"Mini Dólar (WDO): Banco Central — {ev['tipo']} ({efe})",
                           "texto": f"“{ev['titulo']}”{' — ' + ev['fonte'] if ev.get('fonte') else ''}. Notícia publicada há {(now - ev['ts_pub']) / 60:.0f} min, "
                                    f"detectada {lag:.0f} min depois.{antes} Fontes públicas chegam depois dos terminais profissionais: "
                                    "parte do movimento pode já ter acontecido. Nenhuma ordem é enviada; o evento foi registrado.",
                           "chave": ev["chave"]})
            else:
                try:                           # o que movimentos iguais fizeram depois, no histórico de 1 min do MetaTrader
                    lt = brusco.leitura(self.brusco.get(ev["ativo"]), ev["efeito"] or 0, ev.get("z") or 0.0, ev["ts"], ev.get("antes5"),
                                        self.bc.sig1m.get(ev["ativo"]))
                except Exception:  # noqa: BLE001
                    lt = None
                al.append({"nivel": "MOVIMENTO BRUSCO", "lado": ev["efeito"], "ativo": ev["ativo"], "prob": 1.0, "horizonte": "preço",
                           "titulo": ev["titulo"] + (f" · {lt['curto']}" if lt else ""),
                           "leitura": lt,
                           "texto": f"Detectado às {brt(ev['ts']).strftime('%H:%M:%S')} pelo preço do MetaTrader.{antes} Pode ser intervenção do "
                                    "Banco Central, notícia ou ordem grande." + (f" {lt['texto']}" if lt else "") +
                                    " Nenhuma ordem é enviada; o evento foi registrado para medir o que acontece depois.",
                           "chave": ev["chave"]})
        for k, r in (getattr(self, "brusco_risco", {}) or {}).items():
            al.append({"nivel": "RISCO DE BRUSCO", "lado": r["lado"], "ativo": k, "prob": r["chance"], "horizonte": "15 min",
                       "titulo": f"{TARGETS[k].name}: risco elevado de movimento brusco nos próximos 15 min "
                                 f"({r['chance'] * 100:.0f}% no histórico, {r['razao']:.1f}x o normal)",
                       "texto": r["texto"], "chave": f"{k}|riscobrusco|{int(r.get('desde', now))}"})
        state["livro"] = self._livro_state()
        for k, L in state["livro"].items():
            sg = L.get("sinal")
            if sg and is_open:
                al.append({"nivel": "LIVRO + FLUXO", "lado": sg["lado"], "ativo": k, "prob": sg["regra"]["teste"]["acerto"],
                           "horizonte": sg["regra"]["alvo"], "titulo": f"{TARGETS[k].name}: livro de ofertas → {'COMPRA' if sg['lado'] > 0 else 'VENDA'} "
                                                                     f"({sg['regra']['alvo']})",
                           "texto": sg["texto"] + ". Regra aprovada no teste com os seus pregões gravados; probabilidade, não garantia. "
                                                  "Nenhuma ordem é enviada.",
                           "chave": f"{k}|livro|{int(time.time() // 300)}"})
        prio = {"ESTRATÉGIA": 0, "BANCO CENTRAL": 1, "MOVIMENTO BRUSCO": 1, "RISCO DE BRUSCO": 1, "LIVRO + FLUXO": 1, "DADO DIVULGADO": 1, "ALERTA": 2, "AGENDA": 3, "CONTEXTO": 5}
        al.sort(key=lambda x: (prio.get(x["nivel"], 4), -x["prob"]))
        state["bc_eventos"] = self.mem.bc_events(15)
        state["bc_resumo"] = bc_watch.summary(self.mem.bc_events(500))
        state["brusco"] = {k: v for k, v in self.brusco.items() if v}
        state["brusco_risco"] = getattr(self, "brusco_risco", {})
        try:
            state["saude"] = self.saude(ativos)
        except Exception:  # noqa: BLE001
            state["saude"] = []
        for r in state["saude"]:
            if r["nivel"] < 0:
                al.append({"nivel": "ATENÇÃO", "lado": 0, "ativo": r["ativo"], "prob": 0.0, "horizonte": r["horizonte"],
                           "titulo": f"{TARGETS[r['ativo']].name}: {r['horizonte']} está acertando abaixo do esperado ao vivo",
                           "texto": r["texto"] + ".", "chave": f"saude|{r['ativo']}|{r['horizonte']}|{today}"})
        state["alertas"] = al
        try:
            self._novidades(al, news_state, now)
        except Exception:  # noqa: BLE001 — novidades nunca derrubam o ciclo
            pass
        state["novidades"] = list(reversed(self._feed[-40:]))
        state["som"] = {"nivel": self.som, "servidor": os.name == "nt", "niveis": list(SOM_NIVEIS)}
        try:
            self._telegram(al, tg_ativos, tg_agenda, now, tg_open)
        except Exception:  # noqa: BLE001 — aviso nunca derruba o ciclo
            pass
        state["limiares"] = {"alerta": alerts.ALERTA, "atencao": alerts.ATENCAO, "telegram": all(alerts.telegram_config())}
        state["sintese"] = self._synthesis(state)
        state["leitura"] = self._narrative(state)
        with self.lock:
            self.state = state
        self._step("aguardando o próximo ciclo")
        if self.ciclos == 0:
            print(f"[b3-ai] primeira leitura concluída em {time.time() - t0:.0f}s", flush=True)
        self.ciclos += 1
        return state

    def _novidades(self, al: list[dict], news_state: Optional[dict], now: float) -> list[dict]:
        """Junta o que apareceu de novo desde o ciclo anterior: avisos (por chave) e manchetes relevantes (por título).
        Na primeira leitura só memoriza o que já existia, para não tocar o som por notícias antigas."""
        cand = []
        for a in al:
            cand.append({"chave": "a|" + a["chave"], "tipo": a["nivel"], "titulo": a["titulo"], "texto": a.get("texto", ""),
                         "lado": a.get("lado", 0), "ativo": a.get("ativo"), "link": "", "fonte": "painel",
                         "importante": a["nivel"] in FEED_IMPORTANTE, "ts_pub": now})
        for n in (news_state or {}).get("assuntos") or []:
            if now - (n.get("primeira") or 0) > 3 * 3600:
                continue                         # assunto que começou há mais de 3 horas não é novidade
            # um aviso por ASSUNTO: a mesma notícia em outras fontes não toca de novo
            extra = f"{n['n']} fontes" if n.get("n", 1) > 1 else ""
            cand.append({"chave": "h|" + n["id"], "tipo": "NOTÍCIA", "titulo": n["titulo"],
                         "texto": " · ".join(x for x in [", ".join(n.get("temas") or []), extra] if x),
                         "lado": n.get("ibov", 0), "ativo": "WIN", "link": n.get("link", ""), "fonte": n.get("fonte", ""),
                         "escopo": n.get("escopo", ""), "importante": False, "ts_pub": n.get("ultima") or now})
        new = [c for c in cand if c["chave"] not in self._feed_seen]
        self._feed_seen.update(c["chave"] for c in new)
        if not self._feed_primed:
            self._feed_primed = True
            return []
        for c in new:
            c["ts"] = now
            c["icone"] = FEED_ICONE.get(c["tipo"], "🔔")
        self._feed = (self._feed + sorted(new, key=lambda c: (not c["importante"], -c["ts_pub"])))[-80:]
        if new:
            self._beep(any(c["importante"] for c in new))
        return new

    def _beep(self, importante: bool) -> None:
        """Som no próprio Windows (toca mesmo com o navegador escondido atrás do MetaTrader)."""
        if os.name != "nt" or self.som == "desligado" or (self.som == "importantes" and not importante):
            return
        if not importante and time.time() - self._beep_ts < 20:
            return                               # várias manchetes seguidas: um som só
        self._beep_ts = time.time()

        def play() -> None:
            try:
                import winsound
                seq = [(1320, 180), (0, 90), (1320, 180), (0, 90), (1760, 380)] if importante else [(880, 140), (0, 60), (1175, 200)]
                for f, d in seq:
                    if f:
                        winsound.Beep(f, d)
                    else:
                        time.sleep(d / 1000)
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=play, name="b3-ai-som", daemon=True).start()

    # Telegram: os avisos que valem a pena receber no celular (os de vantagem medida e os de risco), e um resumo antes da abertura.
    TG_NIVEIS = {"ESTRATÉGIA": "🎯", "BANCO CENTRAL": "🏦", "MOVIMENTO BRUSCO": "⚡", "RISCO DE BRUSCO": "⚡", "LIVRO + FLUXO": "📖",
                 "DADO DIVULGADO": "📊", "ALERTA": "🚨"}

    def _telegram(self, al: list[dict], ativos: dict, agenda: dict, now: float, is_open: bool) -> None:
        if not all(alerts.telegram_config()):
            return
        niveis = {x.strip().upper() for x in os.environ.get("B3AI_TELEGRAM_NIVEIS", "").split(",") if x.strip()} or set(self.TG_NIVEIS)
        for x in al:
            ic = self.TG_NIVEIS.get(x["nivel"])
            if not ic or x["nivel"] not in niveis or x["chave"] in self._alerts_sent:
                continue
            self._alerts_sent.add(x["chave"])
            alerts.send_telegram(f"{ic} B3 AI — {x['nivel']}\n{x['titulo']}\n\n{x['texto']}"
                                 + ("\n\nProbabilidade histórica, não garantia. O painel não envia ordens." if x.get("lado") else ""))
        t = brt(now)
        mins = t.hour * 60 + t.minute
        ini = int(os.environ.get("B3AI_TELEGRAM_PREABERTURA", "8:20").split(":")[0]) * 60 + int(os.environ.get("B3AI_TELEGRAM_PREABERTURA", "8:20").split(":")[1])
        key = "preabertura|" + t.date().isoformat()
        if not is_open and cal.is_b3_day(t.date()) and ini <= mins < 9 * 60 and key not in self._alerts_sent:
            msg = self.preopen_text(ativos, agenda, now)
            if msg and alerts.send_telegram(msg):
                self._alerts_sent.add(key)

    @staticmethod
    def preopen_text(ativos: dict, agenda: dict, now: float) -> str:
        """Resumo antes da abertura: previsão da abertura, gatilho do gap forte e eventos do dia."""
        L = [f"☀️ B3 AI — antes da abertura ({brt(now).strftime('%d/%m')})", ""]
        for k in ("WIN", "WDO"):
            a = ativos.get(k)
            r = next((x for x in (a or {}).get("prob", []) if x["horizonte"] == "Abertura"), None)
            if a and r:
                up = r["p_alta"] >= 0.5
                ac = f" · acerto medido {r['oos_acerto'] * 100:.0f}%" if r.get("oos_acerto") is not None else ""
                L.append(f"{a['nome']}: abertura {'▲ ALTA' if up else '▼ QUEDA'} {max(r['p_alta'], r['p_queda']) * 100:.0f}%{ac}")
        g = ((ativos.get("WIN") or {}).get("gap") or {})
        pre, fo = g.get("pre"), g.get("forte") or {}
        if pre and pre.get("troca"):
            L += ["", "🔁 A abertura de hoje é troca de contrato do mini índice: o gap pode ser artificial — sem sinal de gap."]
        elif pre and pre.get("vespera_feriado"):
            L += ["", "🏖 Hoje é véspera de feriado: em 21 anos o gap forte acertou só ~36% nesses dias — sem sinal de gap."]
        elif pre and pre.get("cinzas"):
            L += ["", "🎭 Quarta-feira de Cinzas: a B3 abre às 13h e os gaps grandes devolveram só 4 de 12 vezes — sem sinal de gap."]
        elif pre and g.get("comprovado"):
            d = lambda v: f"{v:,.0f}".replace(",", ".")  # noqa: E731
            L += ["", f"🎯 Gap forte hoje: só se o mini índice abrir {'ACIMA' if pre['dia_de_alta'] else 'ABAIXO'} de {d(pre['gatilho'])} "
                      f"(gap de {pre['gap_necessario_pct']:+.2f}% sobre {d(pre['fechamento'])}) → {'VENDA' if pre['lado'] < 0 else 'COMPRA'}, alvo no gap fechado ({d(pre['fechamento'])}), senão até o fechamento."]
            if pre.get("situacao"):
                L.append(f"Pelo exterior agora: gap esperado de {pre.get('gap_esperado_pct') or 0:+.2f}% — sinal forte {pre['situacao']}.")
            if fo.get("n"):
                rs = f"{fo['liq_medio']:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                L.append(f"Histórico do sinal forte: {fo['n']} operações, {fo['acerto_bruto'] * 100:.0f}% de acerto, média R$ {rs} por contrato.")
        hoje = [e for e in agenda.get("eventos", []) if e.get("dias") == 0 and e.get("impacto") in ("alto", "muito alto")]
        if hoje:
            L += ["", "📅 Hoje: " + "; ".join(f"{e.get('hora', '')} {e['evento']}" for e in hoje[:6])]
        L += ["", "Probabilidades históricas, não garantia. O painel não envia ordens."]
        return "\n".join(L) if len(L) > 4 else ""

    def _brasil_ny(self, quotes: list[dict]) -> list[dict]:
        q = {x["key"]: x for x in quotes}
        fx = q.get("USDBRL", {}).get("var")
        papeis = {p["t"]: p for p in self.b3.get("papeis", [])}
        out = []
        for adr, local, lname in (("EWZ", "IBOV", "Ibovespa"), ("PBR", "PETR3", "PETR3"), ("VALE_ADR", "VALE3", "VALE3")):
            if adr not in q:
                continue
            lv = q["IBOV"]["var"] if local == "IBOV" and "IBOV" in q else (papeis.get(local) or {}).get("c")
            if lv is None or fx is None:
                continue
            usd = ((1 + lv / 100) / (1 + fx / 100) - 1) * 100
            out.append({"ny": q[adr]["nome"], "var_ny": q[adr]["var"], "local": lname, "var_local": lv, "local_em_usd": usd,
                        "diferenca": q[adr]["var"] - usd})
        return out

    def _remember(self, k: str, rows: list[dict], d: M.DailyData, bars5: list[tuple], base_ts: float, is_open: bool, complete: bool) -> None:
        closes = dict(zip(d.dates, d.close))
        last_done = d.dates[-1] if complete else d.dates[-2]
        for row in rows:
            hz = row["horizonte"]
            if row["tipo"] in ("diario", "semanal"):
                n = 1 if hz == "Diário" else 5
                if complete:   # só registra com o pregão-base fechado; atualiza até o próximo abrir
                    self.mem.record(k, hz, d.dates[-1], d.close[-1], row["p_alta"], replace=True)
                done_idx = d.dates.index(last_done)
                for due, ref, _p in self.mem.pending(k, hz):
                    if due in closes and d.dates.index(due) + n <= done_idx:
                        self.mem.resolve(k, hz, due, d.close[d.dates.index(due) + n], ref)
            elif row["tipo"] == "intraday" and is_open and bars5:
                self.mem.record(k, hz, str(int(base_ts)), bars5[-1][4], row["p_alta"])
            elif row["tipo"] == "abertura" and not is_open and complete:
                # vale a última previsão antes da abertura: substitui até o pregão abrir
                self.mem.record(k, "Abertura", d.dates[-1], d.close[-1], row["p_alta"], replace=True)
            elif row["tipo"] == "sessao" and is_open and row.get("ref"):
                h = brt(time.time()).hour
                if h in self.FECHO_CHECK:            # duas fotos por pregão: às 11h e às 14h
                    self.mem.record(k, "Fecho de hoje", f"{brt(time.time()).strftime('%Y-%m-%d')}|{h}", row["ref"], row["p_alta"])
        # abertura: confere com o primeiro negócio do pregão seguinte
        if bars5:
            opens = {}
            for ss in M.sessions_gap(bars5, 2 * 3600):
                opens.setdefault(brt(ss[0][0]).strftime("%Y-%m-%d"), ss[0][1])
            for due, ref, _p in self.mem.pending(k, "Abertura"):
                nxt = sorted(x for x in opens if x > due)
                if nxt:
                    self.mem.resolve(k, "Abertura", due, opens[nxt[0]], ref)
        for due, ref, _p in self.mem.pending(k, "Fecho de hoje"):
            day = due.split("|")[0]
            if day in closes and day <= last_done:
                self.mem.resolve(k, "Fecho de hoje", due, closes[day], ref)
        if bars5:
            by_ts = {int(b[0]): b[4] for b in bars5[-400:]}
            last_ts = int(bars5[-1][0])
            for hz, (tfm, hb) in M.HORIZONS_I.items():
                for due, ref, _p in self.mem.pending(k, hz):
                    target = int(due) + tfm * 60 * hb
                    if target in by_ts and target < last_ts:
                        self.mem.resolve(k, hz, due, by_ts[target], ref)
                    elif last_ts - target > 6 * 3600:
                        self.mem.resolve(k, hz, due, ref, ref)   # sem barra no alvo (fim de pregão): descarta como empate

    def _parecidos(self, k: str, bars: list[tuple], complete: bool, is_open: bool, rows: list[dict]) -> Optional[dict]:
        """Dias parecidos com hoje no histórico diário (refeito uma vez por pregão); antes da abertura, usa o gap esperado pelo exterior."""
        done = bars if complete else bars[:-1]
        key = (k, done[-1][0] if done else 0, len(done))
        cache = self._daily_cache.setdefault("parecidos", {})
        if cache.get(k, (None,))[0] != key:
            try:
                rw = analogs.build(done, simulate.skip_for(k, done))
                cache[k] = (key, rw, analogs.validate(rw, k))
            except Exception:  # noqa: BLE001
                cache[k] = (key, [], {})
        _key, rw, valid = cache[k]
        if not rw:
            return None
        try:
            if not complete:
                return analogs.today(bars, bars[-1][1], rw, valid)
            ab = next((x for x in rows if x["horizonte"] == "Abertura"), None)
            if ab and ab.get("ajuste_exterior") is not None:
                return analogs.today(done, done[-1][4] * (1 + ab["ajuste_exterior"] / 100), rw, valid, hipotetico=True)
        except Exception:  # noqa: BLE001
            return None
        return None

    @staticmethod
    def _long_note(g: dict) -> str:
        lg = (g.get("longo") or {}).get("forte") or {}
        if not lg.get("n"):
            return ""
        return (f" No histórico longo ({(g['longo'] or {}).get('anos')} anos, diário): {lg['n']} sinais fortes, {lg['acerto_bruto'] * 100:.0f}% de acerto, "
                f"média de R$ {lg['liq_medio']:,.2f} — " + ("vantagem confirmada também no longo prazo." if g.get("longo_comprovado") else
                "a vantagem NÃO aparece no longo prazo: é de uma fase recente do mercado; use tamanho reduzido."))

    def _fluxo(self, w: dict, is_open: bool) -> dict:
        """Fluxo de agressão de hoje (MetaTrader) + o veredito do estudo (python -m b3_ai --fonte mt5 fluxo).

        Só vira sinal se o estudo aprovou uma regra na 2ª metade dos dias; aí cada sinal é gravado e conferido no fechamento
        (horizonte "Fluxo de agressão"), como as outras previsões."""
        S = fluxo.load_study(self.data_dir)
        est = None
        if S:
            e = S.get("escolhida")
            est = {"dias": S.get("dias"), "periodo": S.get("periodo"), "veredito": S.get("veredito"), "gerado": S.get("gerado"),
                   "lado": S.get("lado"), "gap": S.get("gap"),
                   "escolhida": {k: e[k] for k in ("nome", "familia", "horario", "limiar", "teste2")} if e else None}
        closes, last_done = getattr(self, "_win_closes", ({}, ""))
        for due, ref, _p in self.mem.pending("WIN", "Fluxo de agressão"):
            day = due.split("|")[0]
            if day in closes and day <= last_done:
                self.mem.resolve("WIN", "Fluxo de agressão", due, closes[day], ref)
        out: dict = {"estudo": est}
        if self.mt5 is None:
            out["nota"] = "O fluxo de agressão vem do times & trades do MetaTrader: abra o painel pelo rodar_painel_tempo_real_MT5.bat."
            return out
        if not hasattr(self, "_live_flow"):
            self._live_flow = fluxo.LiveFlow()
        try:
            live = self.mt5.flow(self._live_flow)
        except Exception as e:  # noqa: BLE001
            live = None
            out["nota"] = f"fluxo pelo MetaTrader: {e}"
        if not live:
            out.setdefault("nota", "Sem negócios do mini índice hoje no MetaTrader (pregão ainda não abriu?).")
            return out
        bk = live.pop("buckets")
        out.update(live)
        try:                                     # saldo dos últimos 15 min (3 blocos FECHADOS de 5 min), para o livro + fluxo
            done = [b for b in bk if b["m"] + 5 <= live["minuto"]][-3:]
            sal = [((b.get("vb") or 0) - (b.get("vs") or 0)) / ((b.get("vb") or 0) + (b.get("vs") or 0)) for b in done
                   if (b.get("vb") or 0) + (b.get("vs") or 0)]
            self._fl15 = st.mean(sal) if len(sal) == 3 else None
        except Exception:  # noqa: BLE001
            self._fl15 = None
        if time.time() - getattr(self, "_flow_saved", 0) > 600 or live["minuto"] >= fluxo.FECHA:
            self._flow_saved = time.time()                    # guarda o dia a cada 10 min (e no fim do pregão)
            fluxo.save_live(self.data_dir, self._live_flow.day, live.get("simbolo", ""), live.get("lado"), bk)
        acc, curva = 0.0, []                     # saldo acumulado e preço a cada 5 min, para o gráfico
        for b in bk:
            acc += b["vb"] - b["vs"]
            curva.append([b["m"], round(acc), b["c"], round(b["vb"] - b["vs"])])
        out["curva"] = curva
        e = (S or {}).get("escolhida")
        if e and is_open and e["familia"] != "curto" and live["minuto"] >= e["horario"]:
            dl, vol, big, _l, pT = fluxo._cum(bk, e["horario"])
            x = (big if e["familia"] == "grandes" else dl) / vol if vol else 0.0
            sd = 1 if x >= e["limiar"] else -1 if x <= -e["limiar"] else 0
            if e["familia"] == "contra":
                sd = -sd
            if e["familia"] == "diverg" and pT is not None and (pT - bk[0]["o"]) * sd >= 0:
                sd = 0
            out["sinal"] = {"lado": sd, "valor": x, "horario": fluxo.hm(e["horario"]), "preco": pT}
            if sd and pT and live["minuto"] < e["horario"] + 20:
                p = 0.5 + (e["teste2"]["acerto"] - 0.5) * sd
                self.mem.record("WIN", "Fluxo de agressão", f"{brt(time.time()).strftime('%Y-%m-%d')}|{fluxo.hm(e['horario'])}", pT, p)
        rows = self.mem.resolved("WIN", "Fluxo de agressão", 200)
        out["ao_vivo"] = {"n": len(rows), "acertos": sum(1 for p, o in rows if (p >= 0.5) == (o == 1))}
        return out

    ACOES_CHECK = ((10, 30), (12, 0))     # fotos "mini × ações" por pregão (janela de 15 min a partir daí)
    ACOES_LIMIAR = 0.3                   # pp de diferença entre o mini e a cesta ponderada das ações
    ACOES_ESPERADO = 0.6                 # acerto do teste (8 meses de 15 min, poucos casos): fica EM OBSERVAÇÃO

    def _acoes_mini(self, w: dict, is_open: bool) -> Optional[dict]:
        """Ações que puxam o índice agora e a diferença entre o mini e o que as ações explicam.

        Teste (mai-dez/2026, 15 min): quando o mini está >0,3 pp acima (abaixo) da cesta ponderada às 10h30 ou 12h, ele seguiu
        para o mesmo lado até o fechamento em ~60-65 % das vezes, mas em só 20-30 casos — não comprovado. Por isso a regra é
        gravada e conferida ao vivo (horizonte "Mini × ações") e fica marcada EM OBSERVAÇÃO até juntar casos suficientes."""
        pux = market_b3.puxadores(self.b3.get("papeis", []), market_b3.load_pesos(self.data_dir))
        # resolve as fotos vencidas com o fechamento do dia
        closes, last_done = getattr(self, "_win_closes", ({}, ""))
        for due, ref, _p in self.mem.pending("WIN", "Mini × ações"):
            day = due.split("|")[0]
            if day in closes and day <= last_done:
                self.mem.resolve("WIN", "Mini × ações", due, closes[day], ref)
        if not pux:
            return None
        base = w.get("fech_ant") or w.get("preco")
        for r in pux["lista"]:
            r["pts"] = r["contrib"] / 100 * base
        out = {**pux, "lista": pux["lista"][:16], "cesta_pts": pux["cesta_var"] / 100 * base,
               "tempo_real": bool(self.b3_rt_liq), "mini_var": w.get("var")}
        now = brt(time.time())
        mins = now.hour * 60 + now.minute
        if not (is_open and 10 * 60 + 15 <= mins <= 17 * 60):
            out["nota"] = "A comparação mini × ações vale com as duas bolsas abertas (10h15 às 17h)."
            return out
        if not self.b3_rt_liq:
            out["nota"] = ("As ações estão chegando com ~15 min de atraso (sem o MetaTrader): a comparação com o mini, que é em tempo "
                           "real, ficaria distorcida. Abra o MetaTrader para ver a diferença.")
            return out
        dv = (w.get("var") or 0) - pux["cesta_var"]
        out["diferenca_pp"] = dv
        out["diferenca_pts"] = dv / 100 * base
        lado = 1 if dv > self.ACOES_LIMIAR else -1 if dv < -self.ACOES_LIMIAR else 0
        out["lado"] = lado
        rows = self.mem.resolved("WIN", "Mini × ações", 200)
        out["ao_vivo"] = {"n": len(rows), "acertos": sum(1 for p, o in rows if (p >= 0.5) == (o == 1))}
        if lado:
            for hh, mm in self.ACOES_CHECK:
                if hh * 60 + mm <= mins < hh * 60 + mm + 15:
                    self.mem.record("WIN", "Mini × ações", f"{now.strftime('%Y-%m-%d')}|{hh}h{mm:02d}", w["preco"],
                                    0.5 + (self.ACOES_ESPERADO - 0.5) * lado)
        return out

    FECHO_CHECK = (11, 14)
    SAUDE_JANELA = 20          # últimas previsões conferidas usadas na comparação
    SAUDE_MIN = 8              # abaixo disso: poucos dados para julgar

    def saude(self, ativos: dict) -> list[dict]:
        """Conferência automática: o acerto ao vivo das previsões que valem está dentro do esperado pelo teste?

        Esperado = média da confiança registrada em cada previsão (max(p, 1−p)); no gap forte, o acerto do histórico.
        Abaixo do esperado = a chance de acertar tão pouco por azar, se o teste estivesse certo, é menor que 5 %."""
        out = []
        alvo = [("WIN", "Gap sinal forte"), ("WIN", "Abertura"), ("WDO", "Abertura"), ("WIN", "Fecho de hoje"),
                ("WDO", "Fecho de hoje"), ("WIN", "Diário"), ("WDO", "Diário"),
                ("WIN", "Mini × ações"), ("WIN", "Fluxo de agressão"), ("WIN", "Gap + Keltner")]
        for k, hz in alvo:
            rows = self.mem.resolved(k, hz, self.SAUDE_JANELA)
            n = len(rows)
            hits = sum(1 for p, o in rows if (p >= 0.5) == (o == 1))
            if hz == "Gap + Keltner":
                esp = simulate.KELTNER_TESTE["recente"]["acerto"]
            elif hz == "Gap sinal forte":
                # a conferência ao vivo sai no alvo (gap fechado): compara com o acerto da MESMA regra no histórico longo
                # (~60 %), não com o recente, que com poucos casos chega a 100 % e acusaria "abaixo do esperado" no 1º erro
                gl = (((ativos.get(k) or {}).get("gap") or {}).get("longo") or {}).get("alvo") or {}
                esp = gl.get("acerto_bruto") if gl.get("n") else 0.60
            else:
                esp = st.mean([max(p, 1 - p) for p, _o in rows]) if rows else None
            r = {"ativo": k, "horizonte": hz, "n": n, "acertos": hits, "acerto": hits / n if n else None, "esperado": esp}
            if n < self.SAUDE_MIN or esp is None:
                r.update(status="poucos dados", nivel=0, texto=f"{n} de {self.SAUDE_MIN} previsões conferidas para julgar")
            else:
                cdf = sum(math.comb(n, i) * esp ** i * (1 - esp) ** (n - i) for i in range(hits + 1))
                r["p_azar"] = cdf
                if cdf < 0.05:
                    r.update(status="abaixo do esperado", nivel=-1,
                             texto=f"acertou {hits} de {n}; o teste prometia ~{esp * 100:.0f}%. Tão pouco acerto por azar teria "
                                   f"só {cdf * 100:.1f}% de chance: pode ter deixado de funcionar — reduza ou pause")
                elif hits / n >= esp - 0.1:
                    r.update(status="dentro do esperado", nivel=1, texto=f"acertou {hits} de {n} (teste: ~{esp * 100:.0f}%)")
                else:
                    r.update(status="um pouco abaixo", nivel=0,
                             texto=f"acertou {hits} de {n} (teste: ~{esp * 100:.0f}%) — ainda dentro do que o azar explica")
            out.append(r)
        return out

    @staticmethod
    def _narrative(s: dict) -> list[str]:
        out: list[str] = []
        w = s["ativos"].get("WIN")
        if not w:
            return out
        prob = {r["horizonte"]: r for r in w["prob"]}
        d, wk = prob.get("Diário"), prob.get("Semanal")
        c = w["confronto"]
        out.append(f"Exterior × Brasil: os mercados internacionais implicavam {c['implicito']:+.2f}% para o mini índice no pregão de "
                   f"{fmt_date(c['data'])}; ele fez {c['realizado']:+.2f}%. {c['leitura']}")
        if c["fatores"]:
            out.append("Maiores pesos do exterior: " + "; ".join(
                (f"{x['nome']} {x['var']:+.1f} pb" if x["tipo"] == "yield" else f"{x['nome']} {x['var']:+.2f}%")
                + f" → {x['contrib']:+.2f} p.p." for x in c["fatores"][:3]) + ".")
        if c["pos_fechamento"] and abs(c["pos_fechamento_total"]) >= 0.05:
            out.append(f"Depois do fechamento da B3 o exterior já andou e implica {c['pos_fechamento_total']:+.2f}% na abertura "
                       "— esse ajuste já está nas probabilidades diária e semanal.")
        if d:
            out.append(f"Mini índice — próximo pregão ({d['alvo']}): {d['p_alta'] * 100:.0f}% de alta × {d['p_queda'] * 100:.0f}% de queda "
                       f"→ {d['sinal']} ({d['confianca']}; acerto fora da amostra {((d['oos_acerto'] or 0) * 100):.1f}% em {d['oos_n']} pregões).")
        if wk:
            out.append(f"Semana ({wk['alvo']}): {wk['p_alta'] * 100:.0f}% de alta × {wk['p_queda'] * 100:.0f}% de queda → {wk['sinal']}.")
        b = s.get("b3")
        if b and b.get("pct_altas") is not None:
            out.append(f"Mercado à vista: {b['altas']} altas × {b['quedas']} quedas entre {b['liquidas']} ações líquidas "
                       f"({b['pct_altas'] * 100:.0f}% subindo); {((b['acima_mm200'] or 0) * 100):.0f}% acima da média de 200 dias. "
                       + (f"Setor mais forte: {b['setores'][0]['setor']} ({b['setores'][0]['var']:+.2f}%); mais fraco: "
                          f"{b['setores'][-1]['setor']} ({b['setores'][-1]['var']:+.2f}%)." if b["setores"] else ""))
        n = s.get("noticias")
        if n:
            dn = n["diario"]
            temas = "; ".join(t["tema"] for t in dn["temas"][:3]) or "sem tema dominante"
            out.append(f"Notícias (últimas 36 h): viés {dn['leitura_ibov']} para a bolsa (score {dn['score_ibov']:+d}) e "
                       f"{dn['leitura_dolar']} para o real. Temas: {temas}.")
        x = s["ativos"].get("WDO")
        if x:
            dx = {r["horizonte"]: r for r in x["prob"]}.get("Diário")
            if dx:
                out.append(f"Mini dólar — próximo pregão: {dx['p_alta'] * 100:.0f}% de alta × {dx['p_queda'] * 100:.0f}% de queda → {dx['sinal']}.")
        return out
