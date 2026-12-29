"""多渠道消息推送模块（微信 Server酱/PushPlus、飞书、钉钉、企业微信、SMTP 邮件、Telegram、Bark）。

所有渠道的消息均自动附带：
1. 每日网页版直达链接（如已部署 GitHub Pages 或配置 SITE_URL）
2. 每篇精选文献的中文概括 + 原文直达链接 + 免费全文/PDF 直达链接
"""

from __future__ import annotations

import base64
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import hashlib
import hmac
import html
import logging
import os
import re
import smtplib
import time
from typing import Any
import urllib.parse

from src.http_client import http_post_json, http_request
from src.models import DailyDigest
from src.renderer import build_digest_page_url, render_email_html, render_markdown

logger = logging.getLogger(__name__)


def _build_compact_markdown(digest: DailyDigest, *, include_summary: bool = True) -> str:
    """构建适合聊天群与移动端阅读的精炼 Markdown（每篇均带可点直达链接）。"""
    page_url = build_digest_page_url(digest.site_url, digest.date)
    lines: list[str] = [
        f"### 📚 {digest.site_title}（{digest.date}）",
        f"> {digest.editorial_intro}",
        "",
    ]
    if page_url:
        lines.append(f"🌐 **[点击打开网页版完整日报]({page_url})**")
        lines.append("")

    for idx, p in enumerate(digest.papers, start=1):
        lines.append(f"**{idx}. [{p.track_label}] {p.zh_title}**")
        lines.append(f"- 来源：{p.venue}（趣味 {p.fun_score}/10 · 权威 {p.authority_score}/10）")
        lines.append(f"- 💡 亮点：{p.one_liner}")
        if include_summary:
            lines.append(f"- 📝 概括：{p.summary}")
        lines.append(f"- ✨ 趣味点：{p.why_interesting}")
        links: list[str] = []
        if p.primary_read_url:
            links.append(f"[📖 直达原文]({p.primary_read_url})")
        if p.pdf_url and p.pdf_url != p.primary_read_url:
            links.append(f"[📄 免费全文/PDF]({p.pdf_url})")
        if p.code_url:
            links.append(f"[💻 代码/项目]({p.code_url})")
        if links:
            lines.append("- 🔗 链接：" + " ｜ ".join(links))
        lines.append("")

    return "\n".join(lines).strip()


def _chunk_text_by_bytes(text: str, max_bytes: int = 3800) -> list[str]:
    """按 UTF-8 字节长度安全切分长消息（适配企业微信 4096 字节上限）。"""
    if len(text.encode("utf-8")) <= max_bytes:
        return [text]

    chunks: list[str] = []
    current_lines: list[str] = []
    current_bytes = 0

    for line in text.splitlines():
        line_bytes = len((line + "\n").encode("utf-8"))
        if current_lines and current_bytes + line_bytes > max_bytes:
            chunks.append("\n".join(current_lines).strip())
            current_lines = [line]
            current_bytes = line_bytes
        else:
            current_lines.append(line)
            current_bytes += line_bytes

    if current_lines:
        chunks.append("\n".join(current_lines).strip())
    return chunks


# ------------------------------------------------------------------------------
# 1. Server酱（微信推送：自动兼容 Server酱 Turbo 与 Server酱³）
# ------------------------------------------------------------------------------
def send_serverchan(digest: DailyDigest, sendkey: str) -> None:
    title = f"今日权威文献精选（{digest.date} · {len(digest.papers)}篇）"
    desp = render_markdown(digest)

    # Server酱³ 的 SendKey 形如 sctp1234tXXXX
    sctp_match = re.match(r"^sctp(\d+)t", sendkey, flags=re.IGNORECASE)
    if sctp_match:
        uid = sctp_match.group(1)
        url = f"https://{uid}.push.ft07.com/send/{sendkey}.send"
    else:
        url = f"https://sctapi.ftqq.com/{sendkey}.send"

    http_request(
        url,
        method="POST",
        form_body={"title": title[:32], "desp": desp},
        timeout=25.0,
    )


