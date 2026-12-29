"""赛道 3：生命科学与医学顶级期刊抓取器（PubMed E-utilities 官方免费接口）。"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import os
from typing import Any
import xml.etree.ElementTree as ET

from src.http_client import http_get_json, http_get_text, strip_markup
from src.models import Paper, compute_paper_uid, is_noise_title, normalize_doi

logger = logging.getLogger(__name__)

PUBMED_ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
PUBMED_EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
BIORXIV_API_BASE = "https://api.biorxiv.org/details"

MONTH_MAP = {
    "jan": "01", "feb": "02", "mar": "03", "apr": "04",
    "may": "05", "jun": "06", "jul": "07", "aug": "08",
    "sep": "09", "oct": "10", "nov": "11", "dec": "12",
}


def _extract_pubmed_date(article: ET.Element) -> str:
    pub_date = article.find(".//JournalIssue/PubDate")
    if pub_date is not None:
        year = (pub_date.findtext("Year") or "").strip()
        month_raw = (pub_date.findtext("Month") or "01").strip()
        day = (pub_date.findtext("Day") or "01").strip()
        if year.isdigit():
            month = MONTH_MAP.get(month_raw[:3].lower(), month_raw.zfill(2) if month_raw.isdigit() else "01")
            day_str = day.zfill(2) if day.isdigit() else "01"
            return f"{year}-{month}-{day_str}"
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def fetch_life_med_papers(cfg: dict[str, Any]) -> list[Paper]:
    """通过 PubMed E-utilities 抓取生命科学与医学顶级期刊最新有摘要的论文。"""
    track_label = str(cfg.get("label", "生命与医学"))
    lookback_days = int(cfg.get("lookback_days", 14))
    max_results = int(cfg.get("max_results", 22))
    journals = list(
        cfg.get(
            "journals",
            ["Nature", "Science", "Cell", "Lancet", "N Engl J Med", "JAMA", "BMJ", "Nat Med"],
        )
    )
    if not journals:
        return []

    journal_expr = " OR ".join(f'"{j}"[Journal]' for j in journals)
    term = f"({journal_expr}) AND hasabstract[text] NOT (Comment[PT] OR Letter[PT] OR Editorial[PT] OR News[PT] OR Published Erratum[PT])"

    ncbi_key = os.environ.get("NCBI_API_KEY", "").strip()
    search_params: dict[str, Any] = {
        "db": "pubmed",
        "term": term,
        "reldate": lookback_days,
        "datetype": "edat",
        "retmax": max_results,
        "sort": "pub date",
        "retmode": "json",
    }
    if ncbi_key:
        search_params["api_key"] = ncbi_key

    search_data = http_get_json(PUBMED_ESEARCH_URL, params=search_params, timeout=25.0)
    id_list = search_data.get("esearchresult", {}).get("idlist", [])
    if not id_list:
        return []

    fetch_params: dict[str, Any] = {
        "db": "pubmed",
        "id": ",".join(id_list),
        "retmode": "xml",
    }
    if ncbi_key:
        fetch_params["api_key"] = ncbi_key

    xml_text = http_get_text(PUBMED_EFETCH_URL, params=fetch_params, timeout=30.0)
    root = ET.fromstring(xml_text)
    papers: list[Paper] = []

    for pm_article in root.findall(".//PubmedArticle"):
        pmid = (pm_article.findtext(".//MedlineCitation/PMID") or "").strip()
        article = pm_article.find(".//Article")
        if article is None:
            continue

        title_el = article.find("ArticleTitle")
        title = strip_markup("".join(title_el.itertext())) if title_el is not None else ""
        if is_noise_title(title):
            continue

        abstract_parts: list[str] = []
        for ab_el in article.findall(".//Abstract/AbstractText"):
            label = ab_el.attrib.get("Label", "").strip()
            body = strip_markup("".join(ab_el.itertext()))
            if body:
                abstract_parts.append(f"{label}: {body}" if label else body)
        abstract = " ".join(abstract_parts).strip()
        if len(abstract) < 60:
            continue

        venue = strip_markup(
            article.findtext(".//Journal/Title")
            or article.findtext(".//Journal/ISOAbbreviation")
            or "PubMed"
        )
        pub_date = _extract_pubmed_date(article)

        authors: list[str] = []
        for author in article.findall(".//AuthorList/Author")[:6]:
            fore = (author.findtext("ForeName") or "").strip()
            last = (author.findtext("LastName") or "").strip()
            collective = (author.findtext("CollectiveName") or "").strip()
            full = f"{fore} {last}".strip() or collective
            if full:
                authors.append(full)

        doi = ""
        pmcid = ""
        for aid in pm_article.findall(".//PubmedData/ArticleIdList/ArticleId"):
            id_type = aid.attrib.get("IdType", "").lower()
            if id_type == "doi" and aid.text:
                doi = normalize_doi(aid.text)
            elif id_type == "pmc" and aid.text:
                pmcid = aid.text.strip()

        # PubMed 详情页免费展示完整摘要，若有 PMC 则额外附上免费全文直达链接
        url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else (f"https://doi.org/{doi}" if doi else "")
        pdf_url = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/" if pmcid else ""

        top_tier = any(
            k in venue.lower()
            for k in ("nature", "science", "cell", "lancet", "new england journal", "jama")
        )

        papers.append(
            Paper(
                uid=compute_paper_uid(doi=doi, pmid=pmid, title=title),
                title=title,
                track="life_med",
                track_label=track_label,
                venue=venue,
                published_date=pub_date,
                authors=authors,
                abstract=abstract,
                url=url,
                pdf_url=pdf_url,
                doi=doi,
                pmid=pmid,
                source="pubmed",
                topic_hint="生物医学顶刊",
                authority_weight=10 if top_tier else 9,
            )
        )

    # 额外抓取 bioRxiv / medRxiv 权威预印本（自带完整摘要与免费 PDF）
    rxiv_days = int(cfg.get("rxiv_lookback_days", 7))
    rxiv_max = int(cfg.get("rxiv_max_per_server", 10))
    if cfg.get("biorxiv_enabled", False):
        cats = list(cfg.get("biorxiv_categories", ["animal_behavior_and_cognition", "neuroscience"]))
        try:
            papers.extend(_fetch_rxiv_papers("biorxiv", cats, rxiv_days, rxiv_max, track_label))
        except Exception as exc:
            logger.debug("bioRxiv 抓取失败: %s", exc)

    if cfg.get("medrxiv_enabled", False):
        cats = list(cfg.get("medrxiv_categories", ["nutrition", "psychiatry_and_clinical_psychology", "public_and_global_health"]))
        try:
            papers.extend(_fetch_rxiv_papers("medrxiv", cats, rxiv_days, rxiv_max, track_label))
        except Exception as exc:
            logger.debug("medRxiv 抓取失败: %s", exc)

    return papers


def _fetch_rxiv_papers(
    server: str,
    categories: list[str],
    lookback_days: int,
    max_items: int,
    track_label: str,
) -> list[Paper]:
    """从 bioRxiv / medRxiv 官方免费 JSON 接口抓取贴近生活与健康的最新预印本。"""
    url = f"{BIORXIV_API_BASE}/{server}/{lookback_days}d/0/json"
    data = http_get_json(url, timeout=25.0, retries=1)
    collection = data.get("collection") or []
    allowed = {c.strip().lower().replace("_", " ") for c in categories if c.strip()}

    papers: list[Paper] = []
    seen_dois: set[str] = set()
    for rec in reversed(collection):
        cat_raw = str(rec.get("category") or "").strip()
        cat_norm = cat_raw.lower().replace("_", " ")
        if allowed and cat_norm not in allowed:
            continue

        title = strip_markup(rec.get("title") or "")
        if is_noise_title(title):
            continue
        abstract = strip_markup(rec.get("abstract") or "")
        if len(abstract) < 80:
            continue

        doi = normalize_doi(rec.get("doi"))
        if not doi or doi in seen_dois:
            continue
        seen_dois.add(doi)

        version = str(rec.get("version") or "1").strip()
        domain = "www.medrxiv.org" if server == "medrxiv" else "www.biorxiv.org"
        article_url = f"https://{domain}/content/{doi}v{version}"
        pdf_url = f"{article_url}.full.pdf"

        raw_authors = str(rec.get("authors") or "")
        authors = [a.strip() for a in raw_authors.split(";") if a.strip()][:6]
        pub_date = str(rec.get("date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"))[:10]
        label_name = "medRxiv" if server == "medrxiv" else "bioRxiv"

        papers.append(
            Paper(
                uid=compute_paper_uid(doi=doi, title=title),
                title=title,
                track="life_med",
                track_label=track_label,
                venue=f"{label_name} ({cat_raw})" if cat_raw else label_name,
                published_date=pub_date,
                authors=authors,
                abstract=abstract,
                url=article_url,
                pdf_url=pdf_url,
                doi=doi,
                source=server,
                topic_hint=cat_raw or label_name,
                authority_weight=8,
            )
        )
        if len(papers) >= max_items:
            break

    return papers
