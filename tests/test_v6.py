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
    Thresholds,
    apply_drift_correction,
    apply_safe_fixes,
    apply_segmented_drift_correction,
    build_compare_report,
    build_report,
    check_cues,
    compare_captions,
    format_timestamp,
    parse_captions,
    render_captions,
    render_csv,
    render_html,
    render_rhythm_csv,
    render_sarif,
)

ROOT = Path(__file__).resolve().parents[1]


def make_srt(rows):
    blocks = []
    for i, (start, end, text) in enumerate(rows, start=1):
        blocks.append(
            f"{i}\n{format_timestamp(start, 'srt')} --> "
            f"{format_timestamp(end, 'srt')}\n{text}"
        )
    return "\n\n".join(blocks) + "\n"


def cut_pair():
    reference = [
        (i * 30_000 + 2_000, i * 30_000 + 4_500, f"Fala número {i + 1}.")
        for i in range(12)
    ]
    source = [
        (start + (400 if i < 6 else -4_600),
         end + (400 if i < 6 else -4_600), text)
        for i, (start, end, text) in enumerate(reference)
    ]
    return make_srt(source), make_srt(reference)


class TestSegmentedDrift(unittest.TestCase):
    def test_cut_is_detected_and_corrected(self):
        source_text, reference_text = cut_pair()
        source = parse_captions(source_text, "srt")
        reference = parse_captions(reference_text, "srt")
        summary = compare_captions(source, reference)["summary"]
        model = summary["segmented_drift_model"]
        self.assertTrue(model["correctable"])
        self.assertEqual(len(model["segments"]), 2)
        self.assertEqual(model["jumps_ms"], [-5_000])
        self.assertFalse(summary["drift_model"]["correctable"])
        fixed, notes = apply_segmented_drift_correction(source, model)
        self.assertIn("segmentada", notes[0])
        after = compare_captions(fixed, reference)["summary"]
        self.assertEqual(after["counts"]["ok"], 12)

    def test_gradual_drift_is_not_segmented(self):
        reference = [
            (i * 30_000 + 2_000, i * 30_000 + 4_500, f"Fala {i}.")
            for i in range(12)
        ]
        source = [
            (round(start * 1.005 + 300), round(end * 1.005 + 300), text)
            for start, end, text in reference
        ]
        summary = compare_captions(
            parse_captions(make_srt(source), "srt"),
            parse_captions(make_srt(reference), "srt"),
        )["summary"]
        self.assertFalse(summary["segmented_drift_model"]["correctable"])
        self.assertTrue(summary["drift_model"]["correctable"])
        self.assertEqual(summary["drift_model"]["confidence"], "high")

    def test_small_jump_or_few_pairs_refused(self):
        reference = [
            (i * 30_000 + 2_000, i * 30_000 + 4_500, f"Fala {i}.")
            for i in range(12)
        ]
        source = [
            (start + (0 if i < 6 else -300),
             end + (0 if i < 6 else -300), text)
            for i, (start, end, text) in enumerate(reference)
        ]
        model = compare_captions(
            parse_captions(make_srt(source), "srt"),
            parse_captions(make_srt(reference), "srt"),
        )["summary"]["segmented_drift_model"]
        self.assertFalse(model["correctable"])
        few_source, few_reference = cut_pair()
        few = compare_captions(
            parse_captions(few_source, "srt")[:6],
            parse_captions(few_reference, "srt")[:6],
        )["summary"]["segmented_drift_model"]
        self.assertFalse(few["correctable"])
        cues, notes = apply_segmented_drift_correction(
            parse_captions(few_source, "srt"), few
        )
        self.assertIn("não aplicada", notes[0])
        self.assertEqual(cues[0].start_ms, 2_400)

    def test_cli_segmented_fix_and_flag_rules(self):
        source_text, reference_text = cut_pair()
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "corte.srt"
            ref = Path(tmp) / "ref.srt"
            out = Path(tmp) / "fixed.srt"
            src.write_text(source_text, encoding="utf-8")
            ref.write_text(reference_text, encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                code = main([
                    str(src), "--compare", str(ref),
                    "--fix", str(out), "--fix-segmented-drift",
                ])
            self.assertEqual(code, 1)
            fixed = parse_captions(out.read_text(encoding="utf-8"), "srt")
            after = compare_captions(
                fixed, parse_captions(reference_text, "srt")
            )["summary"]
            self.assertEqual(after["counts"]["ok"], 12)
            with redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    main([str(src), "--fix-segmented-drift"])
                with self.assertRaises(SystemExit):
                    main([
                        str(src), "--compare", str(ref), "--fix", str(out),
                        "--fix-drift", "--fix-segmented-drift",
                    ])

    def test_examples_segmented(self):
        source = parse_captions(
            (ROOT / "examples" / "corte-removido.srt").read_text("utf-8"), "srt"
        )
        reference = parse_captions(
            (ROOT / "examples" / "referencia-corte.srt").read_text("utf-8"), "srt"
        )
        model = compare_captions(source, reference)["summary"][
            "segmented_drift_model"
        ]
        self.assertTrue(model["correctable"])
        self.assertEqual(model["jumps_ms"], [-5_000])


class TestDriftConfidence(unittest.TestCase):
    def test_three_pairs_never_correctable(self):
        source = make_srt([
            (1_000, 2_000, "Um."), (2_000, 3_000, "Dois."),
            (3_000, 4_000, "Três."),
        ])
        reference = make_srt([
            (1_000, 2_000, "Um."), (2_500, 3_500, "Dois."),
            (4_000, 5_000, "Três."),
        ])
        model = compare_captions(
            parse_captions(source, "srt"), parse_captions(reference, "srt")
        )["summary"]["drift_model"]
        self.assertEqual(model["confidence"], "low")
        self.assertFalse(model["correctable"])
        _, notes = apply_drift_correction(parse_captions(source, "srt"), model)
        self.assertIn("confiança insuficiente", notes[0])

    def test_short_span_not_correctable(self):
        rows = [(i * 2_000 + 1_000, i * 2_000 + 2_500, f"Fala {i}.")
                for i in range(6)]
        source = [(round(a * 1.01), round(b * 1.01), t) for a, b, t in rows]
        model = compare_captions(
            parse_captions(make_srt(source), "srt"),
            parse_captions(make_srt(rows), "srt"),
        )["summary"]["drift_model"]
        self.assertFalse(model["correctable"])


class TestTtmlHead(unittest.TestCase):
    def test_head_and_root_attrs_preserved(self):
        content = (ROOT / "examples" / "demo.ttml").read_text("utf-8")
        cues = parse_captions(content, "ttml")
        out = render_captions(cues, "ttml")
        self.assertIn("<head>", out)
        self.assertIn('tts:fontSize="150%"', out)
        self.assertIn('tts:origin="10% 80%"', out)
        self.assertIn('xml:lang="pt-BR"', out)
        again = parse_captions(out, "ttml")
        self.assertEqual(
            [(c.start_ms, c.end_ms, c.lines, c.style, c.speaker) for c in again],
            [(c.start_ms, c.end_ms, c.lines, c.style, c.speaker) for c in cues],
        )
        self.assertIn("<head>", render_captions(again, "ttml"))

    def test_no_head_still_renders_plain(self):
        cues = parse_captions(
            "<tt xmlns='http://www.w3.org/ns/ttml'><body><div>"
            "<p begin='1s' end='3s'>Olá</p></div></body></tt>",
            "ttml",
        )
        out = render_captions(cues, "ttml")
        self.assertNotIn("<head>", out)
        self.assertEqual(parse_captions(out, "ttml")[0].lines, ["Olá"])

    def test_prefixed_head_and_cp1252_declaration(self):
        content = (
            '<?xml version="1.0" encoding="ISO-8859-1"?>\n'
            '<tt:tt xmlns:tt="http://www.w3.org/ns/ttml" '
            'xmlns:tts="http://www.w3.org/ns/ttml#styling">'
            "<tt:head><tt:styling>"
            '<tt:style xml:id="x" tts:color="red"/>'
            "</tt:styling></tt:head>"
            "<tt:body><tt:div>"
            '<tt:p begin="1s" end="3s" style="x">Coração</tt:p>'
            "</tt:div></tt:body></tt:tt>"
        )
        cues = parse_captions(content, "ttml")
        out = render_captions(cues, "ttml")
        self.assertIn("<tt:head>", out)
        self.assertIn('tts:color="red"', out)
        self.assertEqual(parse_captions(out, "ttml")[0].lines, ["Coração"])


class TestAuditFixes(unittest.TestCase):
    def test_unreadable_single_file_reports_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.srt"
            bad.write_text("isto não é legenda", encoding="utf-8")
            for flag in ("--html", "--rhythm-csv", "--csv", "--sarif", "--json"):
                out = Path(tmp) / ("out" + flag)
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    code = main([str(bad), flag, str(out)])
                self.assertEqual(code, 2, flag)
                self.assertTrue(out.exists(), flag)
            self.assertIn("Não foi possível ler",
                          (Path(tmp) / "out--html").read_text("utf-8"))

    def test_fix_dir_collision_and_overwrite_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("a", "b"):
                (root / name).mkdir()
                (root / name / "aula.srt").write_text(
                    make_srt([(1_000, 3_000, name)]), encoding="utf-8"
                )
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    main([
                        str(root / "a" / "aula.srt"),
                        str(root / "b" / "aula.srt"),
                        "--fix-dir", str(root / "out"),
                    ])
                with self.assertRaises(SystemExit):
                    main([
                        str(root / "a" / "aula.srt"),
                        "--fix-dir", str(root / "a"),
                    ])
            self.assertIn("\na\n", (root / "a" / "aula.srt").read_text())

    def test_split_long_keeps_ass_override_tags(self):
        ass = (
            "[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, "
            "MarginV, Effect, Text\n"
            "Dialogue: 0,0:00:01.00,0:00:11.00,Default,,0,0,0,,"
            "{\\pos(100,100)\\fad(200,200)}Esta é uma frase bem longa para "
            "dividir aqui. E esta é a segunda parte também longa o bastante.\n"
        )
        cues = parse_captions(ass, "ass")
        fixed, notes = apply_safe_fixes(cues, split_long=True)
        self.assertEqual(len(fixed), 1)
        self.assertIn("\\pos(100,100)", fixed[0].lines[0])
        self.assertFalse(any("dividida" in note for note in notes))

    def test_ass_soft_break_and_text_not_last(self):
        ass = (
            "[Events]\n"
            "Format: Start, End, Text, Style\n"
            "Dialogue: 0:00:01.00,0:00:03.00,Olá, mundo,Default\n"
            "Dialogue: 0:00:04.00,0:00:06.00,um\\ndois\\Ntrês,Default\n"
        )
        cues = parse_captions(ass, "ass")
        self.assertEqual(cues[0].lines, ["Olá, mundo"])
        self.assertEqual(cues[0].style, "Default")
        self.assertEqual(cues[1].lines, ["um dois", "três"])
        again = parse_captions(render_captions(cues, "ass"), "ass")
        self.assertEqual([c.lines for c in again], [c.lines for c in cues])

    def test_cp1252_file_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legenda.srt"
            path.write_bytes(
                make_srt([(1_000, 3_000, "Olá, coração!")]).encode("cp1252")
            )
            out = Path(tmp) / "report.json"
            with redirect_stdout(io.StringIO()):
                code = main([str(path), "--json", str(out)])
            self.assertEqual(code, 0)
            report = json.loads(out.read_text("utf-8"))
            self.assertEqual(report["cues"][0]["lines"], ["Olá, coração!"])

    def test_csv_formula_neutralized(self):
        thresholds = Thresholds(max_chars_per_minute_warning=1)
        cues = parse_captions(
            make_srt([(1_000, 3_000, "=2+2 teste"),
                      (4_000, 6_000, "@soma teste"),
                      (7_000, 9_000, "-menos teste")]),
            "srt",
        )
        report = build_report(
            "=cmd", "srt", check_cues(cues, thresholds), thresholds
        )
        csv_text = render_csv(report)
        self.assertIn("'=cmd", csv_text)
        self.assertIn("'=2+2 teste", csv_text)
        self.assertIn("'@soma teste", csv_text)
        self.assertIn("'-menos teste", csv_text)
        self.assertIn("rhythm_too_high", csv_text)
        compare = build_compare_report(
            "a.srt", "srt", cues, "b.srt", "srt", cues
        )
        self.assertIn("'=2+2 teste", render_csv(compare))

    def test_duration_mismatch_affects_status(self):
        source = parse_captions(
            make_srt([(1_000, 3_100, "Um texto aqui")]), "srt"
        )
        reference = parse_captions(
            make_srt([(1_900, 2_200, "Um texto aqui")]), "srt"
        )
        comparison = compare_captions(
            source, reference, tolerance_ms=1_000, error_ms=1_000
        )
        pair = comparison["pairs"][0]
        self.assertIn(
            "duration_mismatch", [issue["code"] for issue in pair["issues"]]
        )
        self.assertEqual(pair["status"], "warning")
        self.assertEqual(comparison["summary"]["status"], "warning")
        self.assertEqual(comparison["summary"]["counts"]["warning"], 1)

    def test_sarif_start_line_everywhere(self):
        thresholds = Thresholds(max_chars_per_minute_warning=1)
        cues = parse_captions(
            make_srt([(1_000, 1_200, "rápida demais aqui mesmo")]), "srt"
        )
        report = build_report(
            "x.srt", "srt", check_cues(cues, thresholds), thresholds
        )
        sarif = json.loads(render_sarif(report))
        results = sarif["runs"][0]["results"]
        self.assertTrue(results)
        for result in results:
            region = result["locations"][0]["physicalLocation"]["region"]
            self.assertEqual(region["startLine"], 2)
        compare = build_compare_report(
            "x.srt", "srt", cues, "y.srt", "srt",
            parse_captions(make_srt([(9_000, 11_000, "outra fala")]), "srt"),
        )
        sarif = json.loads(render_sarif(compare))
        for result in sarif["runs"][0]["results"]:
            region = result["locations"][0]["physicalLocation"]["region"]
            self.assertGreaterEqual(region["startLine"], 1)

    def test_source_lines(self):
        cues = parse_captions(
            (ROOT / "examples" / "demo.ttml").read_text("utf-8"), "ttml"
        )
        self.assertEqual([cue.source_line for cue in cues], [17, 18, 19, 20])
        ass = parse_captions(
            (ROOT / "examples" / "demo.ass").read_text("utf-8"), "ass"
        )
        self.assertTrue(all(cue.source_line > 1 for cue in ass))
        sbv = parse_captions(
            (ROOT / "examples" / "demo.sbv").read_text("utf-8"), "sbv"
        )
        self.assertEqual(sbv[0].source_line, 1)
        self.assertGreater(sbv[1].source_line, 1)

    def test_render_helpers_on_unreadable(self):
        report = {"source": "bad.srt", "format": "srt", "error": "lixo"}
        self.assertIn("Não foi possível ler", render_html(report))
        self.assertEqual(len(render_rhythm_csv(report).splitlines()), 1)
        self.assertIn("unreadable", render_csv(report))
        sarif = json.loads(render_sarif(report))
        region = sarif["runs"][0]["results"][0]["locations"][0][
            "physicalLocation"
        ]["region"]
        self.assertEqual(region["startLine"], 1)


class TestVersion(unittest.TestCase):
    def test_version_is_6(self):
        self.assertEqual(__version__, "6.0.0")


if __name__ == "__main__":
    unittest.main()
