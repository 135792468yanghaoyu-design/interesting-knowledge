"""两阶段免费 AI 文献精选与深度中文概括模块。

阶段 1：从多赛道候选池中综合“权威性 + 趣味性/脑洞/现实启发”选出今日 Top N，确保学科均衡。
阶段 2：基于标题与摘要生成准确、生动、不编造数据的中文深度解读与今日导读。
"""

from __future__ import annotations

from collections import defaultdict
import json
import logging
from typing import Any

from src.ai_client import FreeAIClient
from src.dedup import heuristic_score
from src.models import CuratedPaper, Paper

logger = logging.getLogger(__name__)


CURATOR_SYSTEM_PROMPT = """你是一位眼光毒辣、最懂大众好奇心的中文科学主编，专门从全球权威期刊与前沿论文中，挖掘“既权威、又与普通人日常生活息息相关且超级有意思”的研究。

核心评选标准（重点偏向生活相关性与趣味性！）：
1. 生活相关性与趣味度（fun_score 1~10，最高权重）：
   - 强烈优先：睡眠与熬夜、饮食/咖啡/运动、心理习惯与情绪、拖延与注意力、人际社交与消费心理、抗衰老与健康长寿、宠物与动物奇趣行为、AI 与科技如何改变普通人生活、反直觉冷知识、看完忍不住想在饭桌上分享给朋友的研究。
   - 主动淘汰：过于枯燥晦涩、纯底层数学推导、纯基因/蛋白分子通路细节、纯工业/临床罕见病技术参数、离普通人生活很远的专业论文（除非有极其惊人的大众意义）。
2. 权威与可信度（authority_score 1~10）：
   - 顶级期刊（Nature/Science/Cell/PNAS/Current Biology/Psychological Science/Lancet/BMJ/NEJM 等）、高热度 AI 论文或证据扎实的前沿预印本。

硬性要求：
- 兼顾不同赛道（top_journals / ai_cs / life_med / custom_topics），不要全部只选同一个领域。
- 严格输出一个合法的 JSON 对象，键名为 "selected"，值为对象数组，每个元素包含：
  {"id": 整数编号, "fun_score": 1-10整数, "authority_score": 1-10整数}
- 不要输出 JSON 以外的任何文字。"""


SUMMARIZER_SYSTEM_PROMPT = """你是一位严谨又幽默的中文科普专栏作者，擅长把全球顶刊论文翻译成“普通人一听就懂、看完直呼有意思”的生活科学故事。

写作铁律（必须严格遵守）：
1. 绝对忠于提供的英文标题与摘要，严禁编造原文未给出的百分比、样本人数、年份、实验组数字或未提及的结论。
2. 如果原文摘要较短，请客观围绕已知研究问题与核心发现展开，不强行脑补细节。
3. 少用生涩学术黑话，尽量用贴近日常生活的比喻和大白话讲清楚；重点挖掘“和普通人生活有什么关系”。
4. 必须严格输出一个合法的 JSON 对象，格式为：
{
  "items": [
    {
      "id": 整数编号,
      "zh_title": "吸睛但不标题党、贴近生活的中文标题（15~32字）",
      "one_liner": "一句话看懂最有趣或最反直觉的发现（28~50字）",
      "summary": "大白话讲清研究做了什么、核心发现了什么（120~190字，通俗好读）",
      "why_interesting": "与日常生活的关系 / 有什么好玩冷知识或实用启发（50~100字）",
      "tags": ["生活标签1", "标签2", "标签3"],
      "fun_score": 9,
      "authority_score": 9
    }
  ]
}
不要输出 JSON 以外的任何文字。"""


EDITORIAL_SYSTEM_PROMPT = """你是“每日有趣权威文献”栏目的主编。请根据今天入选的论文，写一段 2~3 句话、80~130 字的中文“今日导读”。
风格像朋友早茶聊天一样轻松有趣，提炼今天最贴近生活、最让人眼前一亮的 2~3 个看点，不要使用标题或项目符号，直接输出纯文本段落。"""


def _clamp_score(val: Any, default: int = 8) -> int:
    try:
        num = int(round(float(val)))
        return max(1, min(10, num))
    except Exception:
        return default


