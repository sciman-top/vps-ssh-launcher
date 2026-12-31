"""Tests for scripts/cpa_natural_traffic_audit.py.

The audit must turn journal lines into lane/model aggregates without ever
retaining request IDs, prompts, or response text.  The synthetic lines below
cover a completed SSE stream, a capacity response, a client disconnect, a
non-SSE completion, and a missing start line.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import BytesIO, TextIOWrapper
from pathlib import Path
from typing import Any, cast
from unittest import mock

MODULE = runpy.run_path(
    str(Path(__file__).parents[1] / "scripts" / "cpa_natural_traffic_audit.py")
)
parse_journal = cast(Any, MODULE["parse_journal"])
summarize = cast(Any, MODULE["summarize"])
render = cast(Any, MODULE["render"])
main = cast(Any, MODULE["main"])
origins_from_dumps = cast(Any, MODULE["origins_from_dumps"])


LOG = """\
2026-10-31T00:00:01+00:00 host python3[1]: INFO http request_id=r1 route=responses
2026-10-31T00:00:05+00:00 host python3[1]: INFO upstream_result lane=chatgpt-oauth model=gpt-6-luna status=200 capacity=false retry_after=absent waited_ms=2 successful=true protocol_result=completed upstream_header_ms=1000 upstream_first_byte_ms=1001 first_text_ms=1200 sse_bytes=10000 sse_events=20 sse_last_event=response.completed sse_inspection_complete=true sse_malformed_json=false sse_terminal_seen=true request_id=r1 route=responses
2026-10-31T00:00:10+00:00 host python3[1]: INFO http request_id=r2 route=responses
2026-10-31T00:00:12+00:00 host python3[1]: WARNING upstream_result lane=workbuddy-oauth model=deepseek-v4.1-flash status=500 capacity=true retry_after=absent waited_ms=1 successful=false protocol_result=capacity upstream_header_ms=2000 upstream_first_byte_ms=2000 sse_bytes=0 sse_events=0 sse_last_event=none sse_inspection_complete=na sse_malformed_json=na sse_terminal_seen=na request_id=r2 route=responses
2026-10-31T00:00:20+00:00 host python3[1]: INFO http request_id=r3 route=responses
2026-10-31T00:00:21+00:00 host python3[1]: INFO downstream_disconnect lane=antigravity-oauth model=gemini-3.8-flash-high waited_ms=3 sse_bytes=500 sse_events=2 sse_last_event=response.created sse_inspection_complete=false request_id=r3
2026-10-31T00:00:30+00:00 host python3[1]: INFO upstream_result lane=zhipu-coding-plan model=glm-5.3-flash status=200 capacity=false retry_after=absent waited_ms=0 successful=true protocol_result=completed upstream_header_ms=3000 upstream_first_byte_ms=3001 sse_bytes=0 sse_events=0 sse_last_event=none sse_inspection_complete=na sse_malformed_json=na sse_terminal_seen=na request_id=r4 route=chat
"""


class NaturalTrafficAuditTests(unittest.TestCase):
    def test_aggregates_reported_token_usage_into_cache_hit_ratio(self) -> None:
        """Usage numbers are summed per lane; the ratio uses reported input only.

        A request whose upstream reported no usage must not contribute a zero
        that drags the ratio down, and it must not be counted in the support.
        """

        log = (
            "2026-10-31T00:00:05+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6-luna status=200 capacity=false "
            "retry_after=absent waited_ms=2 successful=true "
            "protocol_result=completed upstream_header_ms=1000 "
            "upstream_first_byte_ms=1001 sse_bytes=100 sse_events=5 "
            "sse_last_event=response.completed sse_inspection_complete=true "
            "sse_malformed_json=false sse_terminal_seen=true "
            "usage_in=1000 usage_cached=800 usage_out=200 request_id=r1\n"
            "2026-10-31T00:00:09+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6-luna status=200 capacity=false "
            "retry_after=absent waited_ms=2 successful=true "
            "protocol_result=completed upstream_header_ms=900 "
            "upstream_first_byte_ms=901 sse_bytes=100 sse_events=5 "
            "sse_last_event=response.completed sse_inspection_complete=true "
            "sse_malformed_json=false sse_terminal_seen=true "
            "usage_in=1000 usage_cached=600 usage_out=100 request_id=r2\n"
            "2026-10-31T00:00:11+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6-luna status=200 capacity=false "
            "retry_after=absent waited_ms=2 successful=true "
            "protocol_result=completed upstream_header_ms=900 "
            "upstream_first_byte_ms=901 sse_bytes=100 sse_events=5 "
            "sse_last_event=response.completed sse_inspection_complete=true "
            "sse_malformed_json=false sse_terminal_seen=true "
            "usage_in=na usage_cached=na usage_out=na request_id=r3\n"
        )
        records, _ = parse_journal(
            (
                raw
                for raw in log.splitlines()
                if not (
                    "host py[1]: INFO http request_id=d" in raw and "00:00:01" in raw
                )
            )
        )
        summary = summarize(records, 24)
        lane = next(
            item
            for item in summary["lanes"]
            if item["lane_model"] == "chatgpt-oauth/gpt-6-luna"
        )
        self.assertEqual(lane["token_reports"], 2)
        self.assertEqual(lane["tokens_input"], 2000)
        self.assertEqual(lane["tokens_cached"], 1400)
        self.assertEqual(lane["tokens_output"], 300)
        self.assertAlmostEqual(lane["cache_hit_ratio"], 0.7)
        rendered = "\n".join(render(summary))
        self.assertIn("cache_hit_ratio=0.70", rendered)

    def test_additive_cache_shape_keeps_all_cached_reads(self) -> None:
        """A single cold record must not classify a warm lane as total-input."""

        log = (
            "2026-10-31T00:00:05+00:00 host py[1]: INFO upstream_result "
            "lane=workbuddy-oauth model=deepseek-v4.1-flash status=200 "
            "successful=true protocol_result=completed "
            "usage_in=233269 usage_cached=232704 usage_out=100 request_id=r1\n"
            "2026-10-31T00:00:06+00:00 host py[1]: INFO upstream_result "
            "lane=workbuddy-oauth model=deepseek-v4.1-flash status=200 "
            "successful=true protocol_result=completed "
            "usage_in=10 usage_cached=4000 usage_out=100 request_id=r2\n"
        )
        lane = summarize(parse_journal(io.StringIO(log))[0], 24)["lanes"][0]
        self.assertEqual(lane["tokens_cached"], 236704)
        self.assertEqual(lane["tokens_uncached"], 575)
        self.assertGreater(lane["cache_hit_ratio"], 0.5)
        self.assertEqual(lane["cache_accounting"], "cached_plus_reported_input")

    def test_cache_ratio_excludes_missing_cache_and_incomplete_usage(self) -> None:
        log = (
            "2026-10-31T00:00:05+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6-luna status=200 "
            "successful=true protocol_result=completed "
            "usage_in=100000 usage_cached=na usage_out=100 request_id=r1\n"
            "2026-10-31T00:00:06+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6-luna status=200 "
            "successful=false protocol_result=client_disconnect "
            "usage_in=100000 usage_cached=100000 usage_out=5 request_id=r2\n"
            "2026-10-31T00:00:07+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6-luna status=200 "
            "successful=true protocol_result=completed "
            "usage_in=100000 usage_cached=0 usage_out=100 request_id=r3\n"
            "2026-10-31T00:00:08+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6-luna status=200 "
            "successful=true protocol_result=completed "
            "usage_in=100000 usage_cached=80000 usage_out=100 request_id=r4\n"
        )
        records, _ = parse_journal(io.StringIO(log))
        unknown = summarize(records[:2], 24)["lanes"][0]
        self.assertIsNone(unknown["cache_hit_ratio"])
        self.assertIsNone(unknown["tokens_cached"])
        cold = summarize(records[:3], 24)["lanes"][0]
        self.assertEqual(cold["cache_hit_ratio"], 0.0)

        summary = summarize(records, 24)
        lane = summary["lanes"][0]
        self.assertEqual(lane["token_reports"], 4)
        self.assertEqual(lane["tokens_input"], 400000)
        self.assertEqual(lane["tokens_output"], 305)
        self.assertEqual(lane["cache_reports"], 2)
        self.assertEqual(lane["tokens_cached"], 80000)
        self.assertEqual(lane["tokens_uncached"], 120000)
        self.assertEqual(lane["cache_hit_ratio"], 0.4)
        self.assertEqual(lane["cache_candidate_reports"], 2)
        self.assertIn("reports=4 cache_reports=2", "\n".join(render(summary)))

    def test_cache_candidates_exclude_tiny_probe_inputs(self) -> None:
        log = (
            "2026-10-31T00:00:01+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6-luna status=200 "
            "successful=true protocol_result=completed "
            "usage_in=500 usage_cached=0 usage_out=10 request_id=p1\n"
            "2026-10-31T00:00:02+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6-luna status=200 "
            "successful=true protocol_result=completed "
            "usage_in=100000 usage_cached=98000 usage_out=100 request_id=p2\n"
        )
        summary = summarize(parse_journal(io.StringIO(log))[0], 24)
        lane = summary["lanes"][0]
        self.assertEqual(lane["cache_hit_ratio"], 98_000 / 100_500)
        self.assertEqual(lane["cache_candidate_reports"], 1)
        self.assertEqual(lane["cache_candidate_cached"], 98_000)
        self.assertEqual(lane["cache_candidate_uncached"], 2_000)
        self.assertAlmostEqual(lane["cache_candidate_hit_ratio"], 0.98)
        self.assertIn("cache_candidates reports=1", "\n".join(render(summary)))

    def test_mixed_cache_shapes_within_one_model_are_not_hidden(self) -> None:
        """A provider-contract change cannot lower a lane ratio without a warning."""

        log = (
            "2026-10-31T00:00:01+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6-luna status=200 "
            "successful=true protocol_result=completed "
            "usage_in=100000 usage_cached=80000 usage_out=10 request_id=p1\n"
            "2026-10-31T00:00:02+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6-luna status=200 "
            "successful=true protocol_result=completed "
            "usage_in=20000 usage_cached=80000 usage_out=10 request_id=p2\n"
        )
        summary = summarize(parse_journal(io.StringIO(log))[0], 24)
        lane = summary["lanes"][0]
        self.assertEqual(lane["cache_accounting_mixed_models"], ["gpt-6-luna"])
        self.assertTrue(
            any(
                "cache_usage_shape_mixed_models=gpt-6-luna" in warning
                for warning in summary["warnings"]
            )
        )
        self.assertIn("mixed_accounting_models=gpt-6-luna", "\n".join(render(summary)))

    def test_pairs_start_and_result_and_keeps_aggregates_only(self) -> None:
        records, starts = parse_journal(io.StringIO(LOG))
        self.assertEqual(starts, 3)
        self.assertEqual(len(records), 3)
        self.assertEqual(records[0]["stream_duration_s"], 4.0)
        self.assertEqual(records[0]["first_text_ms"], 1200)
        self.assertEqual(records[1]["stream_duration_s"], 2.0)
        self.assertIsNone(records[2]["stream_duration_s"])
        summary = summarize(records, 24, starts)
        self.assertEqual(summary["records"], 3)
        names = {lane["lane_model"] for lane in summary["lanes"]}
        self.assertIn("chatgpt-oauth/gpt-6-luna", names)
        self.assertIn("workbuddy-oauth/deepseek-v4.1-flash", names)
        self.assertIn("zhipu-coding-plan/glm-5.3-flash", names)
        gpt = next(
            lane
            for lane in summary["lanes"]
            if lane["lane_model"] == "chatgpt-oauth/gpt-6-luna"
        )
        self.assertEqual(gpt["completed"], 1)
        self.assertEqual(gpt["capacity"], 0)
        self.assertEqual(gpt["header_completed_p50_ms"], 1000.0)
        self.assertEqual(gpt["total_duration_p50_s"], 4.0)
        self.assertAlmostEqual(gpt["sse_bytes_per_s_p50"], 10_000 / 2.997)
        self.assertEqual(gpt["first_text_reports"], 1)
        workbuddy = next(
            lane
            for lane in summary["lanes"]
            if lane["lane_model"] == "workbuddy-oauth/deepseek-v4.1-flash"
        )
        self.assertEqual(workbuddy["capacity"], 1)
        rendered = "\n".join(render(summary))
        self.assertNotIn("request_id", rendered)
        self.assertNotIn("r1", rendered)
        self.assertIn("sse_bytes_per_s", rendered)

    def test_peak_window_and_tiny_sse(self) -> None:
        lines = []
        for index in range(16):
            lines.append(
                f"2026-10-31T00:00:{index:02d}+00:00 host python3[1]: "
                f"INFO lane_admit lane=workbuddy-oauth "
                f"model=deepseek-v4.1-flash waited_ms=0 request_id=r{index}"
            )
            lines.append(
                f"2026-10-31T00:00:{index:02d}+00:00 host python3[1]: "
                f"INFO upstream_result lane=workbuddy-oauth "
                f"model=deepseek-v4.1-flash status=200 capacity=false "
                f"successful=true protocol_result=completed "
                f"upstream_header_ms=100 upstream_first_byte_ms=101 "
                f"sse_bytes=100 sse_events=2 sse_inspection_complete=true "
                f"request_id=r{index}"
            )
        records, _ = parse_journal(lines)
        summary = summarize(records, 24)
        lane = summary["lanes"][0]
        self.assertEqual(lane["peak_60s"], 16)
        self.assertEqual(lane["admit_peak_60s"], 16)
        self.assertEqual(lane["tiny_sse_completed"], 16)
        self.assertTrue(
            any("community 14003 range" in item for item in summary["warnings"])
        )
        self.assertTrue(
            any(
                "tiny_sse_non_tool_completed=16" in item for item in summary["warnings"]
            )
        )

        tool_records, _ = parse_journal(
            f"{line} sse_text_finish=tool_use" for line in lines
        )
        tool_summary = summarize(tool_records, 24)
        tool_lane = tool_summary["lanes"][0]
        self.assertEqual(tool_lane["tiny_sse_completed"], 16)
        self.assertEqual(tool_lane["tiny_sse_tool_call_completed"], 16)
        self.assertFalse(
            any(
                "tiny_sse_non_tool_completed" in item
                for item in tool_summary["warnings"]
            )
        )

    def test_completed_peak_does_not_invent_an_admission_burst(self) -> None:
        """Long requests can finish together even when admissions are bounded."""

        lines = []
        for index in range(16):
            admitted_seconds = index * 6
            admitted_minute = admitted_seconds // 60
            admitted_second = admitted_seconds % 60
            lines.append(
                f"2026-10-31T00:{admitted_minute:02d}:{admitted_second:02d}"
                f"+00:00 host py[1]: "
                f"INFO lane_admit lane=workbuddy-oauth "
                f"model=deepseek-v4.1-flash waited_ms=0 request_id=r{index}"
            )
            result_second = index // 2
            result_fraction = 0 if index % 2 == 0 else 5
            lines.append(
                f"2026-10-31T00:02:{result_second:02d}.{result_fraction}"
                f"+00:00 host py[1]: INFO upstream_result lane=workbuddy-oauth "
                f"model=deepseek-v4.1-flash status=200 capacity=false "
                f"successful=true protocol_result=completed "
                f"upstream_header_ms=100 upstream_first_byte_ms=101 "
                f"sse_bytes=2000 sse_events=10 sse_inspection_complete=true "
                f"request_id=r{index}"
            )
        records, _ = parse_journal(lines)
        summary = summarize(records, 24)
        lane = summary["lanes"][0]
        self.assertEqual(lane["peak_60s"], 16)
        # A half-open [T, T+60s) rolling window excludes the :60 boundary
        # even when those requests complete at :00.0 and :07.5.
        self.assertEqual(lane["admit_peak_60s"], 10)
        self.assertFalse(
            any("community 14003 range" in item for item in summary["warnings"])
        )

    def test_slow_turn_attribution_separates_queue_upstream_and_decode(
        self,
    ) -> None:
        """A total-duration tail must identify the stage that actually stalled."""

        def result(
            request: str,
            second: int,
            waited: int,
            header: int,
        ) -> str:
            return (
                f"2026-10-31T00:00:{second:02d}+00:00 host py[1]: "
                "INFO upstream_result "
                f"lane=chatgpt-oauth model=gpt-6-luna status=200 "
                f"capacity=false waited_ms={waited} successful=true "
                f"protocol_result=completed upstream_header_ms={header} "
                f"upstream_first_byte_ms={header + 1} "
                "sse_bytes=10000 sse_events=20 sse_terminal_seen=true "
                f"sse_inspection_complete=true request_id={request}\n"
            )

        log = (
            "2026-10-31T00:00:00+00:00 host py[1]: INFO http request_id=q\n"
            "2026-10-31T00:00:00+00:00 host py[1]: INFO http request_id=u\n"
            "2026-10-31T00:00:00+00:00 host py[1]: INFO http request_id=d\n"
            "2026-10-31T00:00:00+00:00 host py[1]: INFO lane_admit "
            "lane=chatgpt-oauth model=gpt-6-luna waited_ms=0 request_id=u\n"
            "2026-10-31T00:00:00+00:00 host py[1]: INFO lane_admit "
            "lane=chatgpt-oauth model=gpt-6-luna waited_ms=0 request_id=d\n"
            + result("u", 10, 0, 8000)
            + "2026-10-31T00:00:10+00:00 host py[1]: INFO lane_admit "
            "lane=chatgpt-oauth model=gpt-6-luna waited_ms=10000 request_id=q\n"
            + result("q", 13, 10000, 1000)
            + result("d", 31, 0, 1000)
        )
        records, _ = parse_journal(io.StringIO(log))
        self.assertEqual(records[2]["stream_duration_s"], 31.0)
        self.assertEqual(records[2]["first_output_ms"], 1001)
        self.assertEqual(records[2]["decode_ms"], 29999)
        lane = summarize(records, 24)["lanes"][0]
        self.assertEqual(
            lane["slow_5s_attribution"],
            {"queue": 1, "upstream": 1, "decode": 1},
        )
        self.assertEqual(lane["first_output_p50_ms"], 8001)
        rendered = "\n".join(render(summarize(records, 24)))
        self.assertIn("slow_5s=queue:1,upstream:1,decode:1", rendered)

    def test_reports_empty_and_truncated_text_without_counting_reasoning_as_text(
        self,
    ) -> None:
        """Explicit canary dumps classify prose, truncation, and hidden reasoning."""

        lane = "workbuddy-oauth/deepseek-v4.1-flash"
        origins = (
            f"{lane}:empty",
            f"{lane}:truncated",
            f"{lane}:reasoning_only",
        )
        lines = [
            (
                "2026-10-31T00:00:05+00:00 host py[1]: INFO upstream_result "
                "lane=workbuddy-oauth model=deepseek-v4.1-flash status=200 "
                "capacity=false waited_ms=2 successful=true "
                "protocol_result=completed upstream_header_ms=1000 "
                "upstream_first_byte_ms=1001 sse_bytes=100 sse_events=5 "
                "sse_inspection_complete=true usage_in=1000 "
                "usage_cached=800 usage_out=100 request_id=r\n"
            )
        ]
        data = summarize(parse_journal(lines)[0], 24, origins=origins)
        lane_data = data["lanes"][0]
        self.assertEqual(lane_data["output_origins"], 3)
        self.assertEqual(lane_data["empty_text_completed"], 1)
        self.assertEqual(lane_data["truncated_text_completed"], 1)
        self.assertEqual(lane_data["reasoning_only_completed"], 1)
        warnings = "\n".join(data["warnings"])
        self.assertIn("empty_text_completed=1", warnings)
        self.assertIn("truncated_text_completed=1", warnings)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            dumps = {
                "empty.dump": (
                    "=== REQUEST BODY ===\n"
                    '{"type":"response.completed","finish_reason":"stop"}\n'
                    "=== RESPONSE ===\n"
                    '{"type":"response.output_text.done","text":""}\n'
                    '{"type":"response.completed","finish_reason":"stop"}\n'
                ),
                "truncated.dump": (
                    'data: {"choices":[{"delta":{"content":"part"},"finish_reason":"length"}]}\n'
                ),
                "reasoning.dump": (
                    "=== RESPONSE ===\n"
                    'data: {"type":"response.completed","response":'
                    '{"usage":{"output_tokens":4}}}\n'
                ),
                "text.dump": (
                    'data: {"type":"response.output_text.done","text":"OK"}\n'
                ),
            }
            files = []
            for name, content in dumps.items():
                path = root / name
                path.write_text(content, encoding="utf-8")
                files.append((lane, path))
            read_origins = origins_from_dumps(files)
            self.assertEqual(
                read_origins[lane],
                ("empty", "truncated", "reasoning_only", "output"),
            )
            observed = summarize(
                parse_journal(lines)[0],
                24,
                origins=tuple(
                    f"{label}:{state}"
                    for label, states in read_origins.items()
                    for state in states
                ),
            )["lanes"][0]
        self.assertEqual(observed["empty_text_completed"], 1)
        self.assertEqual(observed["truncated_text_completed"], 1)
        self.assertEqual(observed["reasoning_only_completed"], 1)
        self.assertEqual(observed["text_output_completed"], 1)

    def test_admission_text_finish_field_marks_empty_and_truncated_text(
        self,
    ) -> None:
        lines = [
            "2026-10-31T00:00:05+00:00 h p[1]: INFO upstream_result "
            "lane=workbuddy-oauth model=deepseek-v4.1-flash status=200 "
            "waited_ms=0 successful=true protocol_result=completed "
            "upstream_header_ms=100 request_id=empty sse_text_finish=empty_text\n",
            "2026-10-31T00:00:06+00:00 h p[1]: INFO upstream_result "
            "lane=workbuddy-oauth model=deepseek-v4.1-flash status=200 "
            "waited_ms=0 successful=true protocol_result=completed "
            "upstream_header_ms=100 request_id=truncated "
            "sse_text_finish=max_output_tokens\n",
            "2026-10-31T00:00:07+00:00 h p[1]: INFO upstream_result "
            "lane=workbuddy-oauth model=deepseek-v4.1-flash status=200 "
            "waited_ms=0 successful=true protocol_result=completed "
            "upstream_header_ms=100 request_id=tool "
            "sse_text_finish=tool_calls\n",
            "2026-10-31T00:00:08+00:00 h p[1]: INFO upstream_result "
            "lane=workbuddy-oauth model=deepseek-v4.1-flash status=200 "
            "waited_ms=0 successful=true protocol_result=completed "
            "upstream_header_ms=100 request_id=reasoning "
            "sse_text_finish=reasoning_only\n",
        ]
        lane = summarize(parse_journal(lines)[0], 24)["lanes"][0]
        self.assertEqual(lane["empty_text_completed"], 1)
        self.assertEqual(lane["truncated_text_completed"], 1)
        self.assertEqual(lane["tool_call_completed"], 1)
        self.assertEqual(lane["reasoning_only_completed"], 1)

    def test_origin_label_does_not_bleed_to_longer_model_name(self) -> None:
        labels = ("chatgpt-oauth/gpt-6-luna:output",)
        data = summarize(
            parse_journal(
                [
                    "2026-10-31T00:00:05+00:00 h p[1]: INFO upstream_result "
                    "lane=chatgpt-oauth model=gpt-6-luna-long status=200 "
                    "waited_ms=0 successful=true protocol_result=completed "
                    "upstream_header_ms=1 request_id=r\n"
                ]
            )[0],
            24,
            origins=labels,
        )
        self.assertEqual(data["lanes"][0]["output_origins"], 0)

    def test_origin_path_uses_last_colon_for_windows_drive(self) -> None:
        parsed = MODULE["_origin_files"](
            ["chatgpt-oauth/gpt-6-luna:C:\\temp\\response.dump"]
        )
        self.assertEqual(parsed[0][0], "chatgpt-oauth/gpt-6-luna")
        self.assertEqual(str(parsed[0][1]), r"C:\temp\response.dump")

    def test_estimates_decode_tokens_per_second(self) -> None:
        log = (
            "2026-10-31T00:00:00+00:00 host py[1]: INFO http request_id=r1\n"
            "2026-10-31T00:00:00+00:00 host py[1]: INFO lane_admit "
            "lane=chatgpt-oauth model=gpt-6-luna waited_ms=0 request_id=r1\n"
            "2026-10-31T00:00:04+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6-luna status=200 capacity=false "
            "waited_ms=0 successful=true protocol_result=completed "
            "upstream_header_ms=1000 upstream_first_byte_ms=1000 "
            "sse_bytes=1000 sse_events=10 sse_inspection_complete=true "
            "sse_terminal_seen=true "
            "usage_in=1000 usage_cached=800 usage_out=100 request_id=r1\n"
        )
        records, _ = parse_journal(io.StringIO(log))
        summary = summarize(records, 24)
        lane = summary["lanes"][0]
        self.assertEqual(lane["output_rate_reports"], 1)
        self.assertAlmostEqual(lane["output_tokens_per_s_p50"], 100.0 / 3.0)
        rendered = "\n".join(render(summary))
        self.assertIn("output_tokens_per_s", rendered)
        self.assertIn("uncached=200", rendered)

    def test_passthrough_sse_header_follows_upstream_wait(self) -> None:
        log = (
            "2026-11-28T00:00:10+00:00 host py[1]: INFO http request_id=r1\n"
            "2026-11-28T00:00:13+00:00 host py[1]: INFO upstream_result "
            "lane=passthrough model=gpt-6.2-astra status=200 waited_ms=0 "
            "protocol_result=completed upstream_header_ms=10000 "
            "upstream_first_byte_ms=10100 sse_events=10 "
            "sse_inspection_complete=true sse_terminal_seen=true "
            "usage_out=58 request_id=r1\n"
        )
        records, _ = parse_journal(io.StringIO(log))
        lane = summarize(records, 24)["lanes"][0]
        self.assertEqual(lane["total_duration_p50_s"], 13.0)
        self.assertEqual(lane["decode_ms_p50"], 2900.0)
        self.assertAlmostEqual(lane["output_tokens_per_s_p50"], 20.0)

    def test_output_rate_excludes_stream_queue_and_ttfb(self) -> None:
        """A queued SSE turn is not decoded at thousands of tokens/s."""

        log = (
            "2026-10-31T00:00:00+00:00 host py[1]: INFO http request_id=r1\n"
            "2026-10-31T00:00:05+00:00 host py[1]: INFO lane_admit "
            "lane=workbuddy-oauth model=deepseek-v4.1-flash waited_ms=5000 "
            "request_id=r1\n"
            "2026-10-31T00:00:16+00:00 host py[1]: INFO upstream_result "
            "lane=workbuddy-oauth model=deepseek-v4.1-flash status=200 "
            "capacity=false waited_ms=5000 successful=true "
            "protocol_result=completed upstream_header_ms=4000 "
            "upstream_first_byte_ms=4000 first_text_ms=4500 "
            "sse_bytes=1000 sse_events=10 "
            "sse_inspection_complete=true sse_terminal_seen=true "
            "usage_in=1000 usage_out=70 "
            "request_id=r1\n"
        )
        records, _ = parse_journal(io.StringIO(log))
        summary = summarize(records, 24)
        lane = summary["lanes"][0]
        self.assertEqual(lane["total_duration_p50_s"], 16.0)
        self.assertEqual(lane["first_output_p50_ms"], 9000.0)
        self.assertEqual(lane["first_text_p50_ms"], 4500.0)
        self.assertEqual(lane["first_text_with_queue_p50_ms"], 9500.0)
        self.assertEqual(lane["first_text_with_queue_p90_ms"], 9500.0)
        self.assertEqual(lane["first_text_with_queue_reports"], 1)
        self.assertEqual(lane["decode_ms_p50"], 7000.0)
        self.assertEqual(lane["output_rate_reports"], 1)
        self.assertAlmostEqual(lane["output_tokens_per_s_p50"], 10.0)

    def test_rejection_only_window_reports_local_reasons_without_upstream_traffic(
        self,
    ) -> None:
        log = (
            "2026-10-31T00:00:01+00:00 host py[1]: INFO lane_reject "
            "lane=workbuddy-oauth model=deepseek-v4.1-flash reason=model_cooldown "
            "retry_after=18 waited_ms=0 request_id=private_request\n"
        )
        output = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(log)), redirect_stdout(output):
            self.assertEqual(main(["--json"]), 0)

        result = json.loads(output.getvalue())
        self.assertEqual(result["records"], 0)
        self.assertEqual(result["lanes"], [])
        self.assertEqual(
            result["admission_rejections"],
            [
                {
                    "lane": "workbuddy-oauth",
                    "model": "deepseek-v4.1-flash",
                    "reason": "model_cooldown",
                    "count": 1,
                }
            ],
        )
        self.assertNotIn("private_request", output.getvalue())
        self.assertIn(
            "local_reject workbuddy-oauth/deepseek-v4.1-flash "
            "reason=model_cooldown count=1",
            render(result),
        )

    def test_non_sse_reports_total_time_without_fabricating_output_rate(self) -> None:
        """A buffered response has queue and delivery timing but no token stream."""

        log = (
            "2026-10-31T00:00:01+00:00 host py[1]: INFO lane_admit "
            "lane=workbuddy-oauth model=deepseek-v4.1-flash waited_ms=1000 "
            "request_id=r1\n"
            "2026-10-31T00:00:04+00:00 host py[1]: INFO http request_id=r1\n"
            "2026-10-31T00:00:12+00:00 host py[1]: INFO upstream_result "
            "lane=workbuddy-oauth model=deepseek-v4.1-flash status=200 "
            "capacity=false waited_ms=1000 successful=true "
            "protocol_result=completed upstream_header_ms=3000 "
            "upstream_first_byte_ms=3000 sse_bytes=0 sse_events=0 "
            "sse_inspection_complete=na usage_in=1000 usage_out=6 "
            "request_id=r1\n"
        )
        records, _ = parse_journal(io.StringIO(log))
        summary = summarize(records, 24)
        lane = summary["lanes"][0]
        self.assertEqual(lane["total_duration_p50_s"], 12.0)
        self.assertEqual(lane["first_output_p50_ms"], 4000.0)
        self.assertIsNone(lane["first_text_with_queue_p50_ms"])
        self.assertEqual(lane["first_text_with_queue_reports"], 0)
        self.assertEqual(lane["output_rate_reports"], 0)
        self.assertIsNone(lane["output_tokens_per_s_p50"])

    def test_single_frame_stream_has_no_fabricated_output_rate(self) -> None:
        """A one-frame completion has no inner decode interval to measure."""

        log = (
            "2026-10-31T00:00:00+00:00 host py[1]: INFO lane_admit "
            "lane=chatgpt-oauth model=gpt-6.1-sol waited_ms=2 "
            "request_id=r1\n"
            "2026-10-31T00:00:05+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6.1-sol status=200 capacity=false "
            "waited_ms=0 successful=true protocol_result=completed "
            "upstream_header_ms=5400 upstream_first_byte_ms=5400 sse_bytes=40 "
            "sse_events=1 sse_inspection_complete=true sse_terminal_seen=true "
            "usage_in=100 usage_out=10 request_id=r1\n"
        )
        records, _ = parse_journal(io.StringIO(log))
        lane = summarize(records, 24)["lanes"][0]
        self.assertEqual(lane["token_reports"], 1)
        self.assertEqual(lane["output_rate_reports"], 0)
        self.assertIsNone(lane["output_tokens_per_s_p50"])

    def test_provider_reported_zero_cost_is_not_treated_as_free_capacity(
        self,
    ) -> None:
        log = (
            "2026-10-31T00:00:04+00:00 host py[1]: INFO upstream_result "
            "lane=workbuddy-oauth model=deepseek-v4.1-flash status=200 "
            "waited_ms=0 successful=true protocol_result=completed "
            "upstream_header_ms=100 upstream_first_byte_ms=101 "
            "usage_in=1000 usage_cached=800 usage_out=100 "
            "usage_cost_usd=0.00000000 request_id=r1\n"
        )
        summary = summarize(parse_journal(io.StringIO(log))[0], 24)
        lane = summary["lanes"][0]
        self.assertEqual(lane["cost_reports"], 1)
        self.assertEqual(lane["cost_usd"], 0.0)
        self.assertEqual(lane["zero_cost_reports"], 1)
        self.assertTrue(
            any("zero_cost_reports=1" in warning for warning in summary["warnings"])
        )

    def test_flags_material_cache_cold_lane(self) -> None:
        lines = []
        for index in range(10):
            lines.append(
                f"2026-10-31T00:00:{index:02d}+00:00 host py[1]: "
                f"INFO upstream_result lane=chatgpt-oauth "
                f"model=gpt-5.6-luna status=200 capacity=false "
                f"successful=true protocol_result=completed "
                f"upstream_header_ms=100 upstream_first_byte_ms=101 "
                f"usage_in=120000 usage_cached=0 usage_out=100 "
                f"request_id=r{index}"
            )
        records, _ = parse_journal(lines)
        summary = summarize(records, 24)
        self.assertTrue(
            any(
                "cache_candidate_hit_ratio=0.00 across 10 requests with >= "
                "20000-token prompts" in warning
                for warning in summary["warnings"]
            )
        )

    def test_flags_moderately_low_cache_after_enough_samples(self) -> None:
        lines = []
        for index in range(10):
            lines.append(
                f"2026-10-31T00:00:{index:02d}+00:00 host py[1]: "
                f"INFO upstream_result lane=chatgpt-oauth "
                f"model=gpt-5.6-luna status=200 capacity=false "
                f"successful=true protocol_result=completed "
                f"upstream_header_ms=100 upstream_first_byte_ms=101 "
                f"usage_in=120000 usage_cached=48000 usage_out=100 "
                f"request_id=r{index}"
            )
        summary = summarize(parse_journal(lines)[0], 24)
        self.assertTrue(
            any(
                "cache_candidate_hit_ratio=0.40 across 10 requests with >= "
                "20000-token prompts "
                "(review threshold 0.50)" in warning
                for warning in summary["warnings"]
            )
        )

    def test_distinguishes_cross_model_switch_from_same_model_cache_hit(
        self,
    ) -> None:
        lines = [
            "2026-10-31T00:00:01+00:00 host py[1]: INFO upstream_result "
            "lane=antigravity-oauth model=gemini-4-neon-xhigh status=200 "
            "capacity=false successful=true protocol_result=completed "
            "upstream_header_ms=100 upstream_first_byte_ms=101 "
            "usage_in=200000 usage_cached=190000 usage_out=100 "
            "request_id=p0 client_request_hash=parent123456",
        ]
        for index in range(7):
            lines.append(
                f"2026-10-31T00:00:{index + 2:02d}+00:00 host py[1]: "
                f"INFO upstream_result lane=chatgpt-oauth "
                f"model=gpt-6-luna status=200 capacity=false "
                f"successful=true protocol_result=completed "
                f"upstream_header_ms=100 upstream_first_byte_ms=101 "
                f"usage_in=250000 usage_cached=6000 usage_out=100 "
                f"request_id=sw{index} client_request_hash=parent123456"
            )
            lines.append(
                f"2026-10-31T00:00:{index + 20:02d}+00:00 host py[1]: "
                f"INFO upstream_result lane=antigravity-oauth "
                f"model=gemini-4-neon-xhigh status=200 capacity=false "
                f"successful=true protocol_result=completed "
                f"upstream_header_ms=100 upstream_first_byte_ms=101 "
                f"usage_in=250000 usage_cached=240000 usage_out=100 "
                f"request_id=gm{index} client_request_hash=parent123456"
            )
        for index in range(3):
            lines.append(
                f"2026-10-31T00:01:{index:02d}+00:00 host py[1]: "
                f"INFO upstream_result lane=chatgpt-oauth "
                f"model=gpt-6-luna status=200 capacity=false "
                f"successful=true protocol_result=completed "
                f"upstream_header_ms=100 upstream_first_byte_ms=101 "
                f"usage_in=100000 usage_cached={0 if index == 0 else 95000} "
                f"usage_out=100 request_id=lu{index} "
                f"client_request_hash=lunasess1234"
            )
        summary = summarize(parse_journal(lines)[0], 24)
        luna = next(
            item
            for item in summary["lanes"]
            if item["lane_model"] == "chatgpt-oauth/gpt-6-luna"
        )
        self.assertEqual(luna["cache_model_switch_candidate_reports"], 7)
        self.assertEqual(luna["cache_same_model_candidate_reports"], 2)
        self.assertAlmostEqual(luna["cache_same_model_candidate_hit_ratio"], 0.95)
        self.assertTrue(
            any(
                "same_model_continuation_hit_ratio=0.95 across 2 same-model turns "
                "(cross_model_switch_turns=7)" in warning
                for warning in summary["warnings"]
            )
        )

    def test_distinguishes_mixed_model_conv_parallel_subagents_from_single_model_conv(
        self,
    ) -> None:
        lines = [
            "2026-10-31T00:00:01+00:00 host py[1]: INFO upstream_result "
            "lane=antigravity-oauth model=gemini-4-neon-xhigh status=200 "
            "capacity=false successful=true protocol_result=completed "
            "upstream_header_ms=100 upstream_first_byte_ms=101 "
            "usage_in=200000 usage_cached=190000 usage_out=100 "
            "request_id=p0 client_request_hash=mixedconv123",
        ]
        for index in range(7):
            lines.append(
                f"2026-10-31T00:00:{index + 2:02d}+00:00 host py[1]: "
                f"INFO upstream_result lane=chatgpt-oauth "
                f"model=gpt-6-luna status=200 capacity=false "
                f"successful=true protocol_result=completed "
                f"upstream_header_ms=100 upstream_first_byte_ms=101 "
                f"usage_in=250000 usage_cached=6000 usage_out=100 "
                f"request_id=mx{index} client_request_hash=mixedconv123"
            )
        for index in range(3):
            lines.append(
                f"2026-10-31T00:01:{index:02d}+00:00 host py[1]: "
                f"INFO upstream_result lane=chatgpt-oauth "
                f"model=gpt-6-luna status=200 capacity=false "
                f"successful=true protocol_result=completed "
                f"upstream_header_ms=100 upstream_first_byte_ms=101 "
                f"usage_in=100000 usage_cached={0 if index == 0 else 95000} "
                f"usage_out=100 request_id=ded{index} "
                f"client_request_hash=pureluna1234"
            )
        summary = summarize(parse_journal(lines)[0], 24)
        luna = next(
            item
            for item in summary["lanes"]
            if item["lane_model"] == "chatgpt-oauth/gpt-6-luna"
        )
        self.assertEqual(luna["cache_single_model_conv_candidate_reports"], 3)
        self.assertEqual(luna["cache_mixed_model_conv_candidate_reports"], 7)
        self.assertAlmostEqual(
            luna["cache_single_model_conv_candidate_hit_ratio"],
            190000 / 300000,
        )
        self.assertTrue(
            any(
                "single_model_conversation_hit_ratio=0.63 across 3 "
                "dedicated-session turns (mixed_model_conversation_turns=7)" in warning
                for warning in summary["warnings"]
            )
        )

    def test_does_not_flag_low_cache_from_small_sample(self) -> None:
        lines = []
        for index in range(9):
            lines.append(
                f"2026-10-31T00:00:{index:02d}+00:00 host py[1]: "
                f"INFO upstream_result lane=chatgpt-oauth "
                f"model=gpt-5.6-luna status=200 capacity=false "
                f"successful=true protocol_result=completed "
                f"upstream_header_ms=100 upstream_first_byte_ms=101 "
                f"usage_in=200000 usage_cached=0 usage_out=100 "
                f"request_id=r{index}"
            )
        summary = summarize(parse_journal(lines)[0], 24)
        self.assertFalse(
            any("cache_hit_ratio=" in warning for warning in summary["warnings"])
        )

    def test_natural_metrics_exclude_health_probes(self) -> None:
        """Cold, tiny, or slow health probes must not distort user traffic."""

        log = (
            "2026-10-31T00:00:01+00:00 host py[1]: INFO lane_probe "
            "lane=chatgpt-oauth model=gpt-6-luna request_id=probe\n"
            "2026-10-31T00:00:10+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6-luna status=200 capacity=false "
            "waited_ms=9000 successful=true protocol_result=completed "
            "upstream_header_ms=9000 upstream_first_byte_ms=9001 "
            "sse_bytes=10 sse_events=1 sse_inspection_complete=true "
            "usage_in=1000 usage_cached=0 usage_out=1 request_id=probe\n"
            "2026-10-31T00:00:20+00:00 host py[1]: INFO upstream_result "
            "lane=chatgpt-oauth model=gpt-6-luna status=200 capacity=false "
            "waited_ms=1 successful=true protocol_result=completed "
            "upstream_header_ms=100 upstream_first_byte_ms=101 "
            "sse_bytes=100 sse_events=5 sse_inspection_complete=true "
            "usage_in=1000 usage_cached=900 usage_out=100 request_id=natural\n"
        )
        records, _ = parse_journal(io.StringIO(log))
        self.assertEqual(sum(record["probe"] for record in records), 1)

        lane = summarize(records, 24)["lanes"][0]
        self.assertEqual(lane["requests"], 2)
        self.assertEqual(lane["natural_requests"], 1)
        self.assertEqual(lane["probe_requests"], 1)
        self.assertEqual(lane["completed"], 1)
        self.assertEqual(lane["token_reports"], 1)
        self.assertEqual(lane["tokens_input"], 1000)
        self.assertEqual(lane["tokens_cached"], 900)
        self.assertAlmostEqual(lane["cache_hit_ratio"], 0.9)
        self.assertEqual(lane["header_completed_p50_ms"], 100.0)
        self.assertEqual(lane["first_output_p50_ms"], 102.0)

    def test_json_mode_writes_parseable_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "journal.log"
            path.write_text(LOG, encoding="utf-8")
            output = io.StringIO()
            with redirect_stdout(output):
                code = main(["--file", str(path), "--json"])
        self.assertEqual(code, 0)
        parsed = json.loads(output.getvalue())
        self.assertEqual(parsed["records"], 3)

    def test_remote_transfer_uses_private_temp_and_preserves_failure(self) -> None:
        remote = cast(Any, MODULE["_analyse_remotely"])
        staged = cast(Any, MODULE["staged_remote_source"])
        staged_source = staged(
            Path(__file__).parents[1] / "scripts/cpa_natural_traffic_audit.py"
        )
        compile(staged_source, "staged-audit.py", "exec")
        bootstrap_check = cast(Any, MODULE["staged_remote_bootstrap_check"])
        self.assertEqual(
            bootstrap_check(
                Path(__file__).parents[1] / "scripts/cpa_natural_traffic_audit.py"
            ),
            "STAGED_BOOTSTRAP_PARSE_OK",
        )
        # The guarded import remains in the local entrypoint; the generated
        # remote upload must stay independent of the operator's checkout.
        self.assertNotIn(
            str(Path(__file__).parents[1]).encode(),
            staged_source,
        )
        commands: list[str] = []

        # Execute the generated upload from a different temporary directory,
        # with only its own embedded bootstrap available. This catches a
        # compile-only regression and accidental imports from this checkout.
        with tempfile.TemporaryDirectory() as isolated:
            upload = Path(isolated) / "cpa-natural-traffic-upload.py"
            upload.write_bytes(staged_source)
            journal = (
                "2026-11-12T10:00:00.000000+0800 host cpa-admission[1]: "
                "upstream_result request_id=rt1 lane=chatgpt-oauth "
                "model=gpt-6-luna status=200 capacity=false successful=true "
                "protocol_result=completed sse_terminal_seen=false "
                "sse_inspection_complete=na waited_ms=0 "
                "upstream_header_ms=50 upstream_first_byte_ms=20 sse_events=0\n"
            )
            isolated_env = os.environ.copy()
            isolated_env.pop("PYTHONPATH", None)
            executed = subprocess.run(
                [sys.executable, str(upload), "--remote", "--hours", "24", "--json"],
                input=journal,
                capture_output=True,
                text=True,
                cwd=isolated,
                env=isolated_env,
                check=False,
                timeout=10,
            )
            self.assertEqual(executed.returncode, 0, executed.stderr)
            self.assertEqual(json.loads(executed.stdout)["records"], 1)

        def capture(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            commands.append(args[args.index("--command") + 1])
            response = kwargs.get("stdout")
            if isinstance(response, io.TextIOBase):
                response.write('{"records": 0}\n')
            # stderr must travel on a separate channel: merging it into the
            # response file used to break json.loads below on ssh warnings.
            self.assertIs(kwargs.get("stderr"), subprocess.PIPE)
            self.assertIn("--command-hard-timeout", args)
            self.assertIn("900", args)
            self.assertEqual(kwargs.get("timeout"), 930)
            return subprocess.CompletedProcess(
                args, 0, None if isinstance(response, io.TextIOBase) else "", ""
            )

        with mock.patch("subprocess.run", side_effect=capture):
            code, output, remote_stderr = remote("bwg", 24)
        self.assertEqual(code, 0)
        self.assertEqual(remote_stderr, "")
        self.assertEqual(output, '{"records": 0}\n')
        command = commands[-1]
        upload = cast(Any, MODULE["_remote_upload_command"])(
            (
                Path(__file__).parents[1] / "scripts/cpa_natural_traffic_audit.py"
            ).read_bytes()
        )
        self.assertLess(len(upload), 32767)
        self.assertIn("umask 077", command)
        self.assertIn("mktemp /tmp/cpa-natural-traffic.", command)
        self.assertIn('rm -f -- "$tmp"', command)
        self.assertIn("journalctl -u cpa-admission", command)
        self.assertIn("--remote", command)

    def test_remote_transfer_uses_explicit_cn_journal_unit(self) -> None:
        remote = cast(Any, MODULE["_analyse_remotely"])
        commands: list[str] = []

        def capture(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            commands.append(args[args.index("--command") + 1])
            kwargs["stdout"].write('{"records": 0}\n')
            return subprocess.CompletedProcess(args, 0, None, "")

        with mock.patch("subprocess.run", side_effect=capture):
            self.assertEqual(remote("aliyun", 24, "cpa-admission-cn")[0], 0)
        self.assertIn("journalctl -u cpa-admission-cn --since", commands[0])

    def test_cli_passes_explicit_journal_unit_to_remote(self) -> None:
        main = cast(Any, MODULE["main"])
        with mock.patch.dict(
            main.__globals__,
            {"_analyse_remotely": mock.Mock(return_value=(0, '{"records": 0}', ""))},
        ):
            remote = main.__globals__["_analyse_remotely"]
            with mock.patch("sys.stdout", new=io.StringIO()):
                self.assertEqual(
                    main(
                        [
                            "--ssh-profile",
                            "aliyun",
                            "--journal-unit",
                            "cpa-admission-cn",
                            "--json",
                        ]
                    ),
                    0,
                )
            remote.assert_called_once_with("aliyun", 24.0, "cpa-admission-cn")

    def test_remote_journal_unit_rejects_shell_and_pattern_syntax(self) -> None:
        remote = cast(Any, MODULE["_analyse_remotely"])
        parser = cast(Any, MODULE["build_parser"])()
        for unit in ("", "-x", "foo;id", "foo bar", "foo$(id)", "foo*", "foo\nbar"):
            with self.subTest(unit=unit):
                with mock.patch("subprocess.run") as run:
                    with self.assertRaises(argparse.ArgumentTypeError):
                        remote("aliyun", 24, unit)
                    run.assert_not_called()
                with mock.patch("sys.stderr", new=io.StringIO()):
                    with self.assertRaises(SystemExit):
                        parser.parse_args(["--journal-unit", unit])

    def test_remote_transfer_preserves_a_failing_router_process(self) -> None:
        remote = cast(Any, MODULE["_analyse_remotely"])

        def failure(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            response = kwargs.get("stdout")
            if isinstance(response, io.TextIOBase):
                response.write("router failed\n")
            return subprocess.CompletedProcess(args, 5, None, "banner warning\n")

        with mock.patch("subprocess.run", side_effect=failure):
            code, output, remote_stderr = remote("bwg", 24)
        self.assertEqual(code, 5)
        self.assertIn("router failed", output)
        self.assertNotIn("banner warning", output)
        self.assertIn("banner warning", remote_stderr)

    def test_remote_transfer_has_a_local_wall_clock_timeout(self) -> None:
        remote = cast(Any, MODULE["_analyse_remotely"])
        with mock.patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired(["ssh_tool.py"], 930),
        ):
            code, output, stderr = remote("bwg", 24)
        self.assertEqual(code, 2)
        self.assertEqual(output, "")
        self.assertIn("hard timeout", stderr)

    def test_usage_aggregation_ignores_unreported_requests(self) -> None:
        """A lane with no usage reports must render na, not a fabricated zero."""

        records = [
            {
                "lane": "zhipu-coding-plan",
                "model": "glm-5.3",
                "status": 200,
                "capacity": False,
                "successful": True,
                "protocol_result": "completed",
                "waited_ms": 1,
                "header_ms": 500,
                "first_byte_ms": 500,
                "sse_bytes": 10,
                "sse_events": 2,
                "sse_inspection": "true",
                "terminal_seen": True,
                "usage_in": None,
                "usage_cached": None,
                "usage_out": None,
                "usage_cost_usd": None,
                "result_ts": datetime(2026, 10, 31, tzinfo=timezone.utc),
                "stream_duration_s": 1.0,
            }
        ]
        summary = summarize(records, 24)
        lane = summary["lanes"][0]
        self.assertEqual(lane["token_reports"], 0)
        self.assertIsNone(lane["tokens_input"])
        self.assertIsNone(lane["cache_hit_ratio"])
        rendered = "\n".join(render(summary))
        self.assertIn("cache_hit_ratio=na", rendered)

    def test_main_uses_lossy_console_safe_output(self) -> None:
        console = TextIOWrapper(BytesIO(), encoding="cp936", newline="")
        with mock.patch.object(sys, "stdout", console):
            self.assertEqual(main(["--file", str(Path(__file__)), "--hours", "1"]), 0)
        console.flush()
        self.assertIn(
            "coverage", console.buffer.getvalue().decode("cp936", errors="replace")
        )

    def test_multi_model_lane_burst_warns_and_aliyun_defaults_to_cn_unit(self) -> None:
        base = datetime(2026, 12, 31, 10, 0, 0, tzinfo=timezone.utc)
        records = []
        for idx, model in enumerate(("deepseek-v4.1-flash-wb", "glm-5.3-flash-wb")):
            for offset in range(7):
                ts = base.replace(second=idx * 10 + offset)
                records.append(
                    {
                        "lane": "workbuddy-oauth",
                        "model": model,
                        "status": 200,
                        "capacity": False,
                        "successful": True,
                        "protocol_result": "completed",
                        "waited_ms": 1,
                        "header_ms": 200,
                        "first_byte_ms": 200,
                        "sse_bytes": 2000,
                        "sse_events": 10,
                        "sse_inspection": "true",
                        "terminal_seen": True,
                        "usage_in": 1000,
                        "usage_cached": 800,
                        "usage_out": 50,
                        "usage_cost_usd": None,
                        "admission_ts": ts,
                        "result_ts": ts,
                        "stream_duration_s": 0.5,
                    }
                )
        summary = summarize(records, 1.0)
        self.assertTrue(
            any(
                "workbuddy-oauth/* lane_admit_peak_60s=14" in item
                for item in summary["warnings"]
            )
        )
        with mock.patch.dict(
            main.__globals__,
            {"_analyse_remotely": mock.MagicMock(return_value=(0, "{}\n", ""))},
        ):
            remote = main.__globals__["_analyse_remotely"]
            with mock.patch("sys.stdout", new=io.StringIO()):
                self.assertEqual(main(["--ssh-profile", "aliyun", "--json"]), 0)
            remote.assert_called_once_with("aliyun", 24.0, "cpa-admission-cn")


if __name__ == "__main__":
    unittest.main()
