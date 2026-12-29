"""基于 Python 标准库的轻量 HTTP 客户端与文本清洗工具。"""

from __future__ import annotations

import html
import json
import os
import re
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request


def build_user_agent() -> str:
    email = os.environ.get("CONTACT_EMAIL", "").strip()
    if email:
        return f"DailyPaperRadar/1.0 (mailto:{email})"
    return "DailyPaperRadar/1.0 (+https://github.com/daily-paper-radar)"


def http_request(
    url: str,
    *,
    method: str = "GET",
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    form_body: dict[str, Any] | None = None,
    timeout: float = 25.0,
    retries: int = 2,
    backoff_sec: float = 2.0,
) -> tuple[int, bytes]:
    """发起 HTTP/HTTPS 请求，内置指数退避重试与规范 User-Agent。"""
    if params:
        query_str = urllib.parse.urlencode(
            {k: v for k, v in params.items() if v is not None and v != ""},
            doseq=True,
        )
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}{query_str}"

    req_headers: dict[str, str] = {
        "User-Agent": build_user_agent(),
        "Accept": "*/*",
    }
    data: bytes | None = None

    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        req_headers["Content-Type"] = "application/json; charset=utf-8"
    elif form_body is not None:
        data = urllib.parse.urlencode(form_body).encode("utf-8")
        req_headers["Content-Type"] = "application/x-www-form-urlencoded; charset=utf-8"

    if headers:
        req_headers.update(headers)

    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            body_preview = ""
            try:
                body_preview = exc.read().decode("utf-8", errors="replace")[:400]
            except Exception:
                pass
            # 对 429 限流或 5xx 服务端异常自动重试
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                wait_sec = backoff_sec * (2**attempt)
                if retry_after and retry_after.isdigit():
                    wait_sec = min(float(retry_after), 20.0)
                time.sleep(wait_sec)
                last_exc = RuntimeError(f"HTTP {exc.code} for {url}: {body_preview}")
                continue
            raise RuntimeError(f"HTTP {exc.code} for {url}: {body_preview}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(backoff_sec * (2**attempt))
                continue
            raise RuntimeError(f"Network error for {url}: {exc}") from exc

    raise RuntimeError(f"Request failed for {url}: {last_exc}")


def http_get_json(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 25.0,
    retries: int = 2,
) -> Any:
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    _, raw = http_request(
        url,
        method="GET",
        params=params,
        headers=req_headers,
        timeout=timeout,
        retries=retries,
    )
    return json.loads(raw.decode("utf-8", errors="replace"))


def http_get_text(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 25.0,
    retries: int = 2,
) -> str:
    _, raw = http_request(
        url,
        method="GET",
        params=params,
        headers=headers,
        timeout=timeout,
        retries=retries,
    )
    return raw.decode("utf-8", errors="replace")


def http_post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 60.0,
    retries: int = 2,
) -> Any:
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    _, raw = http_request(
        url,
        method="POST",
        headers=req_headers,
        json_body=payload,
        timeout=timeout,
        retries=retries,
    )
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text}


def strip_markup(text: str | None) -> str:
    """清除 JATS XML / HTML 标签与多余空白，保留干净可读的摘要文本。"""
    if not text:
        return ""
    # 去掉类似 <jats:title>Abstract</jats:title>
    cleaned = re.sub(r"<jats:title[^>]*>.*?</jats:title>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def reconstruct_openalex_abstract(inverted_index: dict[str, list[int]] | None) -> str:
    """将 OpenAlex 的 abstract_inverted_index 还原为完整摘要字符串。"""
    if not inverted_index or not isinstance(inverted_index, dict):
        return ""
    positions: list[tuple[int, str]] = []
    for word, idx_list in inverted_index.items():
        if not isinstance(idx_list, list):
            continue
        for pos in idx_list:
            if isinstance(pos, int):
                positions.append((pos, word))
    if not positions:
        return ""
    positions.sort(key=lambda item: item[0])
    return strip_markup(" ".join(word for _, word in positions))
