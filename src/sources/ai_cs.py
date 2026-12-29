"""赛道 2：人工智能与计算机前沿（Hugging Face Daily Papers + arXiv）抓取器。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from typing import Any
import xml.etree.ElementTree as ET

from src.http_client import http_get_json, http_get_text, strip_markup
from src.models import Paper, compute_paper_uid, is_noise_title, normalize_arxiv_id

logger = logging.getLogger(__name__)

HF_DAILY_PAPERS_URL = "https://huggingface.co/api/daily_papers"
ARXIV_API_URL = "https://export.arxiv.org/api/query"
ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


def _fetch_hf_daily_papers(limit: int, track_label: str) -> list[Paper]:
    """抓取 Hugging Face Daily Papers（社区高赞 AI 前沿论文，常带代码和项目主页）。"""
    items = http_get_json(HF_DAILY_PAPERS_URL, params={"limit": limit}, timeout=25.0)
    if not isinstance(items, list):
        return []

    papers: list[Paper] = []
    for entry in items:
        paper_obj = entry.get("paper") if isinstance(entry.get("paper"), dict) else entry
        title = strip_markup(paper_obj.get("title") or entry.get("title") or "")
        if is_noise_title(title):
            continue

        arxiv_id = normalize_arxiv_id(paper_obj.get("id") or "")
        abstract = strip_markup(paper_obj.get("summary") or entry.get("summary") or "")
        ai_summary = strip_markup(paper_obj.get("ai_summary") or "")
        if ai_summary and len(abstract) < 120:
            abstract = f"{abstract} {ai_summary}".strip()

        raw_authors = paper_obj.get("authors") or []
        authors: list[str] = []
        for a in raw_authors[:6]:
            if isinstance(a, dict) and a.get("name"):
                authors.append(str(a["name"]).strip())
            elif isinstance(a, str) and a.strip():
                authors.append(a.strip())

        pub_raw = str(paper_obj.get("publishedAt") or entry.get("publishedAt") or "")
        pub_date = pub_raw[:10] if len(pub_raw) >= 10 else datetime.now(timezone.utc).strftime("%Y-%m-%d")

        upvotes = int(paper_obj.get("upvotes") or entry.get("upvotes") or 0)
        github_repo = str(paper_obj.get("githubRepo") or "").strip()
        project_page = str(paper_obj.get("projectPage") or "").strip()
        code_url = github_repo or project_page

        url = f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else f"https://huggingface.co/papers/{paper_obj.get('id', '')}"
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf" if arxiv_id else ""
        org = ""
        if isinstance(paper_obj.get("organization"), dict):
            org = str(paper_obj["organization"].get("fullname") or paper_obj["organization"].get("name") or "").strip()

        venue = f"Hugging Face Daily Papers · {org}" if org else "Hugging Face Daily Papers (arXiv)"
        authority_weight = 9 if upvotes >= 30 else 8

        papers.append(
            Paper(
                uid=compute_paper_uid(arxiv_id=arxiv_id, title=title),
                title=title,
                track="ai_cs",
                track_label=track_label,
                venue=venue,
                published_date=pub_date,
                authors=authors,
                abstract=abstract,
                url=url,
                pdf_url=pdf_url,
                code_url=code_url,
                arxiv_id=arxiv_id,
                source="hf_daily",
                topic_hint="AI 社区热门",
                authority_weight=authority_weight,
                upvotes=upvotes,
            )
        )

    return papers


def _fetch_arxiv_papers(
    categories: list[str],
    max_results: int,
    lookback_days: int,
    track_label: str,
) -> list[Paper]:
    """抓取 arXiv 指定计算机学科最新论文。"""
    if not categories:
        return []
    cat_query = " OR ".join(f"cat:{c}" for c in categories)
    xml_text = http_get_text(
        ARXIV_API_URL,
        params={
            "search_query": f"({cat_query})",
            "sortBy": "submittedDate",
            "sortOrder": "descending",
            "start": 0,
            "max_results": max_results,
        },
        timeout=30.0,
    )
    root = ET.fromstring(xml_text)
    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    papers: list[Paper] = []

    for entry in root.findall("atom:entry", ATOM_NS):
        title = strip_markup(entry.findtext("atom:title", "", ATOM_NS))
        if is_noise_title(title):
            continue

        raw_id = entry.findtext("atom:id", "", ATOM_NS)
        arxiv_id = normalize_arxiv_id(raw_id)
        abstract = strip_markup(entry.findtext("atom:summary", "", ATOM_NS))
        pub_raw = entry.findtext("atom:published", "", ATOM_NS)
        pub_date = pub_raw[:10] if len(pub_raw) >= 10 else datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if pub_date < cutoff_date:
            continue

        authors = [
            strip_markup(a.findtext("atom:name", "", ATOM_NS))
            for a in entry.findall("atom:author", ATOM_NS)[:6]
            if a.findtext("atom:name", "", ATOM_NS)
        ]
        primary_cat_el = entry.find("arxiv:primary_category", ATOM_NS)
        primary_cat = primary_cat_el.attrib.get("term", "cs.AI") if primary_cat_el is not None else "cs.AI"

        url = f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else raw_id.strip()
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf" if arxiv_id else ""

        papers.append(
            Paper(
                uid=compute_paper_uid(arxiv_id=arxiv_id, title=title),
                title=title,
                track="ai_cs",
                track_label=track_label,
                venue=f"arXiv ({primary_cat})",
                published_date=pub_date,
                authors=authors,
                abstract=abstract,
                url=url,
                pdf_url=pdf_url,
                arxiv_id=arxiv_id,
                source="arxiv",
                topic_hint=primary_cat,
                authority_weight=7,
            )
        )

    return papers


def fetch_ai_cs_papers(cfg: dict[str, Any]) -> list[Paper]:
    """合并抓取 Hugging Face Daily Papers 与 arXiv 前沿论文。"""
    track_label = str(cfg.get("label", "AI 与计算机"))
    by_uid: dict[str, Paper] = {}

    if cfg.get("hf_enabled", True):
        try:
            hf_papers = _fetch_hf_daily_papers(int(cfg.get("hf_limit", 25)), track_label)
            for p in hf_papers:
                by_uid[p.uid] = p
        except Exception as exc:
            logger.warning("Hugging Face Daily Papers 抓取失败: %s", exc)

    if cfg.get("arxiv_enabled", True):
        try:
            arxiv_papers = _fetch_arxiv_papers(
                list(cfg.get("arxiv_categories", ["cs.AI", "cs.LG", "cs.CL"])),
                int(cfg.get("arxiv_max_results", 20)),
                int(cfg.get("lookback_days", 7)),
                track_label,
            )
            for p in arxiv_papers:
                if p.uid not in by_uid:
                    by_uid[p.uid] = p
        except Exception as exc:
            logger.warning("arXiv 抓取失败: %s", exc)

    papers = list(by_uid.values())
    papers.sort(key=lambda p: (p.upvotes, p.authority_weight, p.published_date), reverse=True)
    return papers
