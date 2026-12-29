"""跨源合并去重、历史去重持久化与候选池均衡筛选模块。"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from src.models import Paper, normalize_arxiv_id, normalize_doi, normalize_title_key


class SeenStore:
    """持久化记录已推送文献，防止不同天重复推送同一篇论文。"""

    def __init__(self, path: Path, retention_days: int = 180) -> None:
        self.path = path
        self.retention_days = retention_days
        self.records: dict[str, str] = {}
        self.load()

    def load(self) -> None:
        if not self.path.is_file():
            self.records = {}
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.records = {str(k): str(v) for k, v in data.items()}
        except Exception:
            self.records = {}

    def _keys_for_paper(self, paper: Paper) -> list[str]:
        keys = [paper.uid]
        ndoi = normalize_doi(paper.doi)
        if ndoi:
            keys.append(f"doi:{ndoi}")
        narxiv = normalize_arxiv_id(paper.arxiv_id)
        if narxiv:
            keys.append(f"arxiv:{narxiv}")
        if paper.pmid:
            keys.append(f"pmid:{paper.pmid}")
        tkey = normalize_title_key(paper.title)
        if len(tkey) >= 16:
            keys.append(f"tk:{tkey[:96]}")
        return keys

    def is_seen(self, paper: Paper) -> bool:
        return any(k in self.records for k in self._keys_for_paper(paper))

    def mark_seen(self, papers: list[Paper], date_str: str) -> None:
        for paper in papers:
            for k in self._keys_for_paper(paper):
                self.records[k] = date_str
        self.prune()

    def prune(self) -> None:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=self.retention_days)).strftime("%Y-%m-%d")
        self.records = {k: v for k, v in self.records.items() if v >= cutoff}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.prune()
        self.path.write_text(
            json.dumps(self.records, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )


def _merge_two_papers(base: Paper, incoming: Paper) -> Paper:
    """将跨源抓到的同一篇论文合并，保留最丰富的摘要、免费全文链接与权威度。"""
    if len(incoming.abstract) > len(base.abstract):
        base.abstract = incoming.abstract
    if not base.pdf_url and incoming.pdf_url:
        base.pdf_url = incoming.pdf_url
    if not base.code_url and incoming.code_url:
        base.code_url = incoming.code_url
    if not base.url and incoming.url:
        base.url = incoming.url
    if not base.doi and incoming.doi:
        base.doi = incoming.doi
    if not base.arxiv_id and incoming.arxiv_id:
        base.arxiv_id = incoming.arxiv_id
    if not base.pmid and incoming.pmid:
        base.pmid = incoming.pmid
    if len(incoming.authors) > len(base.authors):
        base.authors = incoming.authors
    if incoming.upvotes > base.upvotes:
        base.upvotes = incoming.upvotes
    if incoming.cited_by_count > base.cited_by_count:
        base.cited_by_count = incoming.cited_by_count
    if incoming.authority_weight > base.authority_weight:
        base.authority_weight = incoming.authority_weight
    if incoming.published_date > base.published_date:
        base.published_date = incoming.published_date
    # 优先将同时出现在 Nature/Science/Cell 和 PubMed 的论文归为高辨识度赛道
    if base.source == "crossref" and incoming.source == "pubmed" and not base.abstract:
        base.abstract = incoming.abstract
    return base


def merge_and_deduplicate(papers: list[Paper], seen_store: SeenStore | None = None) -> list[Paper]:
    """合并单次抓取中的跨源重复，并过滤历史已推送文献。"""
    by_uid: dict[str, Paper] = {}
    title_to_uid: dict[str, str] = {}

    for paper in papers:
        tkey = normalize_title_key(paper.title)
        target_uid = paper.uid
        if target_uid in by_uid:
            _merge_two_papers(by_uid[target_uid], paper)
            continue
        if len(tkey) >= 16 and tkey in title_to_uid:
            existing_uid = title_to_uid[tkey]
            _merge_two_papers(by_uid[existing_uid], paper)
            continue

        by_uid[target_uid] = paper
        if len(tkey) >= 16:
            title_to_uid[tkey] = target_uid

    merged = list(by_uid.values())
    if seen_store is None:
        return merged

    return [p for p in merged if not seen_store.is_seen(p)]


def heuristic_score(paper: Paper) -> float:
    """送审 AI 前的轻量启发式预评分（偏向有摘要、高权威、高热度、有开放获取链接）。"""
    score = float(paper.authority_weight) * 3.0
    ab_len = len(paper.abstract)
    if ab_len >= 300:
        score += 12.0
    elif ab_len >= 100:
        score += 7.0
    elif ab_len > 0:
        score += 2.0
    else:
        score -= 8.0

    if paper.pdf_url:
        score += 3.0
    if paper.code_url:
        score += 2.5
    if paper.upvotes > 0:
        score += min(paper.upvotes * 0.25, 12.0)
    if paper.cited_by_count > 0:
        score += min(paper.cited_by_count * 0.5, 5.0)
    return score


def select_balanced_candidates(papers: list[Paper], max_candidates: int = 36) -> list[Paper]:
    """按四个赛道均衡挑选送审 AI 的高质量候选集，避免单一赛道垄断。"""
    if len(papers) <= max_candidates:
        return sorted(papers, key=heuristic_score, reverse=True)

    buckets: dict[str, list[Paper]] = defaultdict(list)
    for paper in papers:
        buckets[paper.track].append(paper)

    for track_papers in buckets.values():
        track_papers.sort(key=heuristic_score, reverse=True)

    track_order = ["top_journals", "ai_cs", "life_med", "custom_topics"]
    for extra_track in buckets:
        if extra_track not in track_order:
            track_order.append(extra_track)

    selected: list[Paper] = []
    pointers: dict[str, int] = {t: 0 for t in track_order}

    while len(selected) < max_candidates:
        progressed = False
        for track in track_order:
            items = buckets.get(track) or []
            idx = pointers[track]
            if idx < len(items):
                selected.append(items[idx])
                pointers[track] += 1
                progressed = True
                if len(selected) >= max_candidates:
                    break
        if not progressed:
            break

    return selected
