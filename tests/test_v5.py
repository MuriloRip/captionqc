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
    build_compare_batch_report,
    build_compare_report,
    build_report,
    check_cues,
    compare_captions,
    detect_format,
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


REFERENCE = make_srt([
    (2000, 4500, "Primeira fala."),
    (30000, 32500, "Segunda fala."),
    (60000, 62500, "Terceira fala."),
    (120000, 122500, "Quarta fala."),
    (180000, 182500, "Quinta fala."),
])
# offset = 300 ms + 0,5% do tempo: deriva de 300 ms/min
DRIFTED = make_srt([
    (round(a * 1.005 + 300), round(b * 1.005 + 300), text)
    for a, b, text in [
        (2000, 4500, "Primeira fala."),
        (30000, 32500, "Segunda fala."),
        (60000, 62500, "Terceira fala."),
        (120000, 122500, "Quarta fala."),
        (180000, 182500, "Quinta fala."),
    ]
])

TTML = """<?xml version="1.0" encoding="UTF-8"?>
<tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttp="http://www.w3.org/ns/ttml#parameter"
    ttp:frameRate="25" xml:lang="pt-BR">
  <body>
    <div begin="1s">
      <p xml:id="a" begin="0.5s" end="3s" style="padrao" region="baixo">Olá <span>mundo</span><br/>segunda linha</p>
      <p begin="00:00:05:12" dur="2s">Em quadros</p>
      <p begin="10s" dur="1500ms">Offset</p>
    </div>
  </body>
</tt>
"""

SBV = """0:00:01.000,0:00:03.500
Olá[br]mundo

0:00:04.000,0:00:06.000
Segunda fala
em duas linhas
"""

ASS_STYLED = """[Script Info]
Title: Meu filme
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Georgia,44,&H00F0F0F0,&H0000FFFF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,3,1,2,30,30,40,1
Style: Placa,Impact,60,&H0000D7FF,&H0000FFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,4,2,8,10,10,20,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:03.50,Default,Maria,0,0,0,,Olá, mundo!
Dialogue: 0,0:00:05.50,0:00:08.00,Placa,,0,0,0,,{\\pos(960,80)}Capítulo 1

[Fonts]
fontname: Georgia
"""


