"""全链路离线自动化测试：覆盖配置、解析、去重、AI 自动回退、网页渲染与多渠道推送。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from src.ai_client import FreeAIClient, extract_json_from_text
from src.config import load_config, resolve_ai_providers, resolve_site_url
from src.curator import rank_and_pick_papers, summarize_selected_papers
from src.dedup import SeenStore, merge_and_deduplicate, select_balanced_candidates
from src.http_client import reconstruct_openalex_abstract, strip_markup
from src.main import run_pipeline
from src.models import AIProviderConfig, CuratedPaper, DailyDigest, Paper, compute_paper_uid, is_noise_title
from src.notifier import (
    _chunk_text_by_bytes,
    build_dingtalk_signed_url,
    build_feishu_payload,
    build_pushplus_html,
    send_serverchan,
)
from src.renderer import render_email_html, render_markdown, render_rss_xml
from src.sources.life_med import _fetch_rxiv_papers
from src.sources.top_journals import _parse_rss_xml


def _sample_papers() -> list[Paper]:
    return [
        Paper(
            uid=compute_paper_uid(doi="10.1038/s41586-026-00001-x"),
            title="Crows demonstrate recursive planning during multi-step tool assembly",
            track="top_journals",
            track_label="综合顶刊",
            venue="Nature",
            published_date="2026-12-28",
            authors=["Alice Smith", "Bob Chen"],
            abstract="Experiments show New Caledonian crows plan three steps ahead to combine modular tools for hidden food rewards.",
            url="https://doi.org/10.1038/s41586-026-00001-x",
            pdf_url="https://pmc.ncbi.nlm.nih.gov/articles/PMC1234567/",
            doi="10.1038/s41586-026-00001-x",
            source="crossref",
            authority_weight=10,
        ),
        Paper(
            uid=compute_paper_uid(arxiv_id="2612.01234"),
            title="Sparse Memory Attention Enables Million-Token Reasoning on a Single Laptop GPU",
            track="ai_cs",
            track_label="AI 与计算机",
            venue="Hugging Face Daily Papers (arXiv)",
            published_date="2026-12-28",
            authors=["Lin Wei", "Sara Patel"],
            abstract="We introduce sparse hierarchical KV routing that cuts attention memory by 94% while preserving reasoning accuracy.",
            url="https://arxiv.org/abs/2612.01234",
            pdf_url="https://arxiv.org/pdf/2612.01234.pdf",
            code_url="https://github.com/example/sparse-memory-attn",
            arxiv_id="2612.01234",
            source="hf_daily",
            authority_weight=9,
            upvotes=85,
        ),
        Paper(
            uid=compute_paper_uid(pmid="39991234"),
            title="Circadian timing of brief brisk walking reduces post-meal glucose spikes in adults",
            track="life_med",
            track_label="生命与医学",
            venue="The Lancet",
            published_date="2026-12-27",
            authors=["Maria Gomez"],
            abstract="In a randomized crossover study, a 12-minute walk immediately after evening meals outperformed morning exercise for glycemic stability.",
            url="https://pubmed.ncbi.nlm.nih.gov/39991234/",
            pdf_url="https://pmc.ncbi.nlm.nih.gov/articles/PMC7654321/",
            pmid="39991234",
            source="pubmed",
            authority_weight=10,
        ),
        Paper(
            uid=compute_paper_uid(doi="10.1126/sciadv.abc9999"),
            title="Deep-sea hydrothermal vents host mineral batteries that power dark oxygen synthesis",
            track="custom_topics",
            track_label="跨学科探索",
            venue="Science Advances",
            published_date="2026-12-26",
            authors=["Kenji Sato"],
            abstract="Field voltage measurements reveal polymetallic nodules generate micro-currents capable of splitting seawater without sunlight.",
            url="https://doi.org/10.1126/sciadv.abc9999",
            pdf_url="https://www.science.org/doi/pdf/10.1126/sciadv.abc9999",
            doi="10.1126/sciadv.abc9999",
            source="openalex",
            topic_hint="物理天文与地球奥秘",
            authority_weight=8,
        ),
    ]


class TestDailyPaperRadar(unittest.TestCase):
    def test_config_and_site_url(self) -> None:
        cfg = load_config()
        self.assertEqual(cfg["general"]["daily_pick_count"], 8)
        with patch.dict(
            os.environ,
            {
                "GITHUB_REPOSITORY": "alice/paper-radar",
                "SITE_URL": "",
                "ZHIPU_API_KEY": "zk-test",
                "SILICONFLOW_API_KEY": "sf-test",
            },
            clear=False,
        ):
            self.assertEqual(resolve_site_url(cfg), "https://alice.github.io/paper-radar/")
            providers = resolve_ai_providers(cfg)
            self.assertEqual([p.key for p in providers[:2]], ["zhipu", "siliconflow"])
            self.assertEqual(providers[0].model, "glm-4-flash")

    def test_text_cleaning_and_openalex_abstract(self) -> None:
        jats = "<jats:title>Abstract</jats:title><jats:p>Sleep &amp; memory <i>strongly</i> interact.</jats:p>"
        self.assertEqual(strip_markup(jats), "Sleep & memory strongly interact.")

        inv = {"Sleep": [0], "boosts": [1], "creative": [2], "insight.": [3]}
        self.assertEqual(reconstruct_openalex_abstract(inv), "Sleep boosts creative insight.")
        self.assertTrue(is_noise_title("Author Correction: Something went wrong"))
        self.assertFalse(is_noise_title("Quantum batteries outperform classical capacitors in room-temperature trials"))

    def test_nature_rdf_rss_parsing(self) -> None:
        rdf_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
                 xmlns="http://purl.org/rss/1.0/"
                 xmlns:dc="http://purl.org/dc/elements/1.1/"
                 xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/">
          <item rdf:about="https://www.nature.com/articles/s41586-026-00001-x">
            <title>Author Correction: Ignore this item</title>
            <link>https://www.nature.com/articles/s41586-026-00000-0</link>
          </item>
          <item rdf:about="https://www.nature.com/articles/s41586-026-00002-y">
            <title>Honeybees learn abstract odd-even numerical rules from visual patterns</title>
            <link>https://www.nature.com/articles/s41586-026-00002-y</link>
            <description><![CDATA[<p>A surprising discovery in insect cognition.</p>]]></description>
            <dc:creator>Jane Doe</dc:creator>
            <dc:date>2026-12-28</dc:date>
            <prism:doi>10.1038/s41586-026-00002-y</prism:doi>
          </item>
        </rdf:RDF>"""
        parsed = _parse_rss_xml(
            rdf_xml,
            journal_name="Nature",
            weight=10,
            max_items=5,
            track_label="综合顶刊",
        )
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0].doi, "10.1038/s41586-026-00002-y")
        self.assertIn("insect cognition", parsed[0].abstract)

    def test_biorxiv_medrxiv_parsing(self) -> None:
        fake_resp = {
            "collection": [
                {
                    "doi": "10.1101/2026.12.28.123456",
                    "title": "Afternoon naps improve creative problem solving in healthy young adults",
                    "authors": "Li, Mei; Wang, Jun",
                    "date": "2026-12-28",
                    "version": "1",
                    "category": "neuroscience",
                    "abstract": "A controlled trial shows a 20-minute afternoon nap significantly boosts insight on lateral thinking puzzles compared with quiet rest.",
                },
                {
                    "doi": "10.1101/2026.12.28.999999",
                    "title": "Unrelated plant genomics study outside configured life categories",
                    "authors": "Someone",
                    "date": "2026-12-28",
                    "version": "1",
                    "category": "plant biology",
                    "abstract": "Long abstract about a plant genome that should be filtered out by category.",
                },
            ]
        }
        with patch("src.sources.life_med.http_get_json", return_value=fake_resp):
            items = _fetch_rxiv_papers("biorxiv", ["neuroscience"], 7, 5, "生命与医学")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].pdf_url, "https://www.biorxiv.org/content/10.1101/2026.12.28.123456v1.full.pdf")
        self.assertIn("bioRxiv", items[0].venue)

    def test_dedup_merge_and_history_store(self) -> None:
        papers = _sample_papers()
        # 制造一个跨源重复的 Nature 论文（无 PDF、无摘要），应合并保留更丰富字段
        dup = Paper(
            uid=papers[0].uid,
            title=papers[0].title,
            track="life_med",
            track_label="生命与医学",
            venue="Nature",
            published_date="2026-12-28",
            abstract="",
            url="https://pubmed.ncbi.nlm.nih.gov/999/",
            doi=papers[0].doi,
            source="pubmed",
            authority_weight=9,
        )
        merged = merge_and_deduplicate([dup] + papers)
        self.assertEqual(len(merged), 4)
        nature_item = next(p for p in merged if p.doi == papers[0].doi)
        self.assertIn("New Caledonian crows", nature_item.abstract)
        self.assertTrue(nature_item.pdf_url.startswith("https://pmc.ncbi.nlm.nih.gov"))

        with tempfile.TemporaryDirectory() as tmp:
            store = SeenStore(Path(tmp) / "seen_papers.json")
            store.mark_seen([papers[0]], "2026-12-29")
            store.save()

            reloaded = SeenStore(Path(tmp) / "seen_papers.json")
            fresh = merge_and_deduplicate(papers, seen_store=reloaded)
            self.assertEqual(len(fresh), 3)
            self.assertNotIn(papers[0].uid, [p.uid for p in fresh])

        balanced = select_balanced_candidates(papers, max_candidates=4)
        self.assertEqual(len({p.track for p in balanced}), 4)

    def test_ai_json_extractor_and_provider_failover(self) -> None:
        messy = '<think>分析一下...</think>\n好的，结果如下：\n```json\n{"selected": [{"id": 0, "fun_score": 9,},]}\n```'
        parsed = extract_json_from_text(messy)
        self.assertEqual(parsed["selected"][0]["fun_score"], 9)

        providers = [
            AIProviderConfig("zhipu", "智谱", "https://open.bigmodel.cn/api/paas/v4", "glm-4-flash", "k1"),
            AIProviderConfig("siliconflow", "硅基流动", "https://api.siliconflow.cn/v1", "Qwen/Qwen2.5-7B-Instruct", "k2"),
        ]
        client = FreeAIClient(providers, request_interval_sec=0.0)

        call_urls: list[str] = []

        def fake_post(url: str, payload: dict, **kwargs):
            call_urls.append(url)
            if "bigmodel.cn" in url:
                raise RuntimeError("HTTP 429 rate limited")
            return {"choices": [{"message": {"content": '{"ok": true}'}}]}

        with patch("src.ai_client.http_post_json", side_effect=fake_post):
            res = client.chat_json("sys", "usr")
            self.assertEqual(res, {"ok": True})
            self.assertEqual(len(call_urls), 2)
            self.assertIn("硅基流动", client.last_provider_used)

    def test_full_pipeline_with_mocked_ai_and_outputs(self) -> None:
        papers = _sample_papers()
        providers = [
            AIProviderConfig("zhipu", "智谱 BigModel", "https://open.bigmodel.cn/api/paas/v4", "glm-4-flash", "k-mock"),
        ]

        def fake_post(url: str, payload: dict, **kwargs):
            user_msg = payload["messages"][1]["content"]
            if "候选列表 JSON" in user_msg:
                body = {
                    "selected": [
                        {"id": 0, "fun_score": 9, "authority_score": 10},
                        {"id": 1, "fun_score": 8, "authority_score": 9},
                        {"id": 2, "fun_score": 9, "authority_score": 10},
                        {"id": 3, "fun_score": 10, "authority_score": 8},
                    ]
                }
                return {"choices": [{"message": {"content": json.dumps(body, ensure_ascii=False)}}]}
            if "撰写严谨又有趣的中文深度解读" in user_msg:
                body = {
                    "items": [
                        {
                            "id": i,
                            "zh_title": f"精选中文标题 {i + 1}",
                            "one_liner": f"这是一句话核心亮点 {i + 1}",
                            "summary": f"这是严谨客观的核心研究概括 {i + 1}。",
                            "why_interesting": f"因为结论反直觉且贴近生活 {i + 1}。",
                            "tags": ["前沿", "顶刊"],
                            "fun_score": 9,
                            "authority_score": 9,
                        }
                        for i in range(4)
                    ]
                }
                return {"choices": [{"message": {"content": json.dumps(body, ensure_ascii=False)}}]}
            return {"choices": [{"message": {"content": "今天四篇研究横跨乌鸦递归规划、笔记本跑百万上下文、饭后快走控糖与深海暗氧电池，看点满满！"}}]}

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            with (
                patch("src.main.resolve_ai_providers", return_value=providers),
                patch("src.ai_client.http_post_json", side_effect=fake_post),
                patch.dict(os.environ, {"SITE_URL": "https://demo.github.io/radar/"}, clear=False),
            ):
                digest = run_pipeline(
                    root_dir=tmp_root,
                    date_override="2026-12-29",
                    max_papers_override=4,
                    no_notify=True,
                    prefetched_papers=papers,
                )

            self.assertIsNotNone(digest)
            assert digest is not None
            self.assertEqual(len(digest.papers), 4)
            self.assertIn("智谱 BigModel", digest.ai_provider_used)

            # 检查所有产物是否正确生成
            html_file = tmp_root / "docs" / "index.html"
            md_file = tmp_root / "archive" / "2026-12-29.md"
            rss_file = tmp_root / "docs" / "rss.xml"
            seen_file = tmp_root / "data" / "seen_papers.json"

            self.assertTrue(html_file.is_file())
            self.assertTrue(md_file.is_file())
            self.assertTrue(rss_file.is_file())
            self.assertTrue(seen_file.is_file())

            html_text = html_file.read_text(encoding="utf-8")
            self.assertIn("window.__INITIAL_DIGEST__", html_text)
            self.assertIn("精选中文标题 1", html_text)
            self.assertIn("https://arxiv.org/pdf/2612.01234.pdf", html_text)
            self.assertIn("og:title", html_text)
            self.assertIn("paper_radar_bookmarks_v1", html_text)
            self.assertIn("分享给朋友", html_text)

            md_text = md_file.read_text(encoding="utf-8")
            self.assertIn("https://demo.github.io/radar/?date=2026-12-29", md_text)
            self.assertIn("📖 直达原文", md_text)
            self.assertIn("📄 免费全文/PDF", md_text)

            # 验证生成的 RSS 是合法 XML
            rss_root = ET.fromstring(rss_file.read_text(encoding="utf-8"))
            self.assertEqual(len(rss_root.findall(".//item")), 4)

            # 验证推送消息构造器
            feishu_payload = build_feishu_payload(digest, secret="my-secret")
            self.assertEqual(feishu_payload["msg_type"], "interactive")
            self.assertIn("sign", feishu_payload)

            dt_url = build_dingtalk_signed_url("https://oapi.dingtalk.com/robot/send?access_token=abc", "SEC123")
            self.assertIn("&timestamp=", dt_url)
            self.assertIn("&sign=", dt_url)

            email_html = render_email_html(digest)
            self.assertIn("打开网页版完整日报", email_html)
            self.assertIn("免费全文/PDF", email_html)

            pp_html = build_pushplus_html(digest)
            self.assertLess(len(pp_html), 18000)
            self.assertIn("直达原文", pp_html)

            # 验证 Server酱³ 与 Turbo 路由区分
            called: list[str] = []
            with patch("src.notifier.http_request", side_effect=lambda u, **kw: (called.append(u), (200, b"{}"))[1]):
                send_serverchan(digest, "sctp12345tabcdef")
                send_serverchan(digest, "SCT99999xyz")
            self.assertTrue(called[0].startswith("https://12345.push.ft07.com/send/"))
            self.assertTrue(called[1].startswith("https://sctapi.ftqq.com/"))

            # 验证企业微信长消息分片不超过字节上限
            long_md = ("这是一条较长的文献摘要段落用于测试字节切分。\n") * 200
            chunks = _chunk_text_by_bytes(long_md, max_bytes=1200)
            self.assertGreater(len(chunks), 2)
            for c in chunks:
                self.assertLessEqual(len(c.encode("utf-8")), 1200)


if __name__ == "__main__":
    unittest.main()
