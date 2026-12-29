"""赛道 4：自定义学科与趣味关键词抓取器（OpenAlex 主源 + Europe PMC / Crossref 自动回退）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import os
from typing import Any

from src.http_client import http_get_json, reconstruct_openalex_abstract, strip_markup
from src.models import Paper, compute_paper_uid, is_noise_title, normalize_doi

logger = logging.getLogger(__name__)

OPENALEX_WORKS_URL = "https://api.openalex.org/works"
EUROPE_PMC_SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
CROSSREF_WORKS_URL = "https://api.crossref.org/works"


def _fetch_topic_via_openalex(
    topic_name: str,
    keywords: list[str],
    *,
    since_date: str,
    limit: int,
    track_label: str,
) -> list[Paper]:
    """通过 OpenAlex 搜索高质量、带摘要的最新跨学科文献。"""
    query_str = " OR ".join(f'"{kw}"' if " " in kw else kw for kw in keywords[:6])
    params: dict[str, Any] = {
        "search": query_str,
        "filter": f"from_publication_date:{since_date},has_abstract:true,type:article",
        "sort": "relevance_score:desc",
        "per-page": min(max(limit * 2, 10), 25),
        "select": "id,doi,title,publication_date,primary_location,best_oa_location,open_access,authorships,abstract_inverted_index,cited_by_count",
    }
    api_key = os.environ.get("OPENALEX_API_KEY", "").strip()
    if api_key:
        params["api_key"] = api_key

    data = http_get_json(OPENALEX_WORKS_URL, params=params, timeout=25.0, retries=1)
    results = data.get("results") or []
    papers: list[Paper] = []

    for work in results:
        title = strip_markup(work.get("title") or "")
        if is_noise_title(title):
            continue

        abstract = reconstruct_openalex_abstract(work.get("abstract_inverted_index"))
        if len(abstract) < 80:
            continue

        doi = normalize_doi(work.get("doi"))
        primary_loc = work.get("primary_location") or {}
        source_obj = primary_loc.get("source") or {}
        venue = strip_markup(source_obj.get("display_name") or "") or f"学术期刊 · {topic_name}"

        best_oa = work.get("best_oa_location") or {}
        oa_url = str(
            best_oa.get("pdf_url")
            or (work.get("open_access") or {}).get("oa_url")
            or ""
        ).strip()
        landing = str(primary_loc.get("landing_page_url") or "").strip()
        url = (f"https://doi.org/{doi}" if doi else "") or landing or oa_url

        authors: list[str] = []
        for auth in (work.get("authorships") or [])[:6]:
            name = str((auth.get("author") or {}).get("display_name") or "").strip()
            if name:
                authors.append(name)

        pub_date = str(work.get("publication_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"))[:10]
        is_core_source = bool(source_obj.get("is_in_doaj") or source_obj.get("issn_l"))

        papers.append(
            Paper(
                uid=compute_paper_uid(doi=doi, title=title),
                title=title,
                track="custom_topics",
                track_label=track_label,
                venue=venue,
                published_date=pub_date,
                authors=authors,
                abstract=abstract,
                url=url,
                pdf_url=oa_url,
                doi=doi,
                source="openalex",
                topic_hint=topic_name,
                authority_weight=8 if is_core_source else 7,
                cited_by_count=int(work.get("cited_by_count") or 0),
            )
        )
        if len(papers) >= limit:
            break

    return papers


def _fetch_topic_via_epmc_fallback(
    topic_name: str,
    keywords: list[str],
    *,
    since_date: str,
    limit: int,
    track_label: str,
) -> list[Paper]:
    """当 OpenAlex 匿名额度受限时，自动回退至 Europe PMC 免费检索接口。"""
    kw_expr = " OR ".join(f'TITLE_ABS:"{kw}"' for kw in keywords[:4])
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    query = f"({kw_expr}) AND FIRST_PDATE:[{since_date} TO {today}] AND HAS_ABSTRACT:Y"
    data = http_get_json(
        EUROPE_PMC_SEARCH_URL,
        params={"query": query, "format": "json", "resultType": "core", "pageSize": limit * 2},
        timeout=25.0,
        retries=1,
    )
    results = data.get("resultList", {}).get("result", [])
    papers: list[Paper] = []

    for rec in results:
        title = strip_markup(rec.get("title") or "")
        if is_noise_title(title):
            continue
        abstract = strip_markup(rec.get("abstractText") or "")
        if len(abstract) < 80:
            continue

        doi = normalize_doi(rec.get("doi"))
        pmid = str(rec.get("pmid") or "").strip()
        pmcid = str(rec.get("pmcid") or "").strip()
        venue = strip_markup((rec.get("journalInfo") or {}).get("journal", {}).get("title") or "Europe PMC")
        pub_date = str(rec.get("firstPublicationDate") or today)[:10]

        authors = [
            strip_markup(a.get("fullName") or "")
            for a in ((rec.get("authorList") or {}).get("author") or [])[:6]
            if a.get("fullName")
        ]
        url = f"https://doi.org/{doi}" if doi else (f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "")
        pdf_url = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/" if pmcid else ""

        papers.append(
            Paper(
                uid=compute_paper_uid(doi=doi, pmid=pmid, title=title),
                title=title,
                track="custom_topics",
                track_label=track_label,
                venue=venue,
                published_date=pub_date,
                authors=authors,
                abstract=abstract,
                url=url,
                pdf_url=pdf_url,
                doi=doi,
                pmid=pmid,
                source="epmc",
                topic_hint=topic_name,
                authority_weight=7,
            )
        )
        if len(papers) >= limit:
            break

    return papers


def _fetch_topic_via_crossref_fallback(
    topic_name: str,
    keywords: list[str],
    *,
    since_date: str,
    limit: int,
    track_label: str,
) -> list[Paper]:
    """二级兜底：通过 Crossref 免费关键词检索获取带摘要的期刊论文。"""
    query_str = " ".join(keywords[:4])
    data = http_get_json(
        CROSSREF_WORKS_URL,
        params={
            "query": query_str,
            "filter": f"from-pub-date:{since_date},has-abstract:true,type:journal-article",
            "rows": limit * 2,
            "sort": "relevance",
        },
        timeout=25.0,
        retries=1,
    )
    items = data.get("message", {}).get("items", [])
    papers: list[Paper] = []

    for item in items:
        titles = item.get("title") or []
        title = strip_markup(titles[0]) if titles else ""
        if is_noise_title(title):
            continue
        abstract = strip_markup(item.get("abstract") or "")
        if len(abstract) < 80:
            continue
        doi = normalize_doi(item.get("DOI"))
        venue_list = item.get("container-title") or []
        venue = strip_markup(venue_list[0]) if venue_list else topic_name
        authors = [
            f"{a.get('given', '')} {a.get('family', '')}".strip()
            for a in (item.get("author") or [])[:6]
            if a.get("family") or a.get("given")
        ]
        url = f"https://doi.org/{doi}" if doi else str(item.get("URL") or "").strip()

        papers.append(
            Paper(
                uid=compute_paper_uid(doi=doi, title=title),
                title=title,
                track="custom_topics",
                track_label=track_label,
                venue=venue,
                published_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                authors=authors,
                abstract=abstract,
                url=url,
                doi=doi,
                source="crossref_topic",
                topic_hint=topic_name,
                authority_weight=7,
            )
        )
        if len(papers) >= limit:
            break

    return papers


def fetch_custom_topic_papers(cfg: dict[str, Any]) -> list[Paper]:
    """抓取自定义学科与趣味主题的权威文献。"""
    track_label = str(cfg.get("label", "跨学科探索"))
    lookback_days = int(cfg.get("lookback_days", 21))
    max_per_topic = int(cfg.get("max_per_topic", 8))
    topics = cfg.get("topics", [])
    since_date = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%d")

    all_papers: list[Paper] = []
    for topic in topics:
        name = str(topic.get("name", "自定义主题")).strip()
        keywords = [str(k).strip() for k in (topic.get("keywords") or []) if str(k).strip()]
        if not keywords:
            continue

        fetched: list[Paper] = []
        try:
            fetched = _fetch_topic_via_openalex(
                name,
                keywords,
                since_date=since_date,
                limit=max_per_topic,
                track_label=track_label,
            )
        except Exception as exc:
            logger.info("主题 [%s] OpenAlex 请求受限或失败，切换兜底源: %s", name, exc)

        if not fetched:
            try:
                fetched = _fetch_topic_via_epmc_fallback(
                    name,
                    keywords,
                    since_date=since_date,
                    limit=max_per_topic,
                    track_label=track_label,
                )
            except Exception as exc:
                logger.debug("主题 [%s] Europe PMC 兜底失败: %s", name, exc)

        if not fetched:
            try:
                fetched = _fetch_topic_via_crossref_fallback(
                    name,
                    keywords,
                    since_date=since_date,
                    limit=max_per_topic,
                    track_label=track_label,
                )
            except Exception as exc:
                logger.debug("主题 [%s] Crossref 兜底失败: %s", name, exc)

        all_papers.extend(fetched)

    return all_papers