def _ensure_balanced_selection(
    candidates: list[Paper],
    picked_indices: list[int],
    scores_map: dict[int, tuple[int, int]],
    *,
    pick_count: int,
    min_per_track: int,
) -> list[tuple[Paper, int, int]]:
    """保障精选列表达到目标数量，并满足每个有候选文献的赛道至少有 min_per_track 篇。"""
    valid_indices: list[int] = []
    seen: set[int] = set()
    for idx in picked_indices:
        if 0 <= idx < len(candidates) and idx not in seen:
            valid_indices.append(idx)
            seen.add(idx)

    # 统计当前各赛道数量
    by_track_all: dict[str, list[int]] = defaultdict(list)
    for i, p in enumerate(candidates):
        by_track_all[p.track].append(i)

    def track_counts(indices: list[int]) -> dict[str, int]:
        counts: dict[str, int] = defaultdict(int)
        for i in indices:
            counts[candidates[i].track] += 1
        return counts

    # 如果某赛道不足 min_per_track 且候选池里有该赛道论文，则补充/替换末尾超额赛道论文
    if min_per_track > 0:
        for track, track_indices in by_track_all.items():
            counts = track_counts(valid_indices)
            while counts[track] < min_per_track:
                add_idx = next((i for i in track_indices if i not in seen), None)
                if add_idx is None:
                    break
                if len(valid_indices) < pick_count:
                    valid_indices.append(add_idx)
                    seen.add(add_idx)
                else:
                    # 替换一个当前篇数超过 min_per_track 的末尾条目
                    replace_pos = None
                    for pos in range(len(valid_indices) - 1, -1, -1):
                        t = candidates[valid_indices[pos]].track
                        if counts[t] > min_per_track:
                            replace_pos = pos
                            break
                    if replace_pos is None:
                        break
                    removed = valid_indices.pop(replace_pos)
                    seen.discard(removed)
                    valid_indices.append(add_idx)
                    seen.add(add_idx)
                counts = track_counts(valid_indices)

    # 不足 pick_count 时按启发式高分补齐
    if len(valid_indices) < pick_count:
        remaining = [i for i in range(len(candidates)) if i not in seen]
        remaining.sort(key=lambda i: heuristic_score(candidates[i]), reverse=True)
        for idx in remaining:
            valid_indices.append(idx)
            seen.add(idx)
            if len(valid_indices) >= pick_count:
                break

    final_indices = valid_indices[:pick_count]
    result: list[tuple[Paper, int, int]] = []
    for idx in final_indices:
        paper = candidates[idx]
        fun_s, auth_s = scores_map.get(idx, (7, max(6, min(10, paper.authority_weight))))
        result.append((paper, fun_s, auth_s))
    return result


def rank_and_pick_papers(
    candidates: list[Paper],
    ai_client: FreeAIClient | None,
    *,
    pick_count: int = 8,
    min_per_track: int = 1,
) -> list[tuple[Paper, int, int]]:
    """阶段 1：让免费 AI 从候选池中挑选最权威且最有意思的 Top N 文献。"""
    if not candidates:
        return []
    target = min(pick_count, len(candidates))

    if ai_client is None or not ai_client.is_available:
        ranked_indices = sorted(
            range(len(candidates)),
            key=lambda i: heuristic_score(candidates[i]),
            reverse=True,
        )
        return _ensure_balanced_selection(
            candidates,
            ranked_indices[:target],
            {},
            pick_count=target,
            min_per_track=min_per_track,
        )

    compact_list = []
    for idx, paper in enumerate(candidates):
        compact_list.append(
            {
                "id": idx,
                "track": paper.track,
                "track_label": paper.track_label,
                "venue": paper.venue,
                "topic": paper.topic_hint,
                "title": paper.title[:220],
                "abstract_preview": paper.abstract[:360] if paper.abstract else "(暂无摘要，请结合顶刊与标题判断)",
                "upvotes": paper.upvotes,
                "has_free_pdf": bool(paper.pdf_url),
            }
        )

    user_prompt = (
        f"请从以下 {len(compact_list)} 篇最新权威候选文献中，精选最值得今日推送的 {target} 篇。\n"
        f"要求：每个在候选列表中出现的赛道（top_journals / ai_cs / life_med / custom_topics）尽量至少入选 {min_per_track} 篇，"
        "优先选出研究角度新颖有趣、有启发或具重大突破的论文。\n\n"
        f"候选列表 JSON：\n{json.dumps(compact_list, ensure_ascii=False)}"
    )

    picked_indices: list[int] = []
    scores_map: dict[int, tuple[int, int]] = {}
    try:
        parsed = ai_client.chat_json(CURATOR_SYSTEM_PROMPT, user_prompt, max_tokens=1200)
        selected_raw = parsed.get("selected") if isinstance(parsed, dict) else parsed
        if isinstance(selected_raw, list):
            for entry in selected_raw:
                if not isinstance(entry, dict) or "id" not in entry:
                    continue
                try:
                    idx = int(entry["id"])
                except Exception:
                    continue
                if 0 <= idx < len(candidates):
                    picked_indices.append(idx)
                    scores_map[idx] = (
                        _clamp_score(entry.get("fun_score"), 8),
                        _clamp_score(entry.get("authority_score"), candidates[idx].authority_weight),
                    )
    except Exception as exc:
        logger.warning("AI 精选排序阶段异常，自动回退至启发式均衡排序: %s", exc)

    return _ensure_balanced_selection(
        candidates,
        picked_indices,
        scores_map,
        pick_count=target,
        min_per_track=min_per_track,
    )