# ------------------------------------------------------------------------------
# 2. PushPlus（微信精简 HTML 富文本推送，严格控制在 2 万字上限以内）
# ------------------------------------------------------------------------------
def build_pushplus_html(digest: DailyDigest) -> str:
    """构造超精简 HTML（严格控制在数千字以内，绝不触发 PushPlus 长度上限）。"""
    page_url = build_digest_page_url(digest.site_url, digest.date)
    parts: list[str] = [
        f"<h3>📚 {html.escape(digest.site_title)} · {html.escape(digest.date)}</h3>"
        f"<p>{html.escape(digest.editorial_intro[:220])}</p>",
    ]
    if page_url:
        parts.append(f"<p>🌐 <a href='{html.escape(page_url)}'><b>点此打开网页版完整日报（含全部详情与收藏）→</b></a></p>")
    parts.append("<hr/>")

    for idx, p in enumerate(digest.papers, start=1):
        links: list[str] = []
        if p.primary_read_url:
            links.append(f"<a href='{html.escape(p.primary_read_url)}'>📖直达原文</a>")
        if p.pdf_url and p.pdf_url != p.primary_read_url:
            links.append(f"<a href='{html.escape(p.pdf_url)}'>📄免费PDF</a>")
        if p.code_url:
            links.append(f"<a href='{html.escape(p.code_url)}'>💻代码</a>")

        summary_short = p.summary[:180] + ("..." if len(p.summary) > 180 else "")
        why_short = p.why_interesting[:100] + ("..." if len(p.why_interesting) > 100 else "")
        parts.append(
            f"<p><b>{idx}. [{html.escape(p.track_label)}] {html.escape(p.zh_title[:80])}</b><br/>"
            f"<small>{html.escape(p.venue[:60])} · 趣味{p.fun_score}/10 · 权威{p.authority_score}/10</small><br/>"
            f"💡 {html.escape(p.one_liner[:120])}<br/>"
            f"📝 {html.escape(summary_short)}<br/>"
            f"✨ {html.escape(why_short)}<br/>"
            f"🔗 {' | '.join(links)}</p>"
        )

    return "".join(parts)


def send_pushplus(digest: DailyDigest, token: str, topic: str = "") -> None:
    content = build_pushplus_html(digest)
    template = "html"
    # 双重保险：严格限制在 6000 字符以内，彻底杜绝 PushPlus 2 万字/字节上限报错
    if len(content) > 6000:
        content = _build_compact_markdown(digest, include_summary=False)[:5800]
        template = "markdown"

    logger.info("准备发送 PushPlus 推送（template=%s, 长度=%d 字符）", template, len(content))
    payload: dict[str, Any] = {
        "token": token,
        "title": f"📚 每日权威趣味文献 · {digest.date}（{len(digest.papers)}篇）",
        "content": content,
        "template": template,
    }
    if topic:
        payload["topic"] = topic
    resp = http_post_json("https://www.pushplus.plus/send", payload, timeout=25.0)
    if isinstance(resp, dict) and resp.get("code") not in (None, 200):
        raise RuntimeError(f"PushPlus 返回错误: {resp}")


# ------------------------------------------------------------------------------
# 3. 飞书自定义机器人 Webhook（精美互动卡片 + 直达按钮）
# ------------------------------------------------------------------------------
def build_feishu_payload(digest: DailyDigest, secret: str = "") -> dict[str, Any]:
    page_url = build_digest_page_url(digest.site_url, digest.date)
    elements: list[dict[str, Any]] = [
        {
            "tag": "div",
            "text": {"tag": "lark_md", "content": f"✨ **今日导读**：{digest.editorial_intro}"},
        },
        {"tag": "hr"},
    ]

    for idx, p in enumerate(digest.papers, start=1):
        links: list[str] = []
        if p.primary_read_url:
            links.append(f"[📖 直达原文]({p.primary_read_url})")
        if p.pdf_url and p.pdf_url != p.primary_read_url:
            links.append(f"[📄 免费全文/PDF]({p.pdf_url})")
        if p.code_url:
            links.append(f"[💻 代码/项目]({p.code_url})")

        content = (
            f"**{idx}. [{p.track_label}] {p.zh_title}**\n"
            f"🏛️ {p.venue} ｜ 趣味 {p.fun_score}/10 · 权威 {p.authority_score}/10\n"
            f"💡 **亮点**：{p.one_liner}\n"
            f"📝 **概括**：{p.summary}\n"
            f"🎯 **趣味点**：{p.why_interesting}\n"
            + ("🔗 " + " ｜ ".join(links) if links else "")
        )
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": content}})
        if idx < len(digest.papers):
            elements.append({"tag": "hr"})

    if page_url:
        elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "🌐 打开网页版完整日报"},
                        "url": page_url,
                        "type": "primary",
                    }
                ],
            }
        )

    payload: dict[str, Any] = {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "template": "orange",
                "title": {
                    "tag": "plain_text",
                    "content": f"📚 {digest.site_title} · {digest.date}（{len(digest.papers)}篇）",
                },
            },
            "elements": elements,
        },
    }

    if secret:
        timestamp = str(int(time.time()))
        string_to_sign = f"{timestamp}\n{secret}".encode("utf-8")
        hmac_code = hmac.new(string_to_sign, b"", digestmod=hashlib.sha256).digest()
        payload["timestamp"] = timestamp
        payload["sign"] = base64.b64encode(hmac_code).decode("utf-8")

    return payload


