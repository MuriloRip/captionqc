import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from captionqc import __version__
from captionqc.cli import main
from captionqc.core import (
    Cue,
    Thresholds,
    apply_safe_fixes,
    build_report,
    check_cues,
    parse_captions,
    parse_timestamp,
)


class TestVersionAndThresholds(unittest.TestCase):
    def test_version_is_3_0_0_everywhere(self):
        root = Path(__file__).resolve().parents[1]
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")
        self.assertIn(f'version = "{__version__}"', (root / "pyproject.toml").read_text())
        self.assertIn("## [4.0.0]", (root / "CHANGELOG.md").read_text())
        report = build_report("x.srt", "srt", check_cues([Cue(1, 0, 2000, ["Ok."])]))
        self.assertEqual(report["version"], __version__)

    def test_invalid_threshold_relationships_are_rejected(self):
        with self.assertRaises(ValueError):
            Thresholds(max_cps_warning=30, max_cps_error=25)
        with self.assertRaises(ValueError):
            Thresholds(min_gap_ms=-1)
        with self.assertRaises(ValueError):
            Thresholds(max_cps_warning=float("nan"))


class TestParsingEdges(unittest.TestCase):
    def test_vtt_requires_header(self):
        with self.assertRaisesRegex(ValueError, "WEBVTT"):
            parse_captions("00:01.000 --> 00:02.000\nOi.\n", "vtt")

    def test_invalid_seconds_and_minutes_are_rejected(self):
        with self.assertRaises(ValueError):
            parse_timestamp("00:00:60,000")
        with self.assertRaises(ValueError):
            parse_timestamp("00:60:00,000")

    def test_timing_line_must_start_with_timestamp(self):
        with self.assertRaises(ValueError):
            parse_captions("lixo 00:00:01,000 --> 00:00:02,000\nOi.\n", "srt")

    def test_note_prefix_does_not_swallow_cue_identifier(self):
        content = """WEBVTT

NOTES
00:01.000 --> 00:03.000
Oi.
"""
        cues = parse_captions(content, "vtt")
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].visible_text, "Oi.")

    def test_tag_only_line_does_not_inflate_visible_text(self):
        cue = Cue(1, 0, 2000, ["Oi", "<b></b>", "tudo bem"])
        self.assertEqual(cue.visible_text, "Oi tudo bem")
        self.assertEqual(cue.char_count, len("Oi tudo bem"))


class TestFixEdges(unittest.TestCase):
    def test_spacing_fix_preserves_markup_attributes(self):
        cues = [Cue(1, 0, 2000, ['<font  color="#fff">Oi   mundo</font>'])]
        fixed, _ = apply_safe_fixes(cues)
        self.assertEqual(fixed[0].lines, ['<font  color="#fff">Oi mundo</font>'])


class TestCliEdges(unittest.TestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_warning_only_file_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "warn.srt"
            src.write_text(
                "1\n00:00:01,000 --> 00:00:01,800\nCurta, mas legível.\n",
                encoding="utf-8",
            )
            code, stdout, _ = self.run_main([str(src)])
            self.assertEqual(code, 0)
            self.assertIn("alertas 1", stdout)

    def test_empty_and_malformed_files_exit_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty.srt"
            empty.write_text("", encoding="utf-8")
            self.assertEqual(self.run_main([str(empty)])[0], 2)
            bad = Path(tmp) / "bad.vtt"
            bad.write_text("00:01.000 --> 00:02.000\nOi.\n", encoding="utf-8")
            self.assertEqual(self.run_main([str(bad)])[0], 2)

    def test_output_cannot_overwrite_input_or_another_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "demo.srt"
            src.write_text(
                "1\n00:00:01,000 --> 00:00:03,000\nTudo certo.\n",
                encoding="utf-8",
            )
            with self.assertRaises(SystemExit) as ctx:
                self.run_main([str(src), "--fix", str(src)])
            self.assertEqual(ctx.exception.code, 2)
            same = Path(tmp) / "same.out"
            with self.assertRaises(SystemExit) as ctx:
                self.run_main([str(src), "--json", str(same), "--html", str(same)])
            self.assertEqual(ctx.exception.code, 2)

    def test_invalid_cli_thresholds_exit_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "demo.srt"
            src.write_text(
                "1\n00:00:01,000 --> 00:00:03,000\nTudo certo.\n",
                encoding="utf-8",
            )
            with self.assertRaises(SystemExit) as ctx:
                self.run_main([str(src), "--max-cps", "30", "--max-cps-error", "25"])
            self.assertEqual(ctx.exception.code, 2)

    def test_custom_thresholds_are_reflected_in_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "demo.srt"
            report_path = Path(tmp) / "report.json"
            src.write_text(
                "1\n00:00:01,000 --> 00:00:03,000\nTudo certo.\n",
                encoding="utf-8",
            )
            code, _, _ = self.run_main(
                [str(src), "--json", str(report_path), "--max-lines", "1"]
            )
            self.assertEqual(code, 0)
            data = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(data["thresholds"]["max_lines"], 1)


if __name__ == "__main__":
    unittest.main()
