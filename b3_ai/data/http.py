"""HTTP mínimo (biblioteca padrão): GET/POST com retries e User-Agent de navegador."""

from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"


class DataError(RuntimeError):
    pass


# host → contexto com os certificados do certifi, só para os sites que falharam na verificação com os do Windows.
# Os demais continuam com os certificados do Windows (que podem incluir o do antivírus que inspeciona HTTPS).
_CTX: dict[str, ssl.SSLContext] = {}


def _certifi_ctx() -> Optional[ssl.SSLContext]:
    """Alguns Windows não têm o certificado intermediário de certos sites (ex.: scanner.tradingview.com) e a verificação
    falha. A segunda tentativa usa a lista de autoridades do pacote certifi — a verificação continua LIGADA."""
    try:
        import certifi  # type: ignore
    except ImportError:
        return None
    return ssl.create_default_context(cafile=certifi.where())


def _is_cert_error(e: Exception) -> bool:
    return isinstance(getattr(e, "reason", e), ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(e)


def fetch(url: str, data: Optional[bytes] = None, headers: Optional[dict[str, str]] = None,
          timeout: float = 20.0, retries: int = 2) -> str:
    h = {"User-Agent": UA, "Accept": "*/*", "Cache-Control": "no-cache"}
    h.update(headers or {})
    last: Exception = DataError("sem tentativa")
    host = urllib.parse.urlsplit(url).hostname or ""
    for attempt in range(retries + 1):
        try:
            u = url
            if attempt and isinstance(last, DataError) and "HTTP 304" in str(last):
                u = url + ("&" if "?" in url else "?") + f"_={int(time.time())}"     # cache intermediário respondeu 304
            req = urllib.request.Request(u, data=data, headers=h)
            with urllib.request.urlopen(req, timeout=timeout, context=_CTX.get(host)) as r:
                return r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            last = DataError(f"HTTP {e.code} em {url.split('?')[0]}")
            if e.code in (400, 401, 403, 404):
                break
        except Exception as e:  # noqa: BLE001 — rede: qualquer falha vira DataError
            if _is_cert_error(e) and host not in _CTX:
                ctx = _certifi_ctx()
                if ctx is not None:
                    _CTX[host] = ctx
                    continue                              # tenta de novo na hora, só este site, com os certificados do certifi
                last = DataError(f"certificado do site não reconhecido pelo Windows em {url.split('?')[0]} — instale o "
                                 "pacote certifi (no Prompt: python -m pip install certifi) e reinicie o painel")
                break
            last = DataError(f"{type(e).__name__}: {e} em {url.split('?')[0]}")
        time.sleep(0.6 * (attempt + 1))
    raise last


def get_json(url: str, **kw: Any) -> Any:
    try:
        return json.loads(fetch(url, **kw))
    except json.JSONDecodeError as e:
        raise DataError(f"resposta não é JSON em {url.split('?')[0]}: {e}")


def post_json(url: str, payload: dict, **kw: Any) -> Any:
    body = json.dumps(payload).encode()
    try:
        return json.loads(fetch(url, data=body, headers={"Content-Type": "application/json"}, **kw))
    except json.JSONDecodeError as e:
        raise DataError(f"resposta não é JSON em {url}: {e}")
