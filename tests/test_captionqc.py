import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from captionqc.cli import main
from captionqc.core import (
    Cue,
    apply_safe_fixes,
    build_report,
    check_cues,
    parse_captions,
    parse_timestamp,
    render_captions,
    render_html,
    render_json,
)

SRT = """1
00:00:01,000 --> 00:00:03,500
Bem-vindo ao curso.

2
00:00:04,000 --> 00:00:05,000
Frase longa demais para um segundo só de tela aqui.
"""

VTT = """WEBVTT

NOTE comentário ignorado

intro
00:01.000 --> 00:03.500 align:center
Bem-vindo <b>ao</b> curso.
"""


class TestParsing(unittest.TestCase):
    def test_parse_srt(self):
        cues = parse_captions(SRT, "srt")
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0].start_ms, 1000)
        self.assertEqual(cues[0].duration_ms, 2500)
        self.assertEqual(cues[0].lines, ["Bem-vindo ao curso."])

    def test_parse_vtt_skips_note_and_strips_settings(self):
        cues = parse_captions(VTT, "vtt")
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].visible_text, "Bem-vindo ao curso.")

    def test_parse_timestamp_formats(self):
        self.assertEqual(parse_timestamp("01:02:03,250"), 3_723_250)
        self.assertEqual(parse_timestamp("02:03.5"), 123_500)

    def test_invalid_block_raises(self):
        with self.assertRaises(ValueError):
            parse_captions("sem tempo aqui", "srt")


class TestChecks(unittest.TestCase):
    def codes(self, cues):
        return [i.code for r in check_cues(cues) for i in r.issues]

    def test_clean_cue_is_ok(self):
        reports = check_cues([Cue(1, 0, 2500, ["Tudo certo por aqui."])])
        self.assertEqual(reports[0].status, "ok")

    def test_high_cps_is_error(self):
        cue = Cue(1, 0, 1000, ["Frase longa demais para um segundo só de tela aqui."])
        self.assertIn("cps_too_high", self.codes([cue]))

    def test_overlap_is_error_and_short_gap_is_warning(self):
        cues = [Cue(1, 0, 2000, ["Um."]), Cue(2, 1500, 4000, ["Dois."]),
                Cue(3, 4040, 6500, ["Três."])]
        codes = self.codes(cues)
        self.assertIn("overlap", codes)
        self.assertIn("gap_too_short", codes)

    def test_long_line_and_many_lines(self):
        cue = Cue(1, 0, 9000, ["x" * 60, "linha dois", "linha três", "linha quatro"])
        codes = self.codes([cue])
        self.assertIn("line_too_long", codes)
        self.assertIn("too_many_lines", codes)

    def test_empty_and_invalid_duration(self):
        codes = self.codes([Cue(1, 1000, 1000, [])])
        self.assertIn("empty_text", codes)
        self.assertIn("invalid_duration", codes)

    def test_out_of_order_warning(self):
        cues = [Cue(1, 5000, 7000, ["Depois."]), Cue(2, 1000, 3000, ["Antes."])]
        self.assertIn("out_of_order", self.codes(cues))


class TestFixes(unittest.TestCase):
    def test_sort_spacing_and_overlap_trim(self):
        cues = [Cue(1, 5000, 8000, ["  Depois   aqui. "]),
                Cue(2, 1000, 6000, ["Antes."])]
        fixed, notes = apply_safe_fixes(cues)
        self.assertEqual([c.start_ms for c in fixed], [1000, 5000])
        # Overlap trimmed leaving the 80 ms minimum gap, not a 0 ms gap.
        self.assertEqual(fixed[0].end_ms, 4920)
        self.assertEqual(fixed[1].lines, ["Depois aqui."])
        self.assertTrue(notes)

    def test_overlap_trim_falls_back_to_zero_gap_when_gap_does_not_fit(self):
        # Leaving 80 ms would keep only 420 ms (< 500 ms floor), so the end
        # falls back to the next cue's start instead of over-trimming.
        cues = [Cue(1, 4500, 6000, ["Um."]), Cue(2, 5000, 8000, ["Dois."])]
        fixed, _ = apply_safe_fixes(cues)
        self.assertEqual(fixed[0].end_ms, 5000)

    def test_unfixable_overlap_is_reported_not_forced(self):
        cues = [Cue(1, 1000, 3000, ["Um."]), Cue(2, 1000, 4000, ["Dois."])]
        fixed, notes = apply_safe_fixes(cues)
        self.assertEqual(fixed[0].end_ms, 3000)
        self.assertTrue(any("não corrigida" in n for n in notes))

    def test_render_roundtrip_srt_and_vtt(self):
        cues = parse_captions(SRT, "srt")
        again = parse_captions(render_captions(cues, "srt"), "srt")
        self.assertEqual([(c.start_ms, c.end_ms) for c in again],
                         [(c.start_ms, c.end_ms) for c in cues])
        vtt = render_captions(cues, "vtt")
        self.assertTrue(vtt.startswith("WEBVTT"))


class TestReportsAndCli(unittest.TestCase):
    def test_json_and_html_reports(self):
        reports = check_cues(parse_captions(SRT, "srt"))
        report = build_report("demo.srt", "srt", reports)
        data = json.loads(render_json(report))
        self.assertEqual(data["summary"]["total_cues"], 2)
        self.assertEqual(data["summary"]["status"], "error")
        page = render_html(report)
        self.assertIn("CaptionQC", page)
        self.assertIn("Bem-vindo ao curso.", page)

    def test_html_escapes_caption_text(self):
        reports = check_cues([Cue(1, 0, 2500, ["<script>alert(1)</script>"])])
        page = render_html(build_report("x.srt", "srt", reports))
        self.assertNotIn("<script>alert(1)</script>", page)

    def test_cli_exit_codes_and_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "demo.srt"
            src.write_text(SRT, encoding="utf-8")
            out_json, out_html, out_fix = (Path(tmp) / n for n in ("r.json", "r.html", "fix.srt"))
            code = main([str(src), "--json", str(out_json),
                         "--html", str(out_html), "--fix", str(out_fix)])
            self.assertEqual(code, 1)  # CPS error present
            self.assertTrue(out_json.exists() and out_html.exists() and out_fix.exists())

            clean = Path(tmp) / "clean.vtt"
            clean.write_text(VTT, encoding="utf-8")
            self.assertEqual(main([str(clean)]), 0)
            self.assertEqual(main([str(Path(tmp) / "missing.srt")]), 2)


if __name__ == "__main__":
    unittest.main()
