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
    build_compare_report,
    build_report,
    check_cues,
    compare_captions,
    compute_rhythm,
    detect_format,
    format_timestamp,
    parse_captions,
    render_captions,
    render_csv,
    render_html,
    render_rhythm_csv,
    render_sarif,
)

ASS = """[Script Info]
Title: Teste
ScriptType: v4.00+

[V4+ Styles]
Format: Name, Fontname, Fontsize
Style: Default,Arial,20
Style: Placa,Arial,28

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Comment: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,nota de produção
Dialogue: 0,0:00:01.00,0:00:03.50,Default,Maria,0,0,0,,{\\pos(320,240)}Olá, mundo!\\NSegunda linha\\h aqui.
Dialogue: 0,0:00:04.00,0:00:06.00,Placa,,0,0,0,,{\\p1}m 0 0 l 10 10{\\p0}Placa da loja
"""

SSA = """[Script Info]
ScriptType: v4.00

[V4 Styles]
Format: Name, Fontname, Fontsize

[Events]
Format: Marked, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: Marked=0,0:00:01.00,0:00:03.00,Default,João,0,0,0,,Fala antiga.
"""


def make_srt(rows):
    blocks = []
    for i, (start, end, text) in enumerate(rows, start=1):
        blocks.append(
            f"{i}\n{format_timestamp(start, 'srt')} --> "
            f"{format_timestamp(end, 'srt')}\n{text}"
        )
    return "\n\n".join(blocks) + "\n"


REFERENCE = make_srt([
    (1000, 3000, "Primeira fala."),
    (4000, 6000, "Segunda fala."),
    (7000, 9000, "Terceira fala."),
    (10000, 12000, "Quarta fala."),
])


