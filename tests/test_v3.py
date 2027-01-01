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
    apply_safe_fixes,
    build_batch_report,
    build_report,
    check_cues,
    parse_captions,
    render_captions,
    render_html,
    render_sarif,
)

REPEATED_CAPS = """1
00:00:01,000 --> 00:00:03,500
ESTA FRASE ESTÁ TODA EM MAIÚSCULAS.

2
00:00:04,000 --> 00:00:06,500
Esta frase está toda em maiúsculas.

3
00:00:07,000 --> 00:00:09,500
Esta frase está toda em maiúsculas.

4
00:00:10,000 --> 00:00:11,000
NASA OK
"""

LONG_SRT = """1
00:00:01,000 --> 00:00:09,000
Primeiro explicamos o problema com calma e contexto suficiente. Depois mostramos a solução completa sem correr com a leitura.
"""

LONG_NO_TIME = """1
00:00:01,000 --> 00:00:03,000
Primeiro explicamos o problema com calma e contexto suficiente. Depois mostramos a solução completa sem correr.
"""

LONG_NO_POINT = """1
00:00:01,000 --> 00:00:09,000
Uma frase muito longa sem ponto natural para separar as duas partes da legenda durante a leitura
"""


class TestNewChecks(unittest.TestCase):
    def test_repeated_consecutive_and_all_caps(self):
        reports = check_cues(parse_captions(REPEATED_CAPS, "srt"))
        codes = [[issue.code for issue in report.issues] for report in reports]
        self.assertIn("all_caps_text", codes[0])
        self.assertIn("repeated_cue", codes[1])
        self.assertIn("repeated_cue", codes[2])
        self.assertNotIn("all_caps_text", codes[3])
        self.assertEqual(reports[0].status, "warning")
        self.assertEqual(reports[2].status, "warning")

    def test_nonconsecutive_repeat_is_not_flagged(self):
        text = REPEATED_CAPS.replace(
            "Esta frase está toda em maiúsculas.\n\n4",
            "Outra fala no meio.\n\n4",
        )
        reports = check_cues(parse_captions(text, "srt"))
        self.assertNotIn(
            "repeated_cue", [issue.code for issue in reports[2].issues]
        )


class TestSarifAndBatchSummary(unittest.TestCase):
    def test_sarif_structure_rules_and_fingerprints(self):
        report = build_report(
            "demo.srt", "srt", check_cues(parse_captions(REPEATED_CAPS, "srt"))
        )
        sarif = json.loads(render_sarif(report))
        self.assertEqual(sarif["version"], "2.1.0")
        run = sarif["runs"][0]
        self.assertEqual(run["tool"]["driver"]["name"], "CaptionQC")
        self.assertEqual(run["tool"]["driver"]["version"], __version__)
        rule_ids = {rule["id"] for rule in run["tool"]["driver"]["rules"]}
        self.assertTrue({"all_caps_text", "repeated_cue"} <= rule_ids)
        self.assertTrue(run["results"])
        for result in run["results"]:
            self.assertIn(result["ruleId"], rule_ids)
            self.assertIn(result["level"], {"warning", "error"})
            location = result["locations"][0]["physicalLocation"]
            self.assertEqual(location["artifactLocation"]["uri"], "demo.srt")
            self.assertTrue(result["partialFingerprints"]["captionqc/v1"])

    def test_batch_summary_has_per_file_worst_cues(self):
        bad = build_report(
            "ruim.srt", "srt", check_cues(parse_captions(REPEATED_CAPS, "srt"))
        )
        batch = build_batch_report(
            [bad, {"source": "quebrado.vtt", "format": "vtt", "error": "sem cabeçalho"}]
        )
        summaries = batch["summary"]["file_summaries"]
        self.assertEqual(summaries[0]["source"], "ruim.srt")
        self.assertEqual(summaries[0]["status"], "warning")
        self.assertTrue(summaries[0]["worst_cues"])
        self.assertIn(
            "all_caps_text", summaries[0]["worst_cues"][0]["issue_codes"]
        )
        self.assertEqual(summaries[1]["status"], "unreadable")
        html = render_html(batch)
        self.assertIn("Resumo por arquivo", html)
        self.assertIn("Piores legendas", html)
        sarif = json.loads(render_sarif(batch))
        self.assertIn(
            "unreadable_file",
            {result["ruleId"] for result in sarif["runs"][0]["results"]},
        )


class TestSplitLong(unittest.TestCase):
    def test_split_is_opt_in_and_preserves_text_and_gap(self):
        cues = parse_captions(LONG_SRT, "srt")
        unchanged, _ = apply_safe_fixes(cues)
        self.assertEqual(len(unchanged), 1)

        fixed, notes = apply_safe_fixes(cues, split_long=True)
        self.assertEqual(len(fixed), 2)
        self.assertEqual(fixed[0].start_ms, 1000)
        self.assertEqual(fixed[1].end_ms, 9000)
        self.assertEqual(fixed[1].start_ms - fixed[0].end_ms, 80)
        self.assertGreaterEqual(fixed[0].duration_ms, 1000)
        self.assertGreaterEqual(fixed[1].duration_ms, 1000)
        self.assertTrue(all((cue.cps or 0) <= 20 for cue in fixed))
        self.assertEqual(
            " ".join(cue.visible_text for cue in fixed),
            cues[0].visible_text,
        )
        self.assertTrue(any("dividida" in note for note in notes))
        self.assertEqual(len(parse_captions(render_captions(fixed, "srt"), "srt")), 2)

    def test_split_refuses_without_time_or_natural_point(self):
        for text in (LONG_NO_TIME, LONG_NO_POINT):
            fixed, notes = apply_safe_fixes(
                parse_captions(text, "srt"), split_long=True
            )
            self.assertEqual(len(fixed), 1)
            self.assertFalse(any("dividida" in note for note in notes))

    def test_split_preserves_vtt_settings_and_avoids_duplicate_id(self):
        text = """WEBVTT

fala-longa
00:01.000 --> 00:09.000 align:center line:90%
Primeiro explicamos o problema com calma e contexto suficiente. Depois mostramos a solução completa sem correr com a leitura.
"""
        fixed, _ = apply_safe_fixes(parse_captions(text, "vtt"), split_long=True)
        self.assertEqual([cue.identifier for cue in fixed], ["fala-longa", "fala-longa-2"])
        self.assertEqual([cue.settings for cue in fixed], ["align:center line:90%"] * 2)

    def test_cli_split_requires_fix_and_sarif_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "longa.srt"
            src.write_text(LONG_SRT, encoding="utf-8")
            with self.assertRaises(SystemExit):
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    main([str(src), "--split-long"])
            fixed_path = Path(tmp) / "corrigida.srt"
            sarif_path = Path(tmp) / "relatorio.sarif"
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                code = main([
                    str(src), "--fix", str(fixed_path), "--split-long",
                    "--sarif", str(sarif_path),
                ])
            self.assertEqual(code, 1)  # relatório é da entrada original
            self.assertEqual(
                len(parse_captions(fixed_path.read_text(encoding="utf-8"), "srt")), 2
            )
            self.assertEqual(
                json.loads(sarif_path.read_text(encoding="utf-8"))["version"],
                "2.1.0",
            )
            self.assertIn("relatório SARIF", out.getvalue())


if __name__ == "__main__":
    unittest.main()
