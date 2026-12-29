"""多源权威文献抓取调度模块。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import logging
from typing import Any, Callable

from src.models import Paper
from src.sources.ai_cs import fetch_ai_cs_papers
from src.sources.custom_topics import fetch_custom_topic_papers
from src.sources.life_med import fetch_life_med_papers
from src.sources.top_journals import fetch_top_journal_papers

logger = logging.getLogger(__name__)


def fetch_all_sources(config: dict[str, Any]) -> tuple[list[Paper], dict[str, int]]:
    """并行抓取所有已启用赛道的权威候选文献，单源失败不影响整体运行。"""
    sources_cfg = config.get("sources", {})
    jobs: list[tuple[str, Callable[[dict[str, Any]], list[Paper]], dict[str, Any]]] = []

    if sources_cfg.get("top_journals", {}).get("enabled", True):
        jobs.append(("top_journals", fetch_top_journal_papers, sources_cfg.get("top_journals", {})))
    if sources_cfg.get("ai_cs", {}).get("enabled", True):
        jobs.append(("ai_cs", fetch_ai_cs_papers, sources_cfg.get("ai_cs", {})))
    if sources_cfg.get("life_med", {}).get("enabled", True):
        jobs.append(("life_med", fetch_life_med_papers, sources_cfg.get("life_med", {})))
    if sources_cfg.get("custom_topics", {}).get("enabled", True):
        jobs.append(("custom_topics", fetch_custom_topic_papers, sources_cfg.get("custom_topics", {})))

    all_papers: list[Paper] = []
    source_stats: dict[str, int] = {}

    if not jobs:
        return all_papers, source_stats

    with ThreadPoolExecutor(max_workers=len(jobs)) as executor:
        future_map = {
            executor.submit(fn, cfg): track_key for track_key, fn, cfg in jobs
        }
        for future in as_completed(future_map):
            track_key = future_map[future]
            try:
                papers = future.result()
                source_stats[track_key] = len(papers)
                all_papers.extend(papers)
                logger.info("赛道 [%s] 抓取完成，获得 %d 篇候选文献", track_key, len(papers))
            except Exception as exc:
                logger.warning("赛道 [%s] 抓取出现异常（已跳过）: %s", track_key, exc)
                source_stats[track_key] = 0

    return all_papers, source_stats
