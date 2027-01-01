import csv
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from captionqc.cli import main
from captionqc.core import (
    PROFILES,
    apply_safe_fixes,
    build_batch_report,
    build_report,
    check_cues,
    parse_captions,
    profile_thresholds,
    render_captions,
    render_csv,
    render_html,
)

CLEAN_SRT = """1
00:00:01,000 --> 00:00:03,500
Tudo certo por aqui.
"""

BAD_SRT = """1
00:00:01,000 --> 00:00:02,000
Frase longa demais para um segundo só de tela aqui.
"""

VTT_SETTINGS = """WEBVTT

abertura
00:01.000 --> 00:03.500 align:center position:50%
Bem-vindo ao curso.

00:04.000 --> 00:06.500 line:90%
Segunda fala.
"""


class TestProfiles(unittest.TestCase):
    def test_profiles_exist_and_are_documented(self):
        self.assertEqual(
            sorted(PROFILES), ["curso", "infantil", "padrao", "streaming"]
        )
        for profile in PROFILES.values():
            self.assertTrue(profile.description)

    def test_infantil_is_stricter_than_padrao(self):
        padrao = profile_thresholds("padrao")
        infantil = profile_thresholds("infantil")
        self.assertLess(infantil.max_cps_error, padrao.max_cps_error)
        self.assertGreater(infantil.min_duration_ms, padrao.min_duration_ms)
        self.assertLess(
            infantil.max_chars_per_line, padrao.max_chars_per_line
        )

    def test_flag_overrides_profile(self):
        thresholds = profile_thresholds("infantil", {"max_cps_error": 30.0})
        self.assertEqual(thresholds.max_cps_error, 30.0)
        self.assertEqual(
            thresholds.min_duration_ms,
            PROFILES["infantil"].thresholds.min_duration_ms,
        )

    def test_unknown_profile_raises(self):
        with self.assertRaises(ValueError):
            profile_thresholds("cinema")


class TestVttSettings(unittest.TestCase):
    def test_identifier_and_settings_are_parsed(self):
        cues = parse_captions(VTT_SETTINGS, "vtt")
        self.assertEqual(cues[0].identifier, "abertura")
        self.assertEqual(cues[0].settings, "align:center position:50%")
        self.assertIsNone(cues[1].identifier)
        self.assertEqual(cues[1].settings, "line:90%")

    def test_fix_preserves_identifier_and_settings(self):
        cues = parse_captions(VTT_SETTINGS, "vtt")
        fixed, _ = apply_safe_fixes(cues)
        rendered = render_captions(fixed, "vtt")
        self.assertIn("abertura\n00:00:01.000 --> 00:00:03.500 align:center position:50%", rendered)
        self.assertIn("line:90%", rendered)
        again = parse_captions(rendered, "vtt")
        self.assertEqual(again[0].identifier, "abertura")
        self.assertEqual(again[0].settings, "align:center position:50%")


class TestCsv(unittest.TestCase):
    def test_csv_single_file(self):
        report = build_report(
            "demo.srt", "srt", check_cues(parse_captions(BAD_SRT, "srt"))
        )
        rows = list(csv.DictReader(io.StringIO(render_csv(report))))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "demo.srt")
        self.assertEqual(rows[0]["status"], "error")
        self.assertIn("cps_too_high", rows[0]["issue_codes"])

    def test_csv_batch_includes_unreadable_row(self):
        ok = build_report(
            "ok.srt", "srt", check_cues(parse_captions(CLEAN_SRT, "srt"))
        )
        batch = build_batch_report(
            [ok, {"source": "ruim.vtt", "format": "vtt", "error": "sem cabeçalho"}]
        )
        rows = list(csv.DictReader(io.StringIO(render_csv(batch))))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["status"], "unreadable")
        self.assertEqual(rows[1]["file_error"], "sem cabeçalho")
        self.assertIn("auditoria em lote", render_html(batch))