def _fallback_curated_paper(paper: Paper, fun_score: int, authority_score: int) -> CuratedPaper:
    snippet = paper.abstract[:280].strip()
    if len(paper.abstract) > 280:
        snippet += "..."
    summary_text = (
        f"【原文摘要速览】{snippet}"
        if snippet
        else f"该研究发表于权威来源 {paper.venue}，当前公开接口未返回全文摘要，建议点击下方原文直达链接浏览详情。"
    )
    tags = [paper.track_label]
    if paper.topic_hint and paper.topic_hint not in tags:
        tags.append(paper.topic_hint)
    if paper.pdf_url:
        tags.append("开放获取")

    return CuratedPaper(
        uid=paper.uid,
        track=paper.track,
        track_label=paper.track_label,
        title=paper.title,
        zh_title=paper.title,
        venue=paper.venue,
        published_date=paper.published_date,
        authors=paper.authors,
        one_liner=f"发表于 {paper.venue} 的最新权威研究（未启用 AI 翻译概括模式）。",
        summary=summary_text,
        why_interesting="点击下方直达链接可查看完整研究背景、图表与讨论。",
        tags=tags[:4],
        fun_score=fun_score,
        authority_score=authority_score,
        url=paper.url,
        pdf_url=paper.pdf_url,
        code_url=paper.code_url,
        doi=paper.doi,
        arxiv_id=paper.arxiv_id,
        pmid=paper.pmid,
        source=paper.source,
        topic_hint=paper.topic_hint,
        upvotes=paper.upvotes,
        abstract_snippet=snippet,
    )


def _summarize_batch(
    batch: list[tuple[int, Paper, int, int]],
    ai_client: FreeAIClient,
) -> dict[int, dict[str, Any]]:
    payload_items = []
    for idx, paper, fun_s, auth_s in batch:
        payload_items.append(
            {
                "id": idx,
                "track_label": paper.track_label,
                "venue": paper.venue,
                "published_date": paper.published_date,
                "topic_hint": paper.topic_hint,
                "title": paper.title,
                "abstract": paper.abstract[:1800] if paper.abstract else "(暂无完整摘要，请仅依据标题与期刊谨慎概括，不可编造实验数据)",
                "hint_fun_score": fun_s,
                "hint_authority_score": auth_s,
            }
        )

    user_prompt = (
        f"请为以下 {len(payload_items)} 篇今日入选的权威文献分别撰写严谨又有趣的中文深度解读，"
        "严格返回 {\"items\": [...]} 格式 JSON：\n\n"
        f"{json.dumps(payload_items, ensure_ascii=False)}"
    )
    parsed = ai_client.chat_json(SUMMARIZER_SYSTEM_PROMPT, user_prompt, max_tokens=2800)
    items = parsed.get("items") if isinstance(parsed, dict) else parsed
    mapped: dict[int, dict[str, Any]] = {}
    if isinstance(items, list):
        for obj in items:
            if isinstance(obj, dict) and "id" in obj:
                try:
                    mapped[int(obj["id"])] = obj
                except Exception:
                    continue
    return mapped


