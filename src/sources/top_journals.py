"""赛道 1：综合顶级期刊（Nature / Science / Cell / PNAS 等）抓取器。

结合 Crossref REST API、官方 RSS 订阅与 OpenAlex/Europe PMC 单篇摘要/OA 补全。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import logging
import re
from typing import Any
import urllib.parse
import xml.etree.ElementTree as ET

from src.http_client import (
    http_get_json,
    http_get_text,
    reconstruct_openalex_abstract,
    strip_markup,
)
from src.models import (
    Paper,
    compute_paper_uid,
    is_noise_title,
    normalize_doi,
    normalize_title_key,
)

logger = logging.getLogger(__name__)

CROSSREF_WORKS_URL = "https://api.crossref.org/works"
OPENALEX_SINGLE_WORK_URL = "https://api.openalex.org/works/"
EUROPE_PMC_SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _parse_crossref_date(item: dict[str, Any]) -> str:
    for field in ("published-online", "published-print", "published", "issued", "created"):
        part = item.get(field, {}).get("date-parts")
        if part and isinstance(part, list) and part[0]:
            nums = part[0]
            year = int(nums[0])
            month = int(nums[1]) if len(nums) > 1 else 1
            day = int(nums[2]) if len(nums) > 2 else 1
            return f"{year:04d}-{month:02d}-{day:02d}"
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _parse_rss_date(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")
    iso_match = re.match(r"(\d{4}-\d{2}-\d{2})", text)
    if iso_match:
        return iso_match.group(1)
    try:
        dt = parsedate_to_datetime(text)
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _fetch_crossref_journal(
    journal: dict[str, Any],
    *,
    since_date: str,
    max_items: int,
    track_label: str,
) -> list[Paper]:
    issn = str(journal.get("issn", "")).strip()
    journal_name = str(journal.get("name", "Top Journal")).strip()
    weight = int(journal.get("authority_weight", 9))
    if not issn:
        return []

    params = {
        "filter": f"issn:{issn},from-pub-date:{since_date},type:journal-article",
        "sort": "published",
        "order": "desc",
        "rows": min(max(max_items * 2, 12), 40),
        "select": "DOI,title,author,abstract,published-online,published-print,issued,URL,container-title,is-referenced-by-count",
    }
    data = http_get_json(CROSSREF_WORKS_URL, params=params, timeout=25.0)
    items = data.get("message", {}).get("items", [])
    papers: list[Paper] = []

    for item in items:
        titles = item.get("title") or []
        title = strip_markup(titles[0]) if titles else ""
        if is_noise_title(title):
            continue

        doi = normalize_doi(item.get("DOI"))
        abstract = strip_markup(item.get("abstract"))
        authors: list[str] = []
        for author in (item.get("author") or [])[:6]:
            given = str(author.get("given", "")).strip()
            family = str(author.get("family", "")).strip()
            full = f"{given} {family}".strip()
            if full:
                authors.append(full)

        url = f"https://doi.org/{doi}" if doi else str(item.get("URL", "")).strip()
        venue_list = item.get("container-title") or []
        venue = strip_markup(venue_list[0]) if venue_list else journal_name
        pub_date = _parse_crossref_date(item)

        papers.append(
            Paper(
                uid=compute_paper_uid(doi=doi, title=title),
                title=title,
                track="top_journals",
                track_label=track_label,
                venue=venue or journal_name,
                published_date=pub_date,
                authors=authors,
                abstract=abstract,
                url=url,
                doi=doi,
                source="crossref",
                authority_weight=weight,
                cited_by_count=int(item.get("is-referenced-by-count") or 0),
            )
        )
        if len(papers) >= max_items:
            break

    return papers


def _parse_rss_xml(
    xml_text: str,
    *,
    journal_name: str,
    weight: int,
    max_items: int,
    track_label: str,
) -> list[Paper]:
    """解析 RSS 2.0 / RDF RSS 1.0 (Nature) / Atom 订阅内容。"""
    root = ET.fromstring(xml_text)
    entries = [
        elem for elem in root.iter() if _local_tag(elem.tag) in ("item", "entry")
    ]
    papers: list[Paper] = []

    for entry in entries:
        title = ""
        link = ""
        abstract = ""
        pub_raw = ""
        doi = ""
        authors: list[str] = []

        for child in entry:
            tag = _local_tag(child.tag)
            text = (child.text or "").strip()
            if tag == "title" and not title:
                title = strip_markup(text)
            elif tag == "link" and not link:
                href = child.attrib.get("href", "").strip()
                link = href or text
            elif tag in ("description", "summary", "encoded") and len(strip_markup(text)) > len(abstract):
                abstract = strip_markup(text)
            elif tag in ("pubdate", "date", "published", "updated", "publicationdate") and not pub_raw:
                pub_raw = text
            elif tag in ("doi", "identifier") and not doi:
                if "10." in text:
                    m = re.search(r"(10\.\d{4,9}/[^\s\"<>]+)", text)
                    if m:
                        doi = normalize_doi(m.group(1))
            elif tag in ("creator", "author"):
                if text:
                    authors.append(strip_markup(text))
                else:
                    for sub in child:
                        if _local_tag(sub.tag) == "name" and sub.text:
                            authors.append(strip_markup(sub.text))

        if is_noise_title(title):
            continue

        if not doi and link:
            m = re.search(r"(10\.\d{4,9}/[^\s?#]+)", link)
            if m:
                doi = normalize_doi(m.group(1))

        final_url = link or (f"https://doi.org/{doi}" if doi else "")
        papers.append(
            Paper(
                uid=compute_paper_uid(doi=doi, title=title),
                title=title,
                track="top_journals",
                track_label=track_label,
                venue=journal_name,
                published_date=_parse_rss_date(pub_raw),
                authors=authors[:6],
                abstract=abstract[:2000],
                url=final_url,
                doi=doi,
                source="rss",
                authority_weight=weight,
            )
        )
        if len(papers) >= max_items:
            break

    return papers


def _enrich_paper_via_openalex_or_epmc(paper: Paper) -> None:
    """利用 OpenAlex 单篇查询（免费无限额）与 Europe PMC 补全缺失摘要和免费 OA 链接。"""
    if not paper.doi:
        return

    # 1) OpenAlex 单篇 DOI 查询（免费无日限额）
    try:
        encoded = urllib.parse.quote(f"https://doi.org/{paper.doi}", safe="")
        data = http_get_json(f"{OPENALEX_SINGLE_WORK_URL}{encoded}", timeout=15.0, retries=1)
        if not paper.abstract:
            reconstructed = reconstruct_openalex_abstract(data.get("abstract_inverted_index"))
            if reconstructed:
                paper.abstract = reconstructed
        best_oa = data.get("best_oa_location") or {}
        oa_pdf = best_oa.get("pdf_url") or (data.get("open_access") or {}).get("oa_url") or ""
        if oa_pdf and not paper.pdf_url:
            paper.pdf_url = str(oa_pdf).strip()
        landing = best_oa.get("landing_page_url") or ""
        if landing and not paper.url:
            paper.url = str(landing).strip()
        if not paper.cited_by_count and data.get("cited_by_count"):
            paper.cited_by_count = int(data["cited_by_count"])
    except Exception:
        pass

    if paper.abstract and paper.pdf_url:
        return

    # 2) Europe PMC 免费摘要与 PMC 全文补全
    try:
        epmc = http_get_json(
            EUROPE_PMC_SEARCH_URL,
            params={"query": f'DOI:"{paper.doi}"', "format": "json", "resultType": "core", "pageSize": 1},
            timeout=15.0,
            retries=1,
        )
        results = epmc.get("resultList", {}).get("result", [])
        if results:
            rec = results[0]
            if not paper.abstract and rec.get("abstractText"):
                paper.abstract = strip_markup(rec["abstractText"])
            pmcid = str(rec.get("pmcid", "")).strip()
            if pmcid and not paper.pdf_url:
                paper.pdf_url = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/"
            if rec.get("pmid") and not paper.pmid:
                paper.pmid = str(rec["pmid"]).strip()
    except Exception:
        pass


def fetch_top_journal_papers(cfg: dict[str, Any]) -> list[Paper]:
    """抓取综合顶级期刊最新论文。"""
    track_label = str(cfg.get("label", "综合顶刊"))
    lookback_days = int(cfg.get("lookback_days", 18))
    max_per_journal = int(cfg.get("max_items_per_journal", 10))
    enrich_enabled = bool(cfg.get("enrich_missing_abstract", True))
    max_enrich = int(cfg.get("max_enrich_requests", 16))
    journals = cfg.get("journals", [])

    since_date = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    by_key: dict[str, Paper] = {}

    for journal in journals:
        j_name = str(journal.get("name", "Top Journal"))
        weight = int(journal.get("authority_weight", 9))

        # 1. Crossref 抓取
        try:
            cr_papers = _fetch_crossref_journal(
                journal,
                since_date=since_date,
                max_items=max_per_journal,
                track_label=track_label,
            )
            for p in cr_papers:
                key = p.doi or normalize_title_key(p.title)
                if key not in by_key or len(p.abstract) > len(by_key[key].abstract):
                    by_key[key] = p
        except Exception as exc:
            logger.debug("Crossref 抓取 %s 失败: %s", j_name, exc)

        # 2. 官方 RSS 补充（通常更早出现且可能自带摘要）
        rss_url = str(journal.get("rss_url", "")).strip()
        if rss_url:
            try:
                xml_text = http_get_text(rss_url, timeout=20.0, retries=1)
                rss_papers = _parse_rss_xml(
                    xml_text,
                    journal_name=j_name,
                    weight=weight,
                    max_items=max_per_journal,
                    track_label=track_label,
                )
                for p in rss_papers:
                    key = p.doi or normalize_title_key(p.title)
                    existing = by_key.get(key)
                    if existing is None:
                        by_key[key] = p
                    else:
                        if len(p.abstract) > len(existing.abstract):
                            existing.abstract = p.abstract
                        if not existing.url and p.url:
                            existing.url = p.url
            except Exception as exc:
                logger.debug("RSS 抓取 %s 失败: %s", j_name, exc)

    papers = list(by_key.values())
    papers.sort(key=lambda p: (p.authority_weight, bool(p.abstract), p.published_date), reverse=True)

    # 对缺少摘要或缺少 OA 链接的高权重顶刊文章做适度补全
    if enrich_enabled:
        enriched_count = 0
        for p in papers:
            if enriched_count >= max_enrich:
                break
            if p.doi and (len(p.abstract) < 80 or not p.pdf_url):
                _enrich_paper_via_openalex_or_epmc(p)
                enriched_count += 1

    return papers
