"""核心数据结构与文献规范化工具。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import re
from typing import Any


@dataclass
class AIProviderConfig:
    """单个免费 AI 服务商配置。"""

    key: str
    name: str
    base_url: str
    model: str
    api_key: str


@dataclass
class Paper:
    """从权威数据源抓取的原始候选文献。"""

    uid: str
    title: str
    track: str  # top_journals | ai_cs | life_med | custom_topics
    track_label: str
    venue: str
    published_date: str  # YYYY-MM-DD
    authors: list[str] = field(default_factory=list)
    abstract: str = ""
    url: str = ""  # 原文直达链接（官网 / DOI / arXiv / PubMed）
    pdf_url: str = ""  # 免费开放获取全文 / PDF 链接（优先展示）
    code_url: str = ""  # GitHub / 项目主页链接（如有）
    doi: str = ""
    arxiv_id: str = ""
    pmid: str = ""
    source: str = ""  # 数据来源标识：crossref / rss / hf / arxiv / pubmed / openalex / epmc
    topic_hint: str = ""  # 自定义子主题或分类提示
    authority_weight: int = 7  # 1-10 先验权威权重
    upvotes: int = 0  # 社区热度（如 HF Daily Papers 点赞）
    cited_by_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CuratedPaper:
    """经免费 AI 筛选并完成中文深度概括后的每日精选文献。"""

    uid: str
    track: str
    track_label: str
    title: str
    zh_title: str
    venue: str
    published_date: str
    authors: list[str]
    one_liner: str
    summary: str
    why_interesting: str
    tags: list[str]
    fun_score: int
    authority_score: int
    url: str
    pdf_url: str = ""
    code_url: str = ""
    doi: str = ""
    arxiv_id: str = ""
    pmid: str = ""
    source: str = ""
    topic_hint: str = ""
    upvotes: int = 0
    abstract_snippet: str = ""

    @property
    def primary_read_url(self) -> str:
        """优先返回可直接阅读的链接（原文直达优先，缺省回退 PDF）。"""
        return self.url or self.pdf_url or (f"https://doi.org/{self.doi}" if self.doi else "")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["primary_read_url"] = self.primary_read_url
        return data


@dataclass
class DailyDigest:
    """单日文献雷达完整产物。"""

    date: str  # YYYY-MM-DD (北京时间)
    generated_at: str  # ISO 时间戳
    site_title: str
    site_subtitle: str
    site_url: str
    editorial_intro: str
    ai_provider_used: str
    total_fetched: int
    total_after_dedup: int
    papers: list[CuratedPaper]
    source_stats: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "generated_at": self.generated_at,
            "site_title": self.site_title,
            "site_subtitle": self.site_subtitle,
            "site_url": self.site_url,
            "editorial_intro": self.editorial_intro,
            "ai_provider_used": self.ai_provider_used,
            "total_fetched": self.total_fetched,
            "total_after_dedup": self.total_after_dedup,
            "source_stats": self.source_stats,
            "papers": [p.to_dict() for p in self.papers],
        }


def normalize_doi(doi: str | None) -> str:
    """将 DOI 规范为纯小写标识（去掉前缀 URL）。"""
    if not doi:
        return ""
    cleaned = doi.strip()
    cleaned = re.sub(r"^https?://(dx\.)?doi\.org/", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^doi:\s*", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip().lower()


def normalize_arxiv_id(raw: str | None) -> str:
    """将 arXiv 链接或 ID 规范化（去掉版本号 v1/v2）。"""
    if not raw:
        return ""
    text = raw.strip()
    match = re.search(r"(\d{4}\.\d{4,5})(?:v\d+)?", text)
    if match:
        return match.group(1)
    return ""


def normalize_title_key(title: str) -> str:
    """生成用于去重比对的标准化标题指纹。"""
    cleaned = re.sub(r"<[^>]+>", " ", title or "")
    cleaned = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", cleaned.lower())
    return cleaned


def compute_paper_uid(
    doi: str = "",
    arxiv_id: str = "",
    pmid: str = "",
    title: str = "",
) -> str:
    """根据 DOI / arXiv ID / PMID / 标题生成稳定的文献唯一 ID。"""
    ndoi = normalize_doi(doi)
    if ndoi:
        return f"doi:{ndoi}"
    narxiv = normalize_arxiv_id(arxiv_id)
    if narxiv:
        return f"arxiv:{narxiv}"
    if pmid and str(pmid).strip():
        return f"pmid:{str(pmid).strip()}"
    title_key = normalize_title_key(title)
    digest = hashlib.sha1(title_key.encode("utf-8")).hexdigest()[:16]
    return f"title:{digest}"


def is_noise_title(title: str) -> bool:
    """过滤非原创研究类的勘误、撤稿、编者按、简讯等噪音条目。"""
    if not title or len(title.strip()) < 12:
        return True
    lower = title.strip().lower()
    noise_prefixes = (
        "author correction:",
        "publisher correction:",
        "correction:",
        "corrigendum",
        "erratum",
        "retraction note",
        "retracted:",
        "reply to:",
        "matters arising",
        "editorial",
        "in brief",
        "news in focus",
        "daily briefing",
        "world view",
        "books and arts",
        "obituary",
        "careers",
        "working life",
        "table of contents",
        "issue information",
        "cover caption",
        "masthead",
        "correspondence",
    )
    return any(lower.startswith(prefix) for prefix in noise_prefixes)
