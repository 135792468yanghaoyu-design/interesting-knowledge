"""每日权威趣味文献雷达主运行入口。"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import sys
from typing import Any

from src.ai_client import FreeAIClient
from src.config import ROOT_DIR, load_config, resolve_ai_providers, resolve_site_url
from src.curator import (
    generate_editorial_intro,
    rank_and_pick_papers,
    summarize_selected_papers,
)
from src.dedup import SeenStore, merge_and_deduplicate, select_balanced_candidates
from src.models import DailyDigest, Paper
from src.notifier import dispatch_notifications
from src.renderer import build_digest_page_url, render_markdown, write_all_outputs
from src.sources import fetch_all_sources

logger = logging.getLogger("daily_paper_radar")


def _setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _current_local_now(tz_offset_hours: int) -> datetime:
    tz = timezone(timedelta(hours=tz_offset_hours))
    return datetime.now(tz)


def run_pipeline(
    *,
    config_path: Path | None = None,
    root_dir: Path | None = None,
    date_override: str = "",
    max_papers_override: int | None = None,
    dry_run: bool = False,
    no_ai: bool = False,
    no_notify: bool = False,
    prefetched_papers: list[Paper] | None = None,
) -> DailyDigest | None:
    """执行完整流水线：多源抓取 -> 跨源与历史去重 -> 免费 AI 精选与中文概括 -> 生成网页/存档 -> 推送通知。"""
    base_dir = root_dir or ROOT_DIR
    config = load_config(config_path)
    general = config.get("general", {})

    tz_offset = int(general.get("timezone_offset_hours", 8))
    now_local = _current_local_now(tz_offset)
    date_str = date_override.strip() or now_local.strftime("%Y-%m-%d")

    daily_pick_count = max_papers_override or int(general.get("daily_pick_count", 8))
    min_per_track = int(general.get("min_per_track", 1))
    max_candidates_for_ai = int(general.get("max_candidates_for_ai", 36))
    retention_days = int(general.get("history_retention_days", 180))
    site_title = str(general.get("site_title", "每日权威趣味文献雷达"))
    site_subtitle = str(general.get("site_subtitle", ""))
    site_url = resolve_site_url(config)

    logger.info("=== 启动 [%s] 日期：%s (dry_run=%s) ===", site_title, date_str, dry_run)

    # 1. 多源抓取
    if prefetched_papers is not None:
        raw_papers = prefetched_papers
        source_stats: dict[str, int] = {"prefetched": len(raw_papers)}
    else:
        raw_papers, source_stats = fetch_all_sources(config)

    total_fetched = len(raw_papers)
    logger.info("多源抓取总计：%d 篇，各赛道分布：%s", total_fetched, source_stats)

    if total_fetched == 0:
        logger.warning("今日未能抓取到任何候选文献，请检查网络或数据源状态。")
        return None

    # 2. 跨源去重 + 历史去重
    seen_path = base_dir / "data" / "seen_papers.json"
    seen_store = SeenStore(seen_path, retention_days=retention_days)
    fresh_papers = merge_and_deduplicate(raw_papers, seen_store=seen_store)
    total_after_dedup = len(fresh_papers)
    logger.info("跨源与历史去重后剩余未读新文献：%d 篇", total_after_dedup)

    if not fresh_papers:
        logger.info("今日抓取到的文献均已在近期推送过，放宽为本次最新一批以供展示。")
        fresh_papers = merge_and_deduplicate(raw_papers, seen_store=None)
        total_after_dedup = len(fresh_papers)

    candidates = select_balanced_candidates(fresh_papers, max_candidates=max_candidates_for_ai)
    logger.info("均衡抽样进入 AI 评审池：%d 篇", len(candidates))

    # 3. 免费 AI 筛选与中文深度概括
    ai_cfg = config.get("ai", {})
    ai_client: FreeAIClient | None = None
    if not no_ai:
        providers = resolve_ai_providers(config)
        if providers:
            ai_client = FreeAIClient(
                providers,
                temperature=float(ai_cfg.get("temperature", 0.4)),
                timeout_sec=float(ai_cfg.get("timeout_sec", 60.0)),
                request_interval_sec=float(ai_cfg.get("request_interval_sec", 2.0)),
            )
            logger.info(
                "已加载 %d 个免费 AI 引擎（按优先级自动回退）: %s",
                len(providers),
                ", ".join(f"{p.name}[{p.model}]" for p in providers),
            )
        else:
            logger.warning("未检测到任何 AI API Key（ZHIPU_API_KEY / SILICONFLOW_API_KEY / CUSTOM_AI_API_KEY），将以原文摘要模式运行。")

    selected = rank_and_pick_papers(
        candidates,
        ai_client,
        pick_count=daily_pick_count,
        min_per_track=min_per_track,
    )
    curated_papers = summarize_selected_papers(selected, ai_client, batch_size=4)
    editorial_intro = generate_editorial_intro(curated_papers, date_str, ai_client)
    ai_provider_used = (
        ai_client.last_provider_used
        if (ai_client and ai_client.last_provider_used)
        else "未调用 AI（原文摘要直出模式）"
    )

    digest = DailyDigest(
        date=date_str,
        generated_at=now_local.isoformat(timespec="seconds"),
        site_title=site_title,
        site_subtitle=site_subtitle,
        site_url=site_url,
        editorial_intro=editorial_intro,
        ai_provider_used=ai_provider_used,
        total_fetched=total_fetched,
        total_after_dedup=total_after_dedup,
        papers=curated_papers,
        source_stats=source_stats,
    )

    # 4. 渲染本地 Markdown、JSON、RSS 与静态网站 docs/index.html
    output_paths = write_all_outputs(digest, base_dir)
    logger.info("已生成每日产物：")
    for label, path in output_paths.items():
        logger.info("  - %s: %s", label, path)

    # 5. 更新历史去重记录（dry-run 不写入去重库）
    if not dry_run:
        picked_raw_papers = [p for p, _, _ in selected]
        seen_store.mark_seen(picked_raw_papers, date_str)
        seen_store.save()
        logger.info("已更新历史去重记录：%s（共记录 %d 个指纹）", seen_path, len(seen_store.records))
    else:
        logger.info("Dry-run 模式：未写入 seen_papers.json，也未触发推送。")

    # 6. 写入 GitHub Actions Step Summary（在 Actions 运行页面即可直接阅读今日精选！）
    step_summary_file = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if step_summary_file:
        try:
            with open(step_summary_file, "a", encoding="utf-8") as fh:
                fh.write(render_markdown(digest))
        except OSError as exc:
            logger.debug("写入 GITHUB_STEP_SUMMARY 失败: %s", exc)

    # 7. 多渠道推送通知
    if not dry_run and not no_notify:
        notify_res = dispatch_notifications(digest)
        if notify_res:
            logger.info("推送结果汇总：%s", notify_res)
    else:
        logger.info("已跳过消息推送（dry_run=%s, no_notify=%s）。", dry_run, no_notify)

    page_url = build_digest_page_url(site_url, date_str)
    if page_url:
        logger.info("今日网页直达链接：%s", page_url)
    logger.info("=== 今日文献雷达执行完成（共精选 %d 篇） ===", len(curated_papers))
    return digest


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="每日权威趣味文献雷达：多源抓取 + 国内免费 AI 概括 + 自动推送")
    parser.add_argument("--config", type=Path, default=None, help="自定义 config.toml 路径")
    parser.add_argument("--date", type=str, default="", help="手动指定日报日期（格式 YYYY-MM-DD）")
    parser.add_argument("--max-papers", type=int, default=None, help="覆盖今日精选篇数")
    parser.add_argument("--dry-run", action="store_true", help="试运行模式：生成网页与文档，但不写入历史去重也不发送推送")
    parser.add_argument("--no-ai", action="store_true", help="跳过 AI 概括，仅测试抓取与排版")
    parser.add_argument("--no-notify", action="store_true", help="跳过所有消息推送渠道")
    parser.add_argument("--verbose", action="store_true", help="输出详细调试日志")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    _setup_logging(verbose=args.verbose)
    try:
        digest = run_pipeline(
            config_path=args.config,
            date_override=args.date,
            max_papers_override=args.max_papers,
            dry_run=args.dry_run,
            no_ai=args.no_ai,
            no_notify=args.no_notify,
        )
        return 0 if digest is not None else 1
    except Exception as exc:
        logger.exception("运行失败: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