class TestAssSsa(unittest.TestCase):
    def test_parse_ass_style_speaker_override_and_comment(self):
        cues = parse_captions(ASS, "ass")
        self.assertEqual(len(cues), 2)  # Comment não vira legenda
        self.assertEqual(cues[0].style, "Default")
        self.assertEqual(cues[0].speaker, "Maria")
        self.assertEqual(cues[0].start_ms, 1000)
        self.assertEqual(cues[0].end_ms, 3500)
        self.assertEqual(
            cues[0].visible_text, "Olá, mundo! Segunda linha  aqui."
        )
        self.assertEqual(cues[1].style, "Placa")
        self.assertEqual(cues[1].visible_text, "Placa da loja")

    def test_parse_ssa_old_layout(self):
        cues = parse_captions(SSA, "ssa")
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].speaker, "João")
        self.assertEqual(cues[0].visible_text, "Fala antiga.")

    def test_detect_format_by_suffix_and_content(self):
        self.assertEqual(detect_format("a.ass", ""), "ass")
        self.assertEqual(detect_format("a.ssa", ""), "ssa")
        self.assertEqual(detect_format("a.txt", ASS), "ass")
        with self.assertRaises(ValueError):
            detect_format("a.txt", "nada aqui")

    def test_ass_errors_are_explicit(self):
        with self.assertRaises(ValueError):
            parse_captions("[Script Info]\nTitle: x\n", "ass")
        with self.assertRaises(ValueError):
            parse_captions("[Events]\nDialogue: 0,0:00:01.00\n", "ass")
        with self.assertRaises(ValueError):
            parse_captions(
                "[Events]\nFormat: Start, End\n"
                "Dialogue: 0:00:01.00,0:00:02.00\n",
                "ass",
            )
        with self.assertRaises(ValueError):
            parse_captions(
                "[Events]\nFormat: Start, End, Text\n"
                "Dialogue: 0:00:99.00,0:00:02.00,oi\n",
                "ass",
            )
        with self.assertRaises(ValueError):
            parse_captions(
                "[Events]\nFormat: Start, End, Text\n"
                "Dialogue: 0:00:01.00,oi\n",
                "ass",
            )

    def test_ass_fix_roundtrip_preserves_style_speaker_and_override(self):
        cues = parse_captions(ASS, "ass")
        fixed, _ = apply_safe_fixes(cues)
        rendered = render_captions(fixed, "ass")
        self.assertIn("[V4+ Styles]", rendered)
        self.assertIn("Style: Placa", rendered)
        again = parse_captions(rendered, "ass")
        self.assertEqual([c.style for c in again], ["Default", "Placa"])
        self.assertEqual(again[0].speaker, "Maria")
        self.assertIn("\\pos(320,240)", rendered)
        self.assertEqual(again[0].visible_text, cues[0].visible_text)

    def test_ass_fields_reach_json_csv_and_html(self):
        report = build_report("demo.ass", "ass", check_cues(parse_captions(ASS, "ass")))
        self.assertEqual(report["cues"][0]["style"], "Default")
        self.assertEqual(report["cues"][0]["speaker"], "Maria")
        self.assertIn("Maria", render_csv(report))
        self.assertIn("Placa", render_html(report))

    def test_cli_batch_collects_ass_and_ssa(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.ass").write_text(ASS, encoding="utf-8")
            (root / "b.ssa").write_text(SSA, encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                code = main([str(root)])
            self.assertEqual(code, 0)
            self.assertIn("2 arquivos", out.getvalue())


class TestCompare(unittest.TestCase):
    def test_constant_shift_is_systematic(self):
        reference = parse_captions(REFERENCE, "srt")
        shifted = make_srt([
            (1800, 3800, "Primeira fala."),
            (4800, 6800, "Segunda fala."),
            (7800, 9800, "Terceira fala."),
            (10800, 12800, "Quarta fala."),
        ])
        result = compare_captions(parse_captions(shifted, "srt"), reference)
        summary = result["summary"]
        self.assertEqual(summary["matched_pairs"], 4)
        self.assertEqual(summary["median_start_offset_ms"], 800)
        self.assertEqual(summary["suggested_shift_ms"], -800)
        self.assertTrue(summary["systematic_shift"])
        self.assertEqual(summary["counts"]["warning"], 4)
        self.assertAlmostEqual(summary["drift_ms_per_minute"], 0.0)

    def test_missing_and_extra_cues_do_not_shift_pairs(self):
        reference = parse_captions(REFERENCE, "srt")
        source = parse_captions(make_srt([
            (1800, 3800, "Primeira fala."),
            (4800, 6800, "Segunda fala."),
            (10800, 12800, "Quarta fala."),
            (14000, 16000, "Fala extra."),
        ]), "srt")
        result = compare_captions(source, reference)
        self.assertEqual(
            [(p["source_index"], p["reference_index"]) for p in result["pairs"]],
            [(1, 1), (2, 2), (3, 4)],
        )
        self.assertEqual(result["only_in_source"][0]["text"], "Fala extra.")
        self.assertEqual(result["only_in_reference"][0]["text"], "Terceira fala.")
        self.assertEqual(result["summary"]["status"], "error")

    def test_translation_aligns_by_timing(self):
        reference = parse_captions(REFERENCE, "srt")
        source = parse_captions(make_srt([
            (5000, 7000, "First line."),
            (8000, 10000, "Second line."),
            (11000, 13000, "Third line."),
            (14000, 16000, "Fourth line."),
        ]), "srt")
        result = compare_captions(source, reference)
        self.assertEqual(result["summary"]["matched_pairs"], 4)
        self.assertEqual(result["summary"]["median_start_offset_ms"], 4000)

    def test_drift_is_measured(self):
        rows_ref = [(i * 60_000 + 1000, i * 60_000 + 3000, f"Fala {i}.")
                    for i in range(5)]
        rows_src = [(start + i * 500, end + i * 500, text)
                    for i, (start, end, text) in enumerate(rows_ref)]
        result = compare_captions(
            parse_captions(make_srt(rows_src), "srt"),
            parse_captions(make_srt(rows_ref), "srt"),
        )
        self.assertAlmostEqual(result["summary"]["drift_ms_per_minute"], 500.0)
        self.assertEqual(result["summary"]["counts"]["error"], 2)

    def test_identical_files_are_ok(self):
        cues = parse_captions(REFERENCE, "srt")
        result = compare_captions(cues, parse_captions(REFERENCE, "srt"))
        self.assertEqual(result["summary"]["status"], "ok")
        self.assertEqual(result["summary"]["median_start_offset_ms"], 0)

    def test_invalid_tolerance_rejected(self):
        cues = parse_captions(REFERENCE, "srt")
        with self.assertRaises(ValueError):
            compare_captions(cues, cues, tolerance_ms=2000, error_ms=1000)

    def test_compare_reports_render_in_all_formats(self):
        reference = parse_captions(REFERENCE, "srt")
        source = parse_captions(make_srt([
            (3000, 5000, "Primeira fala."),
            (6000, 8000, "Segunda fala."),
        ]), "srt")
        report = build_compare_report(
            "origem.srt", "srt", source, "ref.srt", "srt", reference
        )
        self.assertEqual(report["mode"], "compare")
        self.assertIn("start_offset_ms", render_csv(report))
        self.assertIn("comparação de sincronia", render_html(report))
        sarif = json.loads(render_sarif(report))
        rule_ids = {r["ruleId"] for r in sarif["runs"][0]["results"]}
        self.assertIn("sync_offset", rule_ids)
        self.assertIn("unmatched_cue", rule_ids)
        rhythm_csv = render_rhythm_csv(report)
        self.assertIn("origem.srt", rhythm_csv)
        self.assertIn("ref.srt", rhythm_csv)

    def test_cli_compare_and_shift_fix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ref_path = root / "ref.srt"
            src_path = root / "origem.srt"
            fixed_path = root / "corrigida.srt"
            json_path = root / "comparacao.json"
            ref_path.write_text(REFERENCE, encoding="utf-8")
            src_path.write_text(make_srt([
                (1800, 3800, "Primeira fala."),
                (4800, 6800, "Segunda fala."),
                (7800, 9800, "Terceira fala."),
                (10800, 12800, "Quarta fala."),
            ]), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                code = main([
                    str(src_path), "--compare", str(ref_path),
                    "--json", str(json_path), "--fix", str(fixed_path),
                ])
            self.assertEqual(code, 0)  # só alertas de sincronia
            self.assertIn("deslocamento sistemático", out.getvalue())
            fixed = parse_captions(fixed_path.read_text(encoding="utf-8"), "srt")
            self.assertEqual([c.start_ms for c in fixed],
                             [1000, 4000, 7000, 10000])
            data = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(data["summary"]["median_start_offset_ms"], 800)

    def test_cli_compare_rejects_batch_and_missing_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.srt").write_text(REFERENCE, encoding="utf-8")
            with self.assertRaises(SystemExit):
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    main([str(root), "--compare", str(root / "a.srt")])
            with self.assertRaises(SystemExit):
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    main([str(root / "a.srt"), "--compare", str(root / "nada.srt")])


class TestRhythm(unittest.TestCase):
    def test_rhythm_minutes_busiest_and_silence(self):
        cues = parse_captions(make_srt([
            (1000, 3000, "Primeira fala curta."),
            (4000, 6000, "Segunda fala também curta."),
            (61_000, 64_000, "Um minuto depois, uma fala bem mais longa que as anteriores juntas."),
            (70_000, 72_000, "E outra logo em seguida."),
            (130_000, 132_000, "Depois de um silêncio grande."),
        ]), "srt")
        rhythm = compute_rhythm(check_cues(cues))
        self.assertEqual([m["cue_count"] for m in rhythm["minutes"]], [2, 2, 1])
        self.assertEqual(rhythm["busiest_minute"]["minute"], 1)
        self.assertEqual(rhythm["longest_silence"]["gap_ms"], 58_000)
        self.assertEqual(rhythm["longest_silence"]["after_cue"], 4)
        self.assertGreater(rhythm["cues_per_minute"], 0)
        self.assertLessEqual(rhythm["coverage_ratio"], 1.0)

    def test_rhythm_overlap_not_double_counted(self):
        cues = parse_captions(make_srt([
            (1000, 5000, "Uma fala longa."),
            (3000, 7000, "Outra sobreposta."),
        ]), "srt")
        rhythm = compute_rhythm(check_cues(cues))
        self.assertEqual(rhythm["speaking_ms"], 6000)
        self.assertEqual(rhythm["minutes"][0]["speaking_ms"], 6000)

    def test_rhythm_in_report_html_and_csv(self):
        report = build_report(
            "demo.srt", "srt", check_cues(parse_captions(REFERENCE, "srt"))
        )
        self.assertIn("rhythm", report["summary"])
        self.assertIn("Ritmo por minuto", render_html(report))
        csv_text = render_rhythm_csv(report)
        self.assertIn("minute", csv_text.splitlines()[0])
        self.assertIn("demo.srt,0,", csv_text)

    def test_cli_rhythm_csv_and_terminal_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "a.srt"
            rhythm_path = root / "ritmo.csv"
            src.write_text(REFERENCE, encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                code = main([str(src), "--rhythm-csv", str(rhythm_path)])
            self.assertEqual(code, 0)
            self.assertIn("ritmo:", out.getvalue())
            self.assertIn("cue_count", rhythm_path.read_text(encoding="utf-8"))


class TestVersion(unittest.TestCase):
    def test_version_is_4(self):
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")
        root = Path(__file__).resolve().parents[1]
        self.assertIn(f'version = "{__version__}"', (root / "pyproject.toml").read_text())
        self.assertIn("## [4.0.0]", (root / "CHANGELOG.md").read_text())


if __name__ == "__main__":
    unittest.main()