class TestDriftCorrection(unittest.TestCase):
    def test_model_recovers_intercept_and_slope(self):
        report = build_compare_report(
            "d.srt", "srt", parse_captions(DRIFTED, "srt"),
            "r.srt", "srt", parse_captions(REFERENCE, "srt"),
        )
        model = report["summary"]["drift_model"]
        self.assertTrue(model["correctable"])
        self.assertAlmostEqual(model["intercept_ms"], 300, delta=30)
        self.assertAlmostEqual(model["slope"], 0.005, delta=0.0005)
        self.assertLess(model["residual_p95_ms"], 60)

    def test_correction_aligns_better_than_median_shift(self):
        source = parse_captions(DRIFTED, "srt")
        reference = parse_captions(REFERENCE, "srt")
        model = compare_captions(source, reference)["summary"]["drift_model"]
        corrected, notes = apply_drift_correction(source, model)
        self.assertIn("escala de tempo", notes[0])
        after = compare_captions(corrected, reference)["summary"]
        self.assertEqual(after["counts"]["ok"], 5)
        self.assertLess(after["max_abs_start_offset_ms"], 60)

    def test_outlier_pair_is_rejected(self):
        rows = [
            (round(a * 1.005 + 300), round(b * 1.005 + 300), text)
            for a, b, text in [
                (2000, 4500, "Primeira fala."),
                (30000, 32500, "Segunda fala."),
                (60000, 62500, "Terceira fala."),
                (120000, 122500, "Quarta fala."),
                (180000, 182500, "Quinta fala."),
            ]
        ]
        rows[2] = (rows[2][0] + 4000, rows[2][1] + 4000, rows[2][2])
        model = compare_captions(
            parse_captions(make_srt(rows), "srt"),
            parse_captions(REFERENCE, "srt"),
        )["summary"]["drift_model"]
        self.assertGreaterEqual(model["pairs_rejected"], 1)
        self.assertAlmostEqual(model["slope"], 0.005, delta=0.001)

    def test_too_few_pairs_or_huge_slope_not_correctable(self):
        two = make_srt([(1000, 2000, "Um."), (3000, 4000, "Dois.")])
        model = compare_captions(
            parse_captions(two, "srt"), parse_captions(two, "srt")
        )["summary"]["drift_model"]
        self.assertFalse(model["correctable"])
        cues, notes = apply_drift_correction(parse_captions(two, "srt"), model)
        self.assertEqual(cues[0].start_ms, 1000)
        self.assertIn("não aplicada", notes[0])

    def test_cli_fix_drift_requires_compare_and_fix(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "d.srt"
            src.write_text(DRIFTED, encoding="utf-8")
            with redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    main([str(src), "--fix-drift"])

    def test_cli_fix_drift_writes_aligned_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "d.srt"
            ref = Path(tmp) / "r.srt"
            out = Path(tmp) / "fixed.srt"
            src.write_text(DRIFTED, encoding="utf-8")
            ref.write_text(REFERENCE, encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                code = main([
                    str(src), "--compare", str(ref),
                    "--fix", str(out), "--fix-drift",
                ])
            self.assertEqual(code, 1)  # entrada original tinha erro
            fixed = parse_captions(out.read_text(encoding="utf-8"), "srt")
            after = compare_captions(
                fixed, parse_captions(REFERENCE, "srt")
            )["summary"]
            self.assertEqual(after["counts"]["ok"], 5)


class TestTtmlSbv(unittest.TestCase):
    def test_parse_ttml_times_styles_and_spans(self):
        cues = parse_captions(TTML, "ttml")
        self.assertEqual(len(cues), 3)
        self.assertEqual((cues[0].start_ms, cues[0].end_ms), (1500, 4000))
        self.assertEqual(cues[0].lines, ["Olá mundo", "segunda linha"])
        self.assertEqual(cues[0].identifier, "a")
        self.assertEqual(cues[0].style, "padrao")
        self.assertEqual(cues[0].speaker, "baixo")
        self.assertEqual(cues[1].start_ms, 1000 + 5480)  # div 1s + 5s12f@25
        self.assertEqual(cues[2].start_ms, 11000)
        self.assertEqual(cues[2].end_ms, 12500)

    def test_ttml_errors_are_explicit(self):
        with self.assertRaises(ValueError):
            parse_captions("<tt><body><div><p begin='1s'>sem fim</p></div></body></tt>", "ttml")
        with self.assertRaises(ValueError):
            parse_captions("<html></html>", "ttml")
        with self.assertRaises(ValueError):
            parse_captions("<!DOCTYPE tt [<!ENTITY x 'y'>]><tt></tt>", "ttml")
        with self.assertRaises(ValueError):
            parse_captions("<tt><body></body></tt>", "ttml")

    def test_ttml_roundtrip(self):
        cues = parse_captions(TTML, "ttml")
        again = parse_captions(render_captions(cues, "ttml"), "ttml")
        self.assertEqual(
            [(c.start_ms, c.end_ms, c.lines, c.style) for c in again],
            [(c.start_ms, c.end_ms, c.lines, c.style) for c in cues],
        )

    def test_parse_sbv_and_br(self):
        cues = parse_captions(SBV, "sbv")
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0].lines, ["Olá", "mundo"])
        self.assertEqual(cues[1].lines, ["Segunda fala", "em duas linhas"])
        with self.assertRaises(ValueError):
            parse_captions("sem tempo aqui\ntexto\n", "sbv")
        with self.assertRaises(ValueError):
            parse_captions("0:00:99.000,0:01:00.000\ntexto\n", "sbv")

    def test_sbv_roundtrip(self):
        cues = parse_captions(SBV, "sbv")
        again = parse_captions(render_captions(cues, "sbv"), "sbv")
        self.assertEqual(
            [(c.start_ms, c.end_ms, c.lines) for c in again],
            [(c.start_ms, c.end_ms, c.lines) for c in cues],
        )

    def test_detect_new_formats(self):
        self.assertEqual(detect_format("a.ttml", ""), "ttml")
        self.assertEqual(detect_format("a.dfxp", ""), "ttml")
        self.assertEqual(detect_format("a.sbv", ""), "sbv")
        self.assertEqual(detect_format("a.xml", TTML), "ttml")
        self.assertEqual(detect_format("a.txt", SBV), "sbv")

    def test_examples_parse(self):
        for name, fmt in (("demo.ttml", "ttml"), ("demo.sbv", "sbv")):
            content = (ROOT / "examples" / name).read_text(encoding="utf-8")
            self.assertEqual(len(parse_captions(content, fmt)), 4)