def send_feishu(digest: DailyDigest, webhook_url: str, secret: str = "") -> None:
    payload = build_feishu_payload(digest, secret=secret)
    resp = http_post_json(webhook_url, payload, timeout=25.0)
    if isinstance(resp, dict) and resp.get("code") not in (None, 0) and resp.get("StatusCode") not in (None, 0):
        raise RuntimeError(f"飞书 Webhook 返回错误: {resp}")


# ------------------------------------------------------------------------------
# 4. 钉钉自定义机器人 Webhook（支持 HMAC-SHA256 加签）
# ------------------------------------------------------------------------------
def build_dingtalk_signed_url(webhook_url: str, secret: str = "") -> str:
    if not secret:
        return webhook_url
    timestamp = str(round(time.time() * 1000))
    string_to_sign = f"{timestamp}\n{secret}".encode("utf-8")
    hmac_code = hmac.new(secret.encode("utf-8"), string_to_sign, digestmod=hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
    sep = "&" if "?" in webhook_url else "?"
    return f"{webhook_url}{sep}timestamp={timestamp}&sign={sign}"


def send_dingtalk(digest: DailyDigest, webhook_url: str, secret: str = "") -> None:
    url = build_dingtalk_signed_url(webhook_url, secret=secret)
    payload = {
        "msgtype": "markdown",
        "markdown": {
            "title": f"每日权威趣味文献 · {digest.date}",
            "text": _build_compact_markdown(digest, include_summary=True),
        },
    }
    resp = http_post_json(url, payload, timeout=25.0)
    if isinstance(resp, dict) and resp.get("errcode") not in (None, 0):
        raise RuntimeError(f"钉钉 Webhook 返回错误: {resp}")


# ------------------------------------------------------------------------------
# 5. 企业微信群机器人 Webhook（自动分片防超 4096 字节上限）
# ------------------------------------------------------------------------------
def send_wecom(digest: DailyDigest, webhook_url: str) -> None:
    text = _build_compact_markdown(digest, include_summary=True)
    for part in _chunk_text_by_bytes(text, max_bytes=3700):
        resp = http_post_json(
            webhook_url,
            {"msgtype": "markdown", "markdown": {"content": part}},
            timeout=25.0,
        )
        if isinstance(resp, dict) and resp.get("errcode") not in (None, 0):
            raise RuntimeError(f"企业微信 Webhook 返回错误: {resp}")


# ------------------------------------------------------------------------------
# 6. SMTP 邮件推送（QQ 邮箱 / 163 邮箱 / Gmail 等，精美 HTML + 纯文本回退）
# ------------------------------------------------------------------------------
def send_smtp_email(
    digest: DailyDigest,
    *,
    host: str,
    port: int,
    user: str,
    password: str,
    to_addrs: str,
) -> None:
    recipients = [addr.strip() for addr in re.split(r"[,;]+", to_addrs) if addr.strip()]
    if not recipients:
        raise ValueError("EMAIL_TO 未配置有效收件邮箱")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"📚 {digest.site_title} · {digest.date}（{len(digest.papers)}篇精选）"
    msg["From"] = user
    msg["To"] = ", ".join(recipients)

    msg.attach(MIMEText(render_markdown(digest), "plain", "utf-8"))
    msg.attach(MIMEText(render_email_html(digest), "html", "utf-8"))

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=25) as server:
            server.login(user, password)
            server.sendmail(user, recipients, msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=25) as server:
            server.ehlo()
            server.starttls()
            server.login(user, password)
            server.sendmail(user, recipients, msg.as_string())


