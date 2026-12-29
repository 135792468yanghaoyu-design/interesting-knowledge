"""每日文献产物渲染器：输出 JSON 存档、Markdown 日报、RSS 订阅与高颜值 GitHub Pages 静态网站。"""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import format_datetime
import html
import json
from pathlib import Path
from typing import Any

from src.models import CuratedPaper, DailyDigest


def build_digest_page_url(site_url: str, date_str: str) -> str:
    """生成指定日期网页直达链接（如 https://user.github.io/repo/?date=2026-12-29）。"""
    base = (site_url or "").strip()
    if not base:
        return ""
    base = base.rstrip("/") + "/"
    return f"{base}?date={date_str}"


def render_markdown(digest: DailyDigest) -> str:
    """生成适合存档与推送阅读的每日 Markdown 报告（附所有直达链接）。"""
    lines: list[str] = [
        f"# {digest.site_title} · {digest.date}",
        "",
        f"> {digest.editorial_intro}",
        "",
    ]

    page_url = build_digest_page_url(digest.site_url, digest.date)
    if page_url:
        lines.append(f"🌐 **网页版完整阅读**：[{page_url}]({page_url})")
    lines.append(
        f"🤖 **AI 引擎**：{digest.ai_provider_used} ｜ "
        f"📊 **今日筛选**：共抓取 {digest.total_fetched} 篇 → 去重 {digest.total_after_dedup} 篇 → 精选 {len(digest.papers)} 篇"
    )
    lines.append("")
    lines.append("---")
    lines.append("")

    for idx, p in enumerate(digest.papers, start=1):
        lines.append(f"## {idx}. [{p.track_label}] {p.zh_title}")
        lines.append("")
        lines.append(f"**原文标题**：{p.title}")
        meta_parts = [
            f"**来源**：{p.venue}",
            f"**发布**：{p.published_date}",
            f"**趣味度**：{p.fun_score}/10",
            f"**权威度**：{p.authority_score}/10",
        ]
        if p.upvotes:
            meta_parts.append(f"**社区热度**：🔥 {p.upvotes}")
        lines.append(" ｜ ".join(meta_parts))
        if p.authors:
            author_str = ", ".join(p.authors[:5]) + (" et al." if len(p.authors) > 5 else "")
            lines.append(f"**作者**：{author_str}")
        if p.tags:
            lines.append("**标签**：" + " ".join(f"`#{t}`" for t in p.tags))
        lines.append("")
        lines.append(f"- 💡 **一句话亮点**：{p.one_liner}")
        lines.append(f"- 📝 **核心概括**：{p.summary}")
        lines.append(f"- ✨ **为什么有意思**：{p.why_interesting}")

        link_parts: list[str] = []
        if p.primary_read_url:
            link_parts.append(f"[📖 直达原文]({p.primary_read_url})")
        if p.pdf_url and p.pdf_url != p.primary_read_url:
            link_parts.append(f"[📄 免费全文/PDF]({p.pdf_url})")
        if p.code_url:
            link_parts.append(f"[💻 代码/项目主页]({p.code_url})")
        if link_parts:
            lines.append("- 🔗 **直达链接**：" + " ｜ ".join(link_parts))
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def render_email_html(digest: DailyDigest) -> str:
    """生成高兼容性的内联样式 HTML（用于邮件推送与 PushPlus 微信富文本推送）。"""
    page_url = build_digest_page_url(digest.site_url, digest.date)
    cards_html: list[str] = []

    track_colors = {
        "top_journals": ("#9A3412", "#FFF7ED"),
        "ai_cs": ("#1D4ED8", "#EFF6FF"),
        "life_med": ("#047857", "#ECFDF5"),
        "custom_topics": ("#6D28D9", "#F5F3FF"),
    }

    for idx, p in enumerate(digest.papers, start=1):
        fg, bg = track_colors.get(p.track, ("#334155", "#F1F5F9"))
        links: list[str] = []
        if p.primary_read_url:
            links.append(
                f'<a href="{html.escape(p.primary_read_url)}" target="_blank" '
                'style="display:inline-block;padding:7px 14px;background:#1C2430;color:#FFFFFF;'
                'text-decoration:none;border-radius:6px;font-size:13px;font-weight:600;margin-right:8px;margin-top:6px;">'
                "📖 直达原文</a>"
            )
        if p.pdf_url and p.pdf_url != p.primary_read_url:
            links.append(
                f'<a href="{html.escape(p.pdf_url)}" target="_blank" '
                'style="display:inline-block;padding:7px 14px;background:#047857;color:#FFFFFF;'
                'text-decoration:none;border-radius:6px;font-size:13px;font-weight:600;margin-right:8px;margin-top:6px;">'
                "📄 免费全文/PDF</a>"
            )
        if p.code_url:
            links.append(
                f'<a href="{html.escape(p.code_url)}" target="_blank" '
                'style="display:inline-block;padding:7px 14px;background:#4338CA;color:#FFFFFF;'
                'text-decoration:none;border-radius:6px;font-size:13px;font-weight:600;margin-top:6px;">'
                "💻 代码/项目</a>"
            )

        tags_html = "".join(
            f'<span style="display:inline-block;font-size:12px;color:#475569;background:#F1F5F9;'
            f'padding:2px 8px;border-radius:999px;margin-right:6px;">#{html.escape(t)}</span>'
            for t in p.tags
        )

        cards_html.append(
            f"""
            <div style="background:#FFFFFF;border:1px solid #E5E7EB;border-radius:12px;padding:18px 20px;margin-bottom:16px;">
              <div style="margin-bottom:8px;">
                <span style="display:inline-block;font-size:12px;font-weight:700;color:{fg};background:{bg};padding:3px 10px;border-radius:999px;margin-right:8px;">
                  {html.escape(p.track_label)}
                </span>
                <span style="font-size:12px;color:#64748B;">
                  {html.escape(p.venue)} · {html.escape(p.published_date)} · 趣味 {p.fun_score}/10 · 权威 {p.authority_score}/10
                </span>
              </div>
              <h3 style="margin:6px 0 4px 0;font-size:17px;line-height:1.45;color:#0F172A;">
                {idx}. {html.escape(p.zh_title)}
              </h3>
              <div style="font-size:12px;color:#64748B;margin-bottom:10px;line-height:1.4;">
                {html.escape(p.title)}
              </div>
              <div style="background:#FAF8F4;border-left:3px solid #D97706;padding:8px 12px;margin-bottom:10px;font-size:14px;color:#1E293B;line-height:1.6;">
                <strong>💡 一句话亮点：</strong>{html.escape(p.one_liner)}
              </div>
              <p style="margin:0 0 8px 0;font-size:14px;color:#334155;line-height:1.7;">
                <strong>📝 核心概括：</strong>{html.escape(p.summary)}
              </p>
              <p style="margin:0 0 10px 0;font-size:14px;color:#334155;line-height:1.7;">
                <strong>✨ 为什么有意思：</strong>{html.escape(p.why_interesting)}
              </p>
              <div style="margin-bottom:10px;">{tags_html}</div>
              <div>{"".join(links)}</div>
            </div>
            """
        )

    web_banner = ""
    if page_url:
        web_banner = (
            f'<div style="margin-top:12px;">'
            f'<a href="{html.escape(page_url)}" target="_blank" '
            'style="display:inline-block;padding:9px 18px;background:#D97706;color:#FFFFFF;'
            'text-decoration:none;border-radius:8px;font-size:14px;font-weight:700;">'
            "🌐 打开网页版完整日报（支持筛选与历史回顾） →</a></div>"
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"></head>
<body style="margin:0;padding:16px;background:#FAF8F4;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;color:#1E293B;">
  <div style="max-width:740px;margin:0 auto;">
    <div style="background:#1C2430;color:#FAF8F4;border-radius:14px;padding:22px 24px;margin-bottom:18px;">
      <div style="font-size:12px;letter-spacing:1px;color:#FBBF24;font-weight:700;">DAILY PAPER RADAR · {html.escape(digest.date)}</div>
      <h1 style="margin:6px 0 8px 0;font-size:22px;line-height:1.35;">{html.escape(digest.site_title)}</h1>
      <p style="margin:0;font-size:14px;line-height:1.7;color:#E2E8F0;">{html.escape(digest.editorial_intro)}</p>
      {web_banner}
    </div>
    {"".join(cards_html)}
    <div style="text-align:center;font-size:12px;color:#94A3B8;padding:12px 0;">
      由免费 AI ({html.escape(digest.ai_provider_used)}) 自动筛选概括 · 共抓取 {digest.total_fetched} 篇，精选 {len(digest.papers)} 篇
    </div>
  </div>
</body>
</html>"""


def render_rss_xml(digest: DailyDigest) -> str:
    """生成 RSS 2.0 订阅文件 docs/rss.xml。"""
    site_link = digest.site_url or "https://github.com/"
    pub_rfc = format_datetime(datetime.now(timezone.utc))
    items_xml: list[str] = []

    for p in digest.papers:
        link = p.primary_read_url or site_link
        desc = (
            f"<p><strong>[{html.escape(p.track_label)} · {html.escape(p.venue)}]</strong></p>"
            f"<p><strong>一句话亮点：</strong>{html.escape(p.one_liner)}</p>"
            f"<p><strong>核心概括：</strong>{html.escape(p.summary)}</p>"
            f"<p><strong>为什么有意思：</strong>{html.escape(p.why_interesting)}</p>"
            f"<p>原文链接：<a href=\"{html.escape(link)}\">{html.escape(link)}</a></p>"
        )
        if p.pdf_url:
            desc += f'<p>免费全文/PDF：<a href="{html.escape(p.pdf_url)}">{html.escape(p.pdf_url)}</a></p>'

        items_xml.append(
            f"""    <item>
      <title>{html.escape(f"[{p.track_label}] {p.zh_title}")}</title>
      <link>{html.escape(link)}</link>
      <guid isPermaLink="false">{html.escape(f"{digest.date}:{p.uid}")}</guid>
      <pubDate>{pub_rfc}</pubDate>
      <description><![CDATA[{desc}]]></description>
    </item>"""
        )

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>{html.escape(digest.site_title)}</title>
    <link>{html.escape(site_link)}</link>
    <description>{html.escape(digest.site_subtitle)}</description>
    <language>zh-CN</language>
    <lastBuildDate>{pub_rfc}</lastBuildDate>
{chr(10).join(items_xml)}
  </channel>
</rss>
"""


def _safe_inline_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


def render_static_website_html(digest: DailyDigest, archive_index: list[dict[str, Any]]) -> str:
    """生成可直接公开发布（GitHub Pages / Cloudflare Pages / EdgeOne Pages）的每日文献网站。"""
    initial_digest_js = _safe_inline_json(digest.to_dict())
    archive_index_js = _safe_inline_json(archive_index)
    total_days = max(len(archive_index), 1)
    total_papers_all = sum(int(item.get("count", 0)) for item in archive_index) or len(digest.papers)
    og_url = html.escape(digest.site_url or "")

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(digest.site_title)} · 每日精选全球顶刊与前沿论文</title>
  <meta name="description" content="{html.escape(digest.site_subtitle)}" />
  <meta property="og:type" content="website" />
  <meta property="og:title" content="{html.escape(digest.site_title)} · {html.escape(digest.date)}" />
  <meta property="og:description" content="{html.escape(digest.editorial_intro)}" />
  {f'<meta property="og:url" content="{og_url}" />' if og_url else ''}
  <link rel="icon" href="data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 100 100%22><text y=%22.9em%22 font-size=%2290%22>📚</text></svg>" />
  <link rel="alternate" type="application/rss+xml" title="{html.escape(digest.site_title)} RSS" href="./rss.xml" />
  <style>
    :root {{
      --bg: #FAF8F4;
      --surface: #FFFFFF;
      --surface-soft: #F3EFE8;
      --ink: #1C2430;
      --muted: #5F6B7A;
      --border: #E6E0D5;
      --accent: #C25E00;
      --accent-soft: #FFF4E6;
      --oa: #047857;
      --code: #4338CA;
      --star: #D97706;
      --shadow: 0 4px 20px rgba(28, 36, 48, 0.06);
      --radius: 16px;
    }}
    [data-theme="dark"] {{
      --bg: #11161F;
      --surface: #1A2230;
      --surface-soft: #222C3D;
      --ink: #F1F5F9;
      --muted: #94A3B8;
      --border: #2C394E;
      --accent: #F59E0B;
      --accent-soft: rgba(245, 158, 11, 0.14);
      --oa: #10B981;
      --code: #818CF8;
      --star: #FBBF24;
      --shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
    }}
    * {{ box-sizing: border-box; }}
    html {{ scroll-behavior: smooth; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI", sans-serif;
      line-height: 1.65;
      transition: background 0.2s ease, color 0.2s ease;
    }}
    .wrap {{
      max-width: 1040px;
      margin: 0 auto;
      padding: 20px 18px 72px;
    }}
    .hero {{
      background: linear-gradient(135deg, #162030 0%, #26344B 100%);
      color: #FAF8F4;
      border-radius: 22px;
      padding: 28px 30px 24px;
      box-shadow: var(--shadow);
      margin-bottom: 20px;
      position: relative;
      overflow: hidden;
    }}
    .hero::after {{
      content: "";
      position: absolute;
      right: -60px;
      top: -60px;
      width: 260px;
      height: 260px;
      background: radial-gradient(circle, rgba(245,158,11,0.28) 0%, rgba(245,158,11,0) 70%);
      pointer-events: none;
    }}
    .hero-top {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
      margin-bottom: 10px;
    }}
    .kicker {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      font-size: 12px;
      letter-spacing: 1.2px;
      text-transform: uppercase;
      color: #FBBF24;
      font-weight: 700;
    }}
    .live-dot {{
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: #34D399;
      box-shadow: 0 0 0 3px rgba(52, 211, 153, 0.25);
    }}
    .hero-actions {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }}
    .ghost-btn {{
      background: rgba(255,255,255,0.12);
      color: #FAF8F4;
      border: 1px solid rgba(255,255,255,0.2);
      border-radius: 999px;
      padding: 6px 13px;
      font-size: 12px;
      cursor: pointer;
      text-decoration: none;
      transition: background 0.15s ease;
    }}
    .ghost-btn:hover {{ background: rgba(255,255,255,0.22); }}
    .hero h1 {{
      margin: 4px 0 6px;
      font-size: clamp(24px, 3.6vw, 32px);
      font-family: Georgia, "Songti SC", "Noto Serif SC", serif;
      letter-spacing: 0.3px;
    }}
    .hero-sub {{
      margin: 0 0 12px;
      font-size: 13.5px;
      color: #94A3B8;
    }}
    .editorial {{
      margin: 0;
      font-size: 15px;
      color: #E2E8F0;
      max-width: 840px;
      background: rgba(255,255,255,0.06);
      border-left: 3px solid #FBBF24;
      padding: 10px 14px;
      border-radius: 0 10px 10px 0;
    }}
    .hero-meta {{
      margin-top: 16px;
      display: flex;
      flex-wrap: wrap;
      gap: 8px 18px;
      font-size: 12px;
      color: #CBD5E1;
    }}
    .archive-panel {{
      display: none;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 16px 18px;
      margin-bottom: 18px;
      box-shadow: var(--shadow);
    }}
    .archive-panel.open {{ display: block; }}
    .archive-panel-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 12px;
    }}
    .archive-panel-head h3 {{
      margin: 0;
      font-size: 15px;
    }}
    .archive-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
      gap: 10px;
      max-height: 280px;
      overflow-y: auto;
    }}
    .archive-card {{
      text-align: left;
      background: var(--surface-soft);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 10px 12px;
      cursor: pointer;
      color: var(--ink);
      transition: border-color 0.15s ease;
    }}
    .archive-card:hover, .archive-card.current {{
      border-color: var(--accent);
    }}
    .archive-card-date {{
      font-weight: 700;
      font-size: 13.5px;
      margin-bottom: 4px;
    }}
    .archive-card-intro {{
      font-size: 12px;
      color: var(--muted);
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }}
    .toolbar {{
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 20px;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 12px 16px;
    }}
    .tabs {{
      display: flex;
      flex-wrap: wrap;
      gap: 7px;
    }}
    .tab {{
      border: 1px solid var(--border);
      background: transparent;
      color: var(--muted);
      padding: 6px 13px;
      border-radius: 999px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.15s ease;
    }}
    .tab.active, .tab:hover {{
      background: var(--ink);
      color: var(--bg);
      border-color: var(--ink);
    }}
    .controls {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }}
    .search-input, .date-select, .sort-select {{
      background: var(--surface-soft);
      color: var(--ink);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 7px 11px;
      font-size: 13px;
      outline: none;
    }}
    .search-input {{ width: 175px; }}
    .grid {{
      display: grid;
      grid-template-columns: 1fr;
      gap: 18px;
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 22px 24px;
      box-shadow: var(--shadow);
      transition: transform 0.15s ease, border-color 0.15s ease;
    }}
    .card:hover {{
      transform: translateY(-2px);
      border-color: var(--accent);
    }}
    .card.highlight {{
      border-color: var(--accent);
      box-shadow: 0 0 0 3px var(--accent-soft);
    }}
    .card-head {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      margin-bottom: 10px;
    }}
    .badge-group {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
    }}
    .track-badge {{
      font-size: 12px;
      font-weight: 700;
      padding: 3px 10px;
      border-radius: 999px;
    }}
    .track-top_journals {{ background: #FFF7ED; color: #9A3412; }}
    .track-ai_cs {{ background: #EFF6FF; color: #1D4ED8; }}
    .track-life_med {{ background: #ECFDF5; color: #047857; }}
    .track-custom_topics {{ background: #F5F3FF; color: #6D28D9; }}
    [data-theme="dark"] .track-top_journals {{ background: rgba(249,115,22,0.18); color: #FDBA74; }}
    [data-theme="dark"] .track-ai_cs {{ background: rgba(59,130,246,0.18); color: #93C5FD; }}
    [data-theme="dark"] .track-life_med {{ background: rgba(16,185,129,0.18); color: #6EE7B7; }}
    [data-theme="dark"] .track-custom_topics {{ background: rgba(139,92,246,0.18); color: #C4B5FD; }}
    .venue {{
      font-size: 13px;
      color: var(--muted);
      font-weight: 600;
    }}
    .scores {{
      display: flex;
      gap: 8px;
      font-size: 12px;
      color: var(--muted);
    }}
    .score-pill {{
      background: var(--surface-soft);
      padding: 3px 9px;
      border-radius: 999px;
      font-weight: 600;
    }}
    .zh-title {{
      margin: 4px 0 4px;
      font-size: 20px;
      line-height: 1.4;
      color: var(--ink);
    }}
    .zh-title a {{
      color: inherit;
      text-decoration: none;
    }}
    .zh-title a:hover {{ color: var(--accent); }}
    .en-title {{
      font-size: 13px;
      color: var(--muted);
      margin-bottom: 12px;
    }}
    .one-liner {{
      background: var(--accent-soft);
      border-left: 4px solid var(--accent);
      padding: 10px 14px;
      border-radius: 0 10px 10px 0;
      margin-bottom: 14px;
      font-size: 14.5px;
      font-weight: 500;
    }}
    .section-text {{
      margin: 0 0 10px;
      font-size: 14.5px;
      color: var(--ink);
      opacity: 0.92;
    }}
    .section-text strong {{ color: var(--ink); }}
    .tags {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin: 12px 0 14px;
    }}
    .tag {{
      font-size: 12px;
      color: var(--muted);
      background: var(--surface-soft);
      padding: 2px 9px;
      border-radius: 999px;
    }}
    .card-actions {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      padding-top: 12px;
      border-top: 1px dashed var(--border);
    }}
    .btn {{
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 7px 14px;
      border-radius: 9px;
      font-size: 13px;
      font-weight: 600;
      text-decoration: none;
      cursor: pointer;
      border: none;
      transition: opacity 0.15s ease, transform 0.1s ease;
    }}
    .btn:hover {{ opacity: 0.9; }}
    .btn-primary {{ background: var(--ink); color: var(--bg); }}
    .btn-oa {{ background: var(--oa); color: #FFFFFF; }}
    .btn-code {{ background: var(--code); color: #FFFFFF; }}
    .btn-soft {{
      background: var(--surface-soft);
      color: var(--ink);
      border: 1px solid var(--border);
    }}
    .btn-star.saved {{
      background: var(--accent-soft);
      color: var(--star);
      border: 1px solid var(--star);
    }}
    .empty {{
      text-align: center;
      padding: 48px 20px;
      color: var(--muted);
      background: var(--surface);
      border-radius: var(--radius);
      border: 1px dashed var(--border);
    }}
    .toast {{
      position: fixed;
      left: 50%;
      bottom: 28px;
      transform: translateX(-50%) translateY(20px);
      background: #182232;
      color: #FFFFFF;
      padding: 10px 18px;
      border-radius: 999px;
      font-size: 13px;
      font-weight: 600;
      opacity: 0;
      pointer-events: none;
      transition: opacity 0.2s ease, transform 0.2s ease;
      z-index: 999;
      box-shadow: 0 8px 24px rgba(0,0,0,0.25);
    }}
    .toast.show {{
      opacity: 1;
      transform: translateX(-50%) translateY(0);
    }}
    footer {{
      margin-top: 40px;
      text-align: center;
      font-size: 12.5px;
      color: var(--muted);
      line-height: 1.8;
    }}
    footer a {{
      color: var(--accent);
      text-decoration: none;
    }}
    @media (max-width: 640px) {{
      .hero {{ padding: 22px 18px; }}
      .card {{ padding: 18px 16px; }}
      .search-input {{ width: 100%; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="hero">
      <div class="hero-top">
        <div class="kicker">
          <span class="live-dot"></span>
          <span id="dateKicker">DAILY PAPER RADAR · {html.escape(digest.date)}</span>
        </div>
        <div class="hero-actions">
          <button class="ghost-btn" id="archiveToggle" type="button">📅 往期总览（{total_days}期）</button>
          <button class="ghost-btn" id="shareSiteBtn" type="button">📤 分享本站</button>
          <a class="ghost-btn" href="./rss.xml" target="_blank">📡 RSS 订阅</a>
          <button class="ghost-btn" id="themeToggle" type="button">🌙 深色</button>
        </div>
      </div>
      <h1 id="siteTitle">{html.escape(digest.site_title)}</h1>
      <p class="hero-sub">{html.escape(digest.site_subtitle)} · 每天北京时间 08:00 自动更新</p>
      <p class="editorial" id="editorialIntro">{html.escape(digest.editorial_intro)}</p>
      <div class="hero-meta" id="heroMeta"></div>
    </header>

    <section class="archive-panel" id="archivePanel">
      <div class="archive-panel-head">
        <h3>📅 往期精选归档（已累计更新 {total_days} 期 · 共收录 {total_papers_all} 篇前沿论文）</h3>
        <button class="btn btn-soft" id="archiveClose" type="button">收起</button>
      </div>
      <div class="archive-grid" id="archiveGrid"></div>
    </section>

    <section class="toolbar">
      <div class="tabs" id="trackTabs">
        <button class="tab active" data-track="all">全部领域</button>
        <button class="tab" data-track="top_journals">综合顶刊</button>
        <button class="tab" data-track="ai_cs">AI 与计算机</button>
        <button class="tab" data-track="life_med">生命与医学</button>
        <button class="tab" data-track="custom_topics">跨学科探索</button>
        <button class="tab" data-track="bookmarks" id="bookmarkTab">⭐ 我的收藏 (0)</button>
      </div>
      <div class="controls">
        <input class="search-input" id="searchInput" type="search" placeholder="搜索标题、期刊或标签..." />
        <select class="sort-select" id="sortSelect" aria-label="排序方式">
          <option value="default">编辑推荐</option>
          <option value="fun">趣味度最高</option>
          <option value="authority">权威度最高</option>
        </select>
        <select class="date-select" id="dateSelect" aria-label="选择历史日期"></select>
      </div>
    </section>

    <main class="grid" id="paperGrid"></main>

    <footer>
      <div>每日权威趣味文献雷达 · 公开免费阅读站 · 支持 <a href="./rss.xml" target="_blank">RSS 订阅</a> 与浏览器书签收藏</div>
      <div>说明：中文导读与亮点由 AI 依据论文官方公开标题与摘要辅助生成，学术引用与细节请以每篇附带的官方原文链接为准。</div>
    </footer>
  </div>

  <div class="toast" id="toast"></div>

  <script>
    window.__INITIAL_DIGEST__ = {initial_digest_js};
    window.__ARCHIVE_INDEX__ = {archive_index_js};

    (function () {{
      const BOOKMARK_KEY = "paper_radar_bookmarks_v1";
      let currentDigest = window.__INITIAL_DIGEST__;
      let archiveList = Array.isArray(window.__ARCHIVE_INDEX__) ? window.__ARCHIVE_INDEX__ : [];
      let activeTrack = "all";
      let sortBy = "default";
      let searchTerm = "";
      let toastTimer = null;

      const $grid = document.getElementById("paperGrid");
      const $dateSelect = document.getElementById("dateSelect");
      const $sortSelect = document.getElementById("sortSelect");
      const $searchInput = document.getElementById("searchInput");
      const $dateKicker = document.getElementById("dateKicker");
      const $siteTitle = document.getElementById("siteTitle");
      const $editorialIntro = document.getElementById("editorialIntro");
      const $heroMeta = document.getElementById("heroMeta");
      const $themeToggle = document.getElementById("themeToggle");
      const $archivePanel = document.getElementById("archivePanel");
      const $archiveGrid = document.getElementById("archiveGrid");
      const $bookmarkTab = document.getElementById("bookmarkTab");
      const $toast = document.getElementById("toast");

      function esc(str) {{
        return String(str || "")
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;")
          .replace(/"/g, "&quot;");
      }}

      function showToast(msg) {{
        $toast.textContent = msg;
        $toast.classList.add("show");
        if (toastTimer) clearTimeout(toastTimer);
        toastTimer = setTimeout(function () {{ $toast.classList.remove("show"); }}, 2200);
      }}

      function copyText(text, okMsg) {{
        if (navigator.clipboard && navigator.clipboard.writeText) {{
          navigator.clipboard.writeText(text).then(function () {{
            showToast(okMsg || "已复制到剪贴板");
          }}).catch(function () {{
            fallbackCopy(text, okMsg);
          }});
        }} else {{
          fallbackCopy(text, okMsg);
        }}
      }}

      function fallbackCopy(text, okMsg) {{
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        try {{
          document.execCommand("copy");
          showToast(okMsg || "已复制到剪贴板");
        }} catch (e) {{
          showToast("复制失败，请手动复制链接");
        }}
        document.body.removeChild(ta);
      }}

      function getBookmarks() {{
        try {{
          const raw = localStorage.getItem(BOOKMARK_KEY);
          const parsed = raw ? JSON.parse(raw) : [];
          return Array.isArray(parsed) ? parsed : [];
        }} catch (e) {{
          return [];
        }}
      }}

      function saveBookmarks(list) {{
        try {{
          localStorage.setItem(BOOKMARK_KEY, JSON.stringify(list));
        }} catch (e) {{}}
        updateBookmarkTabCount();
      }}

      function isBookmarked(uid) {{
        return getBookmarks().some(function (b) {{ return b.uid === uid; }});
      }}

      function toggleBookmark(paper) {{
        const list = getBookmarks();
        const idx = list.findIndex(function (b) {{ return b.uid === paper.uid; }});
        if (idx >= 0) {{
          list.splice(idx, 1);
          saveBookmarks(list);
          showToast("已从我的收藏移除");
        }} else {{
          list.unshift(Object.assign({{ saved_date: currentDigest.date }}, paper));
          saveBookmarks(list);
          showToast("⭐ 已加入我的收藏（保存在本机浏览器）");
        }}
        renderDigest();
      }}

      function updateBookmarkTabCount() {{
        $bookmarkTab.textContent = "⭐ 我的收藏 (" + getBookmarks().length + ")";
      }}

      function initTheme() {{
        const saved = localStorage.getItem("paper_radar_theme");
        if (saved === "dark" || (!saved && window.matchMedia("(prefers-color-scheme: dark)").matches)) {{
          document.documentElement.setAttribute("data-theme", "dark");
          $themeToggle.textContent = "☀️ 浅色";
        }}
        $themeToggle.addEventListener("click", function () {{
          const isDark = document.documentElement.getAttribute("data-theme") === "dark";
          if (isDark) {{
            document.documentElement.removeAttribute("data-theme");
            localStorage.setItem("paper_radar_theme", "light");
            $themeToggle.textContent = "🌙 深色";
          }} else {{
            document.documentElement.setAttribute("data-theme", "dark");
            localStorage.setItem("paper_radar_theme", "dark");
            $themeToggle.textContent = "☀️ 浅色";
          }}
        }});
      }}

      function populateDates(selectedDate) {{
        $dateSelect.innerHTML = "";
        const items = archiveList.length ? archiveList : [{{ date: currentDigest.date, count: (currentDigest.papers || []).length, intro: currentDigest.editorial_intro || "" }}];
        items.forEach(function (entry) {{
          const opt = document.createElement("option");
          opt.value = entry.date;
          opt.textContent = entry.date + "（" + entry.count + " 篇）";
          if (entry.date === selectedDate) opt.selected = true;
          $dateSelect.appendChild(opt);
        }});

        $archiveGrid.innerHTML = items.map(function (entry) {{
          const isCur = entry.date === selectedDate ? " current" : "";
          return (
            '<button type="button" class="archive-card' + isCur + '" data-date="' + esc(entry.date) + '">' +
              '<div class="archive-card-date">' + esc(entry.date) + ' · ' + esc(entry.count) + ' 篇</div>' +
              '<div class="archive-card-intro">' + esc(entry.intro || "点击查看当日权威趣味文献精选") + '</div>' +
            '</button>'
          );
        }}).join("");

        $archiveGrid.querySelectorAll("[data-date]").forEach(function (btn) {{
          btn.addEventListener("click", function () {{
            const d = btn.getAttribute("data-date");
            $archivePanel.classList.remove("open");
            if (activeTrack === "bookmarks") {{
              activeTrack = "all";
              document.querySelectorAll(".tab").forEach(function (t) {{
                t.classList.toggle("active", t.getAttribute("data-track") === "all");
              }});
            }}
            loadDate(d);
          }});
        }});
      }}

      function buildPaperAnchorId(idx) {{
        return "paper-" + (idx + 1);
      }}

      function renderDigest() {{
        $dateKicker.textContent = "DAILY PAPER RADAR · " + (currentDigest.date || "");
        $siteTitle.textContent = currentDigest.site_title || "每日权威趣味文献雷达";
        $editorialIntro.textContent = currentDigest.editorial_intro || "";
        $heroMeta.innerHTML =
          "<span>🤖 解读引擎：" + esc(currentDigest.ai_provider_used || "-") + "</span>" +
          "<span>📚 本期精选：" + ((currentDigest.papers || []).length) + " 篇（当日抓取 " + (currentDigest.total_fetched || 0) + " 篇）</span>" +
          "<span>🕒 更新于：" + esc((currentDigest.generated_at || "").slice(0, 16).replace("T", " ")) + "</span>";

        const sourceList = activeTrack === "bookmarks" ? getBookmarks() : (currentDigest.papers || []).slice();
        let papers = sourceList.filter(function (p) {{
          if (activeTrack !== "all" && activeTrack !== "bookmarks" && p.track !== activeTrack) return false;
          if (!searchTerm) return true;
          const hay = [p.zh_title, p.title, p.venue, p.one_liner, p.summary, p.why_interesting, (p.tags || []).join(" ")].join(" ").toLowerCase();
          return hay.indexOf(searchTerm) !== -1;
        }});

        if (sortBy === "fun") {{
          papers.sort(function (a, b) {{ return (b.fun_score || 0) - (a.fun_score || 0); }});
        }} else if (sortBy === "authority") {{
          papers.sort(function (a, b) {{ return (b.authority_score || 0) - (a.authority_score || 0); }});
        }}

        if (!papers.length) {{
          $grid.innerHTML = activeTrack === "bookmarks"
            ? '<div class="empty">你的收藏夹还是空的，点击任意论文卡片下方的「⭐ 收藏」即可保存到本机浏览器随时回看。</div>'
            : '<div class="empty">当前筛选条件下暂无文献，请切换赛道或清空搜索词。</div>';
          return;
        }}

        $grid.innerHTML = papers.map(function (p, i) {{
          const primaryUrl = p.primary_read_url || p.url || p.pdf_url || "";
          const authors = (p.authors || []).slice(0, 4).join(", ") + ((p.authors || []).length > 4 ? " et al." : "");
          const tags = (p.tags || []).map(function (t) {{ return '<span class="tag">#' + esc(t) + '</span>'; }}).join("");
          const saved = isBookmarked(p.uid);
          const anchorId = buildPaperAnchorId(i);

          let actions = "";
          if (primaryUrl) {{
            actions += '<a class="btn btn-primary" href="' + esc(primaryUrl) + '" target="_blank" rel="noopener noreferrer">📖 直达原文</a>';
          }}
          if (p.pdf_url && p.pdf_url !== primaryUrl) {{
            actions += '<a class="btn btn-oa" href="' + esc(p.pdf_url) + '" target="_blank" rel="noopener noreferrer">📄 免费全文 / PDF</a>';
          }}
          if (p.code_url) {{
            actions += '<a class="btn btn-code" href="' + esc(p.code_url) + '" target="_blank" rel="noopener noreferrer">💻 代码 / 项目</a>';
          }}
          actions += '<button class="btn btn-soft btn-star' + (saved ? ' saved' : '') + '" type="button" data-star-idx="' + i + '">' + (saved ? '★ 已收藏' : '☆ 收藏') + '</button>';
          actions += '<button class="btn btn-soft" type="button" data-share-idx="' + i + '">📤 分享给朋友</button>';

          return (
            '<article class="card" id="' + anchorId + '">' +
              '<div class="card-head">' +
                '<div class="badge-group">' +
                  '<span class="track-badge track-' + esc(p.track) + '">' + esc(p.track_label) + '</span>' +
                  '<span class="venue">' + esc(p.venue) + ' · ' + esc(p.published_date) + '</span>' +
                '</div>' +
                '<div class="scores">' +
                  '<span class="score-pill">趣味 ' + esc(p.fun_score) + '/10</span>' +
                  '<span class="score-pill">权威 ' + esc(p.authority_score) + '/10</span>' +
                  (p.upvotes ? '<span class="score-pill">🔥 ' + esc(p.upvotes) + '</span>' : '') +
                '</div>' +
              '</div>' +
              '<h2 class="zh-title">' +
                (primaryUrl ? '<a href="' + esc(primaryUrl) + '" target="_blank" rel="noopener noreferrer">' : '') +
                (i + 1) + '. ' + esc(p.zh_title) +
                (primaryUrl ? '</a>' : '') +
              '</h2>' +
              '<div class="en-title">' + esc(p.title) + (authors ? ' — ' + esc(authors) : '') + '</div>' +
              '<div class="one-liner">💡 <strong>一句话亮点：</strong>' + esc(p.one_liner) + '</div>' +
              '<p class="section-text"><strong>📝 核心概括：</strong>' + esc(p.summary) + '</p>' +
              '<p class="section-text"><strong>✨ 为什么有意思：</strong>' + esc(p.why_interesting) + '</p>' +
              '<div class="tags">' + tags + '</div>' +
              '<div class="card-actions">' + actions + '</div>' +
            '</article>'
          );
        }}).join("");

        $grid.querySelectorAll("[data-star-idx]").forEach(function (btn) {{
          btn.addEventListener("click", function () {{
            const idx = Number(btn.getAttribute("data-star-idx"));
            if (papers[idx]) toggleBookmark(papers[idx]);
          }});
        }});

        $grid.querySelectorAll("[data-share-idx]").forEach(function (btn) {{
          btn.addEventListener("click", function () {{
            const idx = Number(btn.getAttribute("data-share-idx"));
            const p = papers[idx];
            if (!p) return;
            const shareUrl = window.location.href.split("#")[0] + "#" + buildPaperAnchorId(idx);
            const paperLink = p.primary_read_url || p.url || p.pdf_url || "";
            const shareText =
              "📚【" + p.track_label + " · " + p.venue + "】" + p.zh_title + "\\n" +
              "💡 " + p.one_liner + "\\n" +
              (paperLink ? "📖 原文直达：" + paperLink + "\\n" : "") +
              "🌐 更多每日权威趣味文献：" + shareUrl;
            copyText(shareText, "✅ 已复制分享文案，可直接粘贴发给朋友！");
          }});
        }});
      }}

      async function loadDate(dateStr) {{
        if (!dateStr || dateStr === currentDigest.date) return;
        try {{
          const resp = await fetch("./data/" + encodeURIComponent(dateStr) + ".json");
          if (resp.ok) {{
            currentDigest = await resp.json();
            populateDates(currentDigest.date);
            renderDigest();
            const url = new URL(window.location.href);
            url.searchParams.set("date", currentDigest.date);
            window.history.replaceState(null, "", url.toString());
          }}
        }} catch (e) {{
          console.warn("加载历史日期失败（本地 file:// 模式仅展示最新一期）:", e);
        }}
      }}

      document.getElementById("trackTabs").addEventListener("click", function (ev) {{
        const btn = ev.target.closest(".tab");
        if (!btn) return;
        document.querySelectorAll(".tab").forEach(function (t) {{ t.classList.remove("active"); }});
        btn.classList.add("active");
        activeTrack = btn.getAttribute("data-track") || "all";
        renderDigest();
      }});

      $searchInput.addEventListener("input", function () {{
        searchTerm = ($searchInput.value || "").trim().toLowerCase();
        renderDigest();
      }});

      $sortSelect.addEventListener("change", function () {{
        sortBy = $sortSelect.value || "default";
        renderDigest();
      }});

      $dateSelect.addEventListener("change", function () {{
        loadDate($dateSelect.value);
      }});

      document.getElementById("archiveToggle").addEventListener("click", function () {{
        $archivePanel.classList.toggle("open");
      }});

      document.getElementById("archiveClose").addEventListener("click", function () {{
        $archivePanel.classList.remove("open");
      }});

      document.getElementById("shareSiteBtn").addEventListener("click", function () {{
        const url = window.location.href.split("#")[0];
        const text = "📚 推荐一个每天自动更新的权威趣味文献站【" + (currentDigest.site_title || "每日权威趣味文献雷达") + "】\\n每天精选 Nature/Science/Cell/AI/医学/跨学科有意思的新研究：\\n" + url;
        copyText(text, "✅ 已复制网站分享链接！");
      }});

      initTheme();
      updateBookmarkTabCount();
      populateDates(currentDigest.date);
      renderDigest();

      const paramDate = new URLSearchParams(window.location.search).get("date");
      if (paramDate && paramDate !== currentDigest.date) {{
        loadDate(paramDate);
      }}
    }})();
  </script>
</body>
</html>
"""


def write_all_outputs(digest: DailyDigest, root_dir: Path) -> dict[str, Path]:
    """将今日文献产物写入 data/、archive/ 与 docs/（GitHub Pages 站点目录）。"""
    data_digests_dir = root_dir / "data" / "digests"
    archive_dir = root_dir / "archive"
    docs_dir = root_dir / "docs"
    docs_data_dir = docs_dir / "data"

    for d in (data_digests_dir, archive_dir, docs_dir, docs_data_dir):
        d.mkdir(parents=True, exist_ok=True)

    digest_json_str = json.dumps(digest.to_dict(), ensure_ascii=False, indent=2)
    digest_data_path = data_digests_dir / f"{digest.date}.json"
    digest_data_path.write_text(digest_json_str, encoding="utf-8")

    docs_day_json = docs_data_dir / f"{digest.date}.json"
    docs_day_json.write_text(digest_json_str, encoding="utf-8")
    (docs_dir / "latest.json").write_text(digest_json_str, encoding="utf-8")

    # 扫描历史日期，生成 docs/data/index.json（供网页端日期切换）
    archive_index: list[dict[str, Any]] = []
    for json_file in sorted(docs_data_dir.glob("????-??-??.json"), reverse=True):
        try:
            item = json.loads(json_file.read_text(encoding="utf-8"))
            archive_index.append(
                {
                    "date": item.get("date", json_file.stem),
                    "count": len(item.get("papers") or []),
                    "intro": str(item.get("editorial_intro") or "")[:100],
                }
            )
        except Exception:
            continue

    index_path = docs_data_dir / "index.json"
    index_path.write_text(json.dumps(archive_index, ensure_ascii=False, indent=2), encoding="utf-8")

    md_path = archive_dir / f"{digest.date}.md"
    md_path.write_text(render_markdown(digest), encoding="utf-8")

    html_path = docs_dir / "index.html"
    html_path.write_text(render_static_website_html(digest, archive_index), encoding="utf-8")

    rss_path = docs_dir / "rss.xml"
    rss_path.write_text(render_rss_xml(digest), encoding="utf-8")

    nojekyll_path = docs_dir / ".nojekyll"
    if not nojekyll_path.exists():
        nojekyll_path.write_text("", encoding="utf-8")

    return {
        "json": digest_data_path,
        "markdown": md_path,
        "html": html_path,
        "rss": rss_path,
        "index": index_path,
    }