def summarize_selected_papers(
    selected: list[tuple[Paper, int, int]],
    ai_client: FreeAIClient | None,
    *,
    batch_size: int = 4,
) -> list[CuratedPaper]:
    """阶段 2：分批调用免费 AI 生成中文标题、一句话亮点、核心概括与趣味解读。"""
    if not selected:
        return []

    if ai_client is None or not ai_client.is_available:
        return [_fallback_curated_paper(p, f_s, a_s) for p, f_s, a_s in selected]

    ai_results: dict[int, dict[str, Any]] = {}
    indexed = [(i, p, f_s, a_s) for i, (p, f_s, a_s) in enumerate(selected)]

    for start in range(0, len(indexed), batch_size):
        chunk = indexed[start : start + batch_size]
        try:
            batch_map = _summarize_batch(chunk, ai_client)
            ai_results.update(batch_map)
        except Exception as exc:
            logger.warning("批量概括失败，自动降级为单篇概括: %s", exc)
            for single in chunk:
                try:
                    single_map = _summarize_batch([single], ai_client)
                    ai_results.update(single_map)
                except Exception as single_exc:
                    logger.warning("单篇文献 [%s] 概括失败，使用原文摘要兜底: %s", single[1].title[:40], single_exc)

    curated: list[CuratedPaper] = []
    for idx, paper, fun_s, auth_s in indexed:
        raw = ai_results.get(idx)
        if not raw:
            curated.append(_fallback_curated_paper(paper, fun_s, auth_s))
            continue

        tags_raw = raw.get("tags")
        tags = (
            [str(t).strip() for t in tags_raw if str(t).strip()][:4]
            if isinstance(tags_raw, list)
            else [paper.track_label]
        )
        if not tags:
            tags = [paper.track_label]

        snippet = paper.abstract[:280].strip() + ("..." if len(paper.abstract) > 280 else "")
        curated.append(
            CuratedPaper(
                uid=paper.uid,
                track=paper.track,
                track_label=paper.track_label,
                title=paper.title,
                zh_title=str(raw.get("zh_title") or paper.title).strip(),
                venue=paper.venue,
                published_date=paper.published_date,
                authors=paper.authors,
                one_liner=str(raw.get("one_liner") or "").strip() or f"发表于 {paper.venue} 的精选前沿研究。",
                summary=str(raw.get("summary") or "").strip() or snippet or paper.title,
                why_interesting=str(raw.get("why_interesting") or "").strip() or "兼具学术权威性与跨学科启发价值。",
                tags=tags,
                fun_score=_clamp_score(raw.get("fun_score"), fun_s),
                authority_score=_clamp_score(raw.get("authority_score"), auth_s),
                url=paper.url,
                pdf_url=paper.pdf_url,
                code_url=paper.code_url,
                doi=paper.doi,
                arxiv_id=paper.arxiv_id,
                pmid=paper.pmid,
                source=paper.source,
                topic_hint=paper.topic_hint,
                upvotes=paper.upvotes,
                abstract_snippet=snippet,
            )
        )

    return curated


def generate_editorial_intro(
    papers: list[CuratedPaper],
    date_str: str,
    ai_client: FreeAIClient | None,
) -> str:
    """阶段 3：生成今日导读。"""
    if not papers:
        return f"{date_str} 暂未检索到新的未读权威文献。"

    track_names = list(dict.fromkeys(p.track_label for p in papers))
    fallback = (
        f"今日（{date_str}）共为你从{'、'.join(track_names)}等权威来源精选 {len(papers)} 篇有意思的前沿研究，"
        f"包含《{papers[0].zh_title}》等亮点论文，点击任意条目即可直达原文或免费全文阅读。"
    )

    if ai_client is None or not ai_client.is_available:
        return fallback

    bullets = [
        f"- [{p.track_label} / {p.venue}] {p.zh_title}：{p.one_liner}"
        for p in papers
    ]
    user_prompt = f"日期：{date_str}\n今日精选论文：\n" + "\n".join(bullets)
    try:
        intro = ai_client.chat_text(EDITORIAL_SYSTEM_PROMPT, user_prompt, max_tokens=260, expect_json=False)
        cleaned = intro.strip().strip('"').strip("“”")
        return cleaned if len(cleaned) >= 20 else fallback
    except Exception as exc:
        logger.debug("生成今日导读失败，使用默认导读: %s", exc)
        return fallback