class TestAssStylePreservation(unittest.TestCase):
    def test_original_styles_survive_fix(self):
        cues = parse_captions(ASS_STYLED, "ass")
        fixed, _ = apply_safe_fixes(cues)
        out = render_captions(fixed, "ass")
        self.assertIn("Style: Default,Georgia,44", out)
        self.assertIn("Style: Placa,Impact,60", out)
        self.assertIn("Title: Meu filme", out)
        self.assertIn("PlayResX: 1920", out)
        self.assertIn("[Fonts]", out)
        self.assertNotIn("Arial", out)

    def test_styles_survive_split_and_shift(self):
        cues = parse_captions(ASS_STYLED, "ass")
        from dataclasses import replace
        shifted = [replace(c, start_ms=c.start_ms + 500,
                           end_ms=c.end_ms + 500) for c in cues]
        out = render_captions(shifted, "ass")
        self.assertIn("Style: Placa,Impact,60", out)

    def test_generated_header_when_no_preamble(self):
        cues = parse_captions(
            "[Events]\nFormat: Start, End, Style, Text\n"
            "Dialogue: 0:00:01.00,0:00:03.00,Default,Olá\n",
            "ass",
        )
        out = render_captions(cues, "ass")
        self.assertIn("[V4+ Styles]", out)
        self.assertIn("Style: Default,Arial,20", out)


class TestCompareBatch(unittest.TestCase):
    def _write_tree(self, root: Path):
        origem = root / "origem"
        referencia = root / "referencia"
        (origem / "modulo").mkdir(parents=True)
        (referencia / "modulo").mkdir(parents=True)
        (origem / "modulo" / "aula.srt").write_text(DRIFTED, encoding="utf-8")
        (referencia / "modulo" / "aula.srt").write_text(REFERENCE, encoding="utf-8")
        (origem / "extra.srt").write_text(REFERENCE, encoding="utf-8")
        (referencia / "so-ref.sbv").write_text(SBV, encoding="utf-8")
        return origem, referencia

    def test_cli_compare_dir_reports_and_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            origem, referencia = self._write_tree(Path(tmp))
            out_json = Path(tmp) / "lote.json"
            with redirect_stdout(io.StringIO()) as stdout:
                code = main([
                    str(origem), "--compare-dir", str(referencia),
                    "--json", str(out_json),
                    "--csv", str(Path(tmp) / "lote.csv"),
                    "--html", str(Path(tmp) / "lote.html"),
                    "--sarif", str(Path(tmp) / "lote.sarif"),
                    "--rhythm-csv", str(Path(tmp) / "ritmo.csv"),
                ])
            self.assertEqual(code, 1)
            self.assertIn("comparação em lote", stdout.getvalue())
            report = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(report["mode"], "compare_batch")
            self.assertEqual(report["summary"]["file_counts"]["missing"], 2)
            self.assertEqual(report["summary"]["matched_pairs"], 5)
            sarif = json.loads(
                (Path(tmp) / "lote.sarif").read_text(encoding="utf-8")
            )
            self.assertEqual(sarif["version"], "2.1.0")
            self.assertTrue(sarif["runs"][0]["results"])
            self.assertIn("relative_path", (Path(tmp) / "lote.csv").read_text())
            self.assertIn("comparação de sincronia em lote",
                          (Path(tmp) / "lote.html").read_text())

    def test_cli_compare_dir_fix_dir_with_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            origem, referencia = self._write_tree(Path(tmp))
            fixed_dir = Path(tmp) / "corrigidas"
            with redirect_stdout(io.StringIO()):
                main([
                    str(origem), "--compare-dir", str(referencia),
                    "--fix-dir", str(fixed_dir), "--fix-drift",
                ])
            fixed = parse_captions(
                (fixed_dir / "modulo" / "aula.srt").read_text(encoding="utf-8"),
                "srt",
            )
            after = compare_captions(
                fixed, parse_captions(REFERENCE, "srt")
            )["summary"]
            self.assertEqual(after["counts"]["ok"], 5)

    def test_compare_batch_unreadable_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            origem, referencia = self._write_tree(Path(tmp))
            (origem / "modulo" / "aula.srt").write_text(
                "isto não é legenda", encoding="utf-8"
            )
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = main([str(origem), "--compare-dir", str(referencia)])
            self.assertEqual(code, 2)

    def test_build_compare_batch_report_statuses(self):
        compare = build_compare_report(
            "a.srt", "srt", parse_captions(REFERENCE, "srt"),
            "a.srt", "srt", parse_captions(REFERENCE, "srt"),
        )
        report = build_compare_batch_report([
            {"relative_path": "a.srt", "compare": compare},
            {"relative_path": "b.srt", "missing": "referência"},
        ])
        self.assertEqual(report["summary"]["status"], "error")
        self.assertIn("b.srt", render_csv(report))
        self.assertIn("b.srt", render_html(report))
        self.assertIn("unmatched_cue", render_sarif(report))
        self.assertIn("a.srt", render_rhythm_csv(report))


