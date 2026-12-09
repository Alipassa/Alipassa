#!/usr/bin/env python3
"""Auditoria estática: confirma que um EA .mq5 é PAPER ONLY.

Remove comentários e strings do código MQL5 e procura qualquer chamada capaz de
enviar, alterar ou fechar ordens reais, além de DLLs/execução externa que
poderiam contornar a regra. Também exige `input bool InpPaperOnly = true`.

Uso:
    python verificar_paper_only.py caminho/B3AI_PAPER_EXECUTOR.mq5 [outros.mq5 ...]

Saída 0 = aprovado; 1 = reprovado; 2 = erro de uso/leitura.
Somente biblioteca padrão.
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

# (regex, motivo). Aplicadas ao código já sem comentários e sem strings.
FORBIDDEN: list[tuple[str, str]] = [
    (r"\bOrderSend(Async)?\s*\(", "envio de ordem (OrderSend/OrderSendAsync)"),
    (r"\bOrderCheck\s*\(", "OrderCheck prepara ordem real; desnecessário em PAPER"),
    (r"\bCTrade\b", "classe de execução CTrade"),
    (r"#\s*include\s*<\s*Trade[\\/]", "include da biblioteca Trade (Trade.mqh etc.)"),
    (r"\bMqlTradeRequest\b", "estrutura de requisição de ordem"),
    (r"\.\s*(Buy|Sell|BuyLimit|SellLimit|BuyStop|SellStop|OrderOpen|OrderModify|OrderDelete|"
     r"PositionOpen|PositionClose|PositionClosePartial|PositionCloseBy|PositionModify)\s*\(",
     "método de execução (Buy/Sell/Position*/Order*)"),
    (r"(?<![\w.])(Buy|Sell|PositionClose|PositionOpen|PositionModify)\s*\(",
     "chamada direta Buy/Sell/Position*"),
    (r"#\s*import\b", "#import (DLL/biblioteca externa pode contornar a regra)"),
    (r"\b(ShellExecute\w*|WinExec|CreateProcess\w*)\b", "execução de processo externo"),
]

PAPER_INPUT = re.compile(r"\binput\s+bool\s+InpPaperOnly\s*=\s*(true|false)\s*;")


@dataclass
class Finding:
    line: int
    reason: str
    snippet: str


def strip_comments_and_strings(src: str) -> str:
    """Troca comentários e literais por espaços, preservando quebras de linha
    (assim os números de linha continuam corretos)."""
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            while i < n and src[i] != "\n":
                out.append(" ")
                i += 1
        elif c == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n and not (src[i] == "*" and i + 1 < n and src[i + 1] == "/"):
                out.append("\n" if src[i] == "\n" else " ")
                i += 1
            if i < n:
                out.append("  ")
                i += 2
        elif c in "\"'":
            quote = c
            out.append(" ")
            i += 1
            while i < n and src[i] != quote and src[i] != "\n":
                if src[i] == "\\" and i + 1 < n:
                    out.append("  ")
                    i += 2
                    continue
                out.append(" ")
                i += 1
            if i < n and src[i] == quote:
                out.append(" ")
                i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def read_source(path: Path) -> str:
    raw = path.read_bytes()
    # O MetaEditor costuma salvar em UTF-16 LE com BOM.
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252")


def audit(src: str) -> tuple[list[Finding], str | None]:
    """Retorna (problemas, valor de InpPaperOnly ou None se ausente)."""
    clean = strip_comments_and_strings(src)
    original_lines = src.splitlines()
    findings: list[Finding] = []
    for pattern, reason in FORBIDDEN:
        for m in re.finditer(pattern, clean):
            line = clean.count("\n", 0, m.start()) + 1
            snippet = original_lines[line - 1].strip() if line - 1 < len(original_lines) else ""
            findings.append(Finding(line, reason, snippet))
    m = PAPER_INPUT.search(clean)
    paper = m.group(1) if m else None
    if paper is None:
        findings.append(Finding(0, "não encontrei `input bool InpPaperOnly = true;`", ""))
    elif paper != "true":
        line = clean.count("\n", 0, m.start()) + 1
        findings.append(Finding(line, "InpPaperOnly com padrão false", original_lines[line - 1].strip()))
    findings.sort(key=lambda f: f.line)
    return findings, paper


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    status = 0
    for arg in argv:
        path = Path(arg)
        try:
            src = read_source(path)
        except OSError as e:
            print(f"[ERRO] {path}: {e}")
            return 2
        findings, _ = audit(src)
        if findings:
            status = 1
            print(f"[REPROVADO] {path}")
            for f in findings:
                where = f"linha {f.line}" if f.line else "arquivo"
                print(f"  - {where}: {f.reason}" + (f"  →  {f.snippet}" if f.snippet else ""))
        else:
            print(f"[OK] {path}: nenhuma chamada de execução real; InpPaperOnly = true")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