class TestBatchCli(unittest.TestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def make_tree(self, tmp):
        root = Path(tmp) / "legendas"
        (root / "modulo1").mkdir(parents=True)
        (root / "modulo1" / "aula.srt").write_text(CLEAN_SRT, encoding="utf-8")
        (root / "intro.vtt").write_text(VTT_SETTINGS, encoding="utf-8")
        (root / "notas.txt").write_text("ignorar", encoding="utf-8")
        return root

    def test_batch_directory_aggregates_and_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_tree(tmp)
            report_path = Path(tmp) / "lote.json"
            csv_path = Path(tmp) / "lote.csv"
            code, stdout, _ = self.run_main(
                [str(root), "--json", str(report_path), "--csv", str(csv_path)]
            )
            self.assertEqual(code, 0)
            self.assertIn("lote: 2 arquivos", stdout)
            data = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(data["summary"]["files"], 2)
            self.assertEqual(data["summary"]["total_cues"], 3)
            self.assertEqual(
                [item["source"] for item in data["files"]],
                ["intro.vtt", "modulo1/aula.srt"],
            )
            rows = list(csv.DictReader(io.StringIO(csv_path.read_text())))
            self.assertEqual(len(rows), 3)

    def test_batch_with_error_exits_one_and_unreadable_exits_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_tree(tmp)
            (root / "ruim.srt").write_text(BAD_SRT, encoding="utf-8")
            self.assertEqual(self.run_main([str(root)])[0], 1)
            (root / "quebrado.vtt").write_text(
                "00:01.000 --> 00:02.000\nSem cabeçalho.\n", encoding="utf-8"
            )
            code, stdout, stderr = self.run_main([str(root)])
            self.assertEqual(code, 2)
            self.assertIn("ilegíveis 1", stdout)
            self.assertIn("quebrado.vtt", stderr)

    def test_batch_fix_dir_mirrors_paths_and_preserves_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_tree(tmp)
            fix_dir = Path(tmp) / "corrigidas"
            code, _, _ = self.run_main([str(root), "--fix-dir", str(fix_dir)])
            self.assertEqual(code, 0)
            self.assertTrue((fix_dir / "modulo1" / "aula.srt").exists())
            fixed_vtt = (fix_dir / "intro.vtt").read_text(encoding="utf-8")
            self.assertIn("align:center position:50%", fixed_vtt)
            self.assertIn("abertura", fixed_vtt)

    def test_batch_rejects_fix_and_fix_dir_inside_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_tree(tmp)
            with self.assertRaises(SystemExit) as ctx:
                self.run_main([str(root), "--fix", str(Path(tmp) / "x.srt")])
            self.assertEqual(ctx.exception.code, 2)
            with self.assertRaises(SystemExit) as ctx:
                self.run_main([str(root), "--fix-dir", str(root / "saida")])
            self.assertEqual(ctx.exception.code, 2)

    def test_empty_directory_exits_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_main([tmp])[0], 2)


class TestV1Compatibility(unittest.TestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_single_file_v1_flags_and_json_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "demo.srt"
            src.write_text(BAD_SRT, encoding="utf-8")
            report_path = Path(tmp) / "r.json"
            code, stdout, _ = self.run_main(
                [
                    str(src),
                    "--json",
                    str(report_path),
                    "--max-cps",
                    "17",
                    "--max-chars-per-line",
                    "37",
                    "--min-gap-ms",
                    "120",
                ]
            )
            self.assertEqual(code, 1)
            self.assertIn("demo.srt: 1 legendas", stdout)
            data = json.loads(report_path.read_text(encoding="utf-8"))
            for field in ("tool", "version", "source", "format", "thresholds",
                          "summary", "cues"):
                self.assertIn(field, data)
            self.assertEqual(data["thresholds"]["max_cps_warning"], 17.0)
            self.assertEqual(data["profile"], "padrao")

    def test_profile_flag_changes_result_and_flag_overrides_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "demo.srt"
            # 40 visible chars in 2 s = 20 CPS: ok no padrão, erro no infantil.
            src.write_text(
                "1\n00:00:01,000 --> 00:00:03,000\n"
                "Uma frase com quarenta caracteres aqui.\n",
                encoding="utf-8",
            )
            self.assertEqual(self.run_main([str(src)])[0], 0)
            self.assertEqual(
                self.run_main([str(src), "--profile", "infantil"])[0], 1
            )
            self.assertEqual(
                self.run_main(
                    [str(src), "--profile", "infantil",
                     "--max-cps", "25", "--max-cps-error", "30",
                     "--max-chars-per-line", "42",
                     "--max-chars-per-line-error", "50"]
                )[0],
                0,
            )


if __name__ == "__main__":
    unittest.main()