class TestRhythmAlerts(unittest.TestCase):
    def _report(self, thresholds):
        cues = parse_captions(make_srt([
            (1000, 4000, "x" * 30 + "\n" + "x" * 29),
            (5000, 8000, "y" * 30 + "\n" + "y" * 29),
            (70000, 72000, "curta"),
        ]), "srt")
        return build_report(
            "x.srt", "srt", check_cues(cues, thresholds), thresholds
        )

    def test_alert_off_by_default(self):
        report = self._report(Thresholds())
        self.assertEqual(report["summary"]["rhythm"]["alerts"], [])

    def test_chars_per_minute_warning_and_error(self):
        warning = self._report(Thresholds(max_chars_per_minute_warning=100))
        self.assertEqual(warning["summary"]["status"], "warning")
        alert = warning["summary"]["rhythm"]["alerts"][0]
        self.assertEqual(alert["minute"], 0)
        self.assertEqual(alert["value"], 120.0)
        error = self._report(Thresholds(
            max_chars_per_minute_warning=100,
            max_chars_per_minute_error=110,
        ))
        self.assertEqual(error["summary"]["status"], "error")
        self.assertIn("rhythm_too_high", render_sarif(error))
        self.assertIn("ritmo de 120", render_html(error))

    def test_cues_per_minute_alert(self):
        report = self._report(Thresholds(max_cues_per_minute_warning=1))
        metrics = {
            a["metric"] for a in report["summary"]["rhythm"]["alerts"]
        }
        self.assertEqual(metrics, {"cues_per_minute"})

    def test_invalid_rhythm_limits_rejected(self):
        with self.assertRaises(ValueError):
            Thresholds(max_chars_per_minute_warning=200,
                       max_chars_per_minute_error=100)
        with self.assertRaises(ValueError):
            Thresholds(max_cues_per_minute_warning=0)
        with self.assertRaises(ValueError):
            Thresholds(max_chars_per_minute_error=float("inf"))

    def test_cli_rhythm_error_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.srt"
            path.write_text(make_srt([(1000, 4000, "x" * 30 + "\n" + "x" * 29)]),
                            encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                code = main([str(path), "--max-chars-per-minute-error", "50"])
            self.assertEqual(code, 1)
            with redirect_stdout(io.StringIO()):
                code = main([str(path), "--max-chars-per-minute", "50"])
            self.assertEqual(code, 0)  # alerta não reprova


class TestVersion(unittest.TestCase):
    def test_version_is_at_least_5(self):
        self.assertGreaterEqual(int(__version__.split(".")[0]), 5)


if __name__ == "__main__":
    unittest.main()