# ------------------------------------------------------------------------------
# 7. Telegram Bot 推送
# ------------------------------------------------------------------------------
def send_telegram(digest: DailyDigest, bot_token: str, chat_id: str) -> None:
    page_url = build_digest_page_url(digest.site_url, digest.date)
    lines = [
        f"<b>📚 {html.escape(digest.site_title)} · {html.escape(digest.date)}</b>",
        f"<i>{html.escape(digest.editorial_intro)}</i>",
        "",
    ]
    if page_url:
        lines.append(f'🌐 <a href="{html.escape(page_url)}">打开网页版完整日报</a>')
        lines.append("")

    for idx, p in enumerate(digest.papers, start=1):
        link_parts: list[str] = []
        if p.primary_read_url:
            link_parts.append(f'<a href="{html.escape(p.primary_read_url)}">📖 直达原文</a>')
        if p.pdf_url and p.pdf_url != p.primary_read_url:
            link_parts.append(f'<a href="{html.escape(p.pdf_url)}">📄 免费PDF</a>')
        if p.code_url:
            link_parts.append(f'<a href="{html.escape(p.code_url)}">💻 代码</a>')

        lines.append(f"<b>{idx}. [{html.escape(p.track_label)}] {html.escape(p.zh_title)}</b>")
        lines.append(f"🏛️ {html.escape(p.venue)} | 趣味 {p.fun_score}/10 · 权威 {p.authority_score}/10")
        lines.append(f"💡 {html.escape(p.one_liner)}")
        lines.append(f"📝 {html.escape(p.summary)}")
        if link_parts:
            lines.append("🔗 " + " | ".join(link_parts))
        lines.append("")

    full_text = "\n".join(lines).strip()
    api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    for chunk in _chunk_text_by_bytes(full_text, max_bytes=3600):
        resp = http_post_json(
            api_url,
            {
                "chat_id": chat_id,
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=25.0,
        )
        if isinstance(resp, dict) and not resp.get("ok", True):
            raise RuntimeError(f"Telegram 返回错误: {resp}")


# ------------------------------------------------------------------------------
# 8. Bark（iOS 推送，点开直接跳转今日日报网页或首篇原文）
# ------------------------------------------------------------------------------
def send_bark(digest: DailyDigest, bark_url: str) -> None:
    target_url = build_digest_page_url(digest.site_url, digest.date)
    if not target_url and digest.papers:
        target_url = digest.papers[0].primary_read_url

    preview_lines = [f"{i}. {p.zh_title}" for i, p in enumerate(digest.papers[:5], start=1)]
    payload: dict[str, Any] = {
        "title": f"📚 今日权威文献（{digest.date} · {len(digest.papers)}篇）",
        "body": digest.editorial_intro + "\n" + "\n".join(preview_lines),
        "group": "DailyPaperRadar",
    }
    if target_url:
        payload["url"] = target_url
    http_post_json(bark_url.rstrip("/"), payload, timeout=20.0)


# ------------------------------------------------------------------------------
# 统一分发入口
# ------------------------------------------------------------------------------
def dispatch_notifications(digest: DailyDigest) -> dict[str, str]:
    """检测所有已配置环境变量的推送渠道并逐一发送，返回各渠道状态。"""
    results: dict[str, str] = {}

    def _run(name: str, fn: Any) -> None:
        try:
            fn()
            results[name] = "ok"
            logger.info("推送渠道 [%s] 发送成功", name)
        except Exception as exc:
            results[name] = f"error: {exc}"
            logger.error("推送渠道 [%s] 发送失败: %s", name, exc)

    sc_key = os.environ.get("SERVERCHAN_SENDKEY", "").strip()
    if sc_key:
        _run("serverchan", lambda: send_serverchan(digest, sc_key))

    pp_token = os.environ.get("PUSHPLUS_TOKEN", "").strip()
    if pp_token:
        pp_topic = os.environ.get("PUSHPLUS_TOPIC", "").strip()
        _run("pushplus", lambda: send_pushplus(digest, pp_token, topic=pp_topic))

    feishu_url = os.environ.get("FEISHU_WEBHOOK_URL", "").strip()
    if feishu_url:
        feishu_secret = os.environ.get("FEISHU_SECRET", "").strip()
        _run("feishu", lambda: send_feishu(digest, feishu_url, secret=feishu_secret))

    dt_url = os.environ.get("DINGTALK_WEBHOOK_URL", "").strip()
    if dt_url:
        dt_secret = os.environ.get("DINGTALK_SECRET", "").strip()
        _run("dingtalk", lambda: send_dingtalk(digest, dt_url, secret=dt_secret))

    wecom_url = os.environ.get("WECOM_WEBHOOK_URL", "").strip()
    if wecom_url:
        _run("wecom", lambda: send_wecom(digest, wecom_url))

    smtp_host = os.environ.get("SMTP_HOST", "").strip()
    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASS", "").strip()
    email_to = os.environ.get("EMAIL_TO", "").strip() or smtp_user
    if smtp_host and smtp_user and smtp_pass and email_to:
        smtp_port = int(os.environ.get("SMTP_PORT", "465").strip() or "465")
        _run(
            "smtp_email",
            lambda: send_smtp_email(
                digest,
                host=smtp_host,
                port=smtp_port,
                user=smtp_user,
                password=smtp_pass,
                to_addrs=email_to,
            ),
        )

    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if tg_token and tg_chat:
        _run("telegram", lambda: send_telegram(digest, tg_token, tg_chat))

    bark_url = os.environ.get("BARK_URL", "").strip()
    if bark_url:
        _run("bark", lambda: send_bark(digest, bark_url))

    if not results:
        logger.info("未检测到已配置的推送渠道环境变量，已跳过消息推送（仅生成本地与网页产物）。")

    return results
