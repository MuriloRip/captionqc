"""Command-line interface for CaptionQC.

Exit codes: 0 = no errors (warnings allowed), 1 = errors found,
2 = usage / unreadable or unparseable input. In a batch, an unreadable file
does not stop the others from being audited, but the final code is 2.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .core import (
    PROFILES,
    Thresholds,
    apply_safe_fixes,
    build_batch_report,
    build_compare_report,
    build_report,
    check_cues,
    detect_format,
    parse_captions,
    profile_thresholds,
    render_captions,
    render_csv,
    render_html,
    render_json,
    render_rhythm_csv,
    render_sarif,
)

CAPTION_SUFFIXES = {".srt", ".vtt", ".ass", ".ssa"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="captionqc",
        description=(
            "Valida legibilidade de legendas .srt/.vtt/.ass/.ssa, de um arquivo ou de "
            "um diretório inteiro, e gera relatório em texto, JSON, HTML, CSV ou SARIF."
        ),
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        metavar="ENTRADA",
        help="arquivo .srt/.vtt/.ass/.ssa ou diretório com legendas (busca recursiva)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--profile",
        choices=sorted(PROFILES),
        default="padrao",
        help=(
            "perfil de limites: padrao/streaming (referência geral), curso "
            "(mais tempo por legenda) ou infantil (leitura mais lenta). "
            "São pontos de partida, não norma de plataforma; flags abaixo "
            "sobrescrevem o perfil"
        ),
    )
    parser.add_argument("--json", metavar="ARQUIVO", help="grava o relatório JSON neste arquivo")
    parser.add_argument("--html", metavar="ARQUIVO", help="grava o relatório HTML neste arquivo")
    parser.add_argument("--csv", metavar="ARQUIVO", help="grava o relatório CSV neste arquivo")
    parser.add_argument("--sarif", metavar="ARQUIVO", help="grava o relatório SARIF 2.1.0 neste arquivo")
    parser.add_argument(
        "--rhythm-csv", metavar="ARQUIVO",
        help="grava o ritmo por minuto em CSV, uma linha por minuto",
    )
    parser.add_argument(
        "--compare", metavar="REFERENCIA",
        help=(
            "compara a entrada com outra legenda do mesmo vídeo e aponta "
            "dessincronia legenda por legenda; com --fix, desloca a entrada "
            "pelo deslocamento sistemático mediano"
        ),
    )
    parser.add_argument("--sync-tolerance-ms", type=int, default=250,
                        help="deslocamento até o qual a sincronia é ok (padrão 250)")
    parser.add_argument("--sync-error-ms", type=int, default=1000,
                        help="deslocamento acima do qual a sincronia é erro (padrão 1000)")
    parser.add_argument(
        "--fix",
        metavar="ARQUIVO",
        help="grava uma cópia corrigida de um único arquivo de entrada",
    )
    parser.add_argument(
        "--split-long",
        action="store_true",
        help=(
            "com --fix/--fix-dir, divide legenda longa demais em duas só "
            "quando há ponto natural e tempo suficiente para as duas partes"
        ),
    )
    parser.add_argument(
        "--fix-dir",
        metavar="DIRETORIO",
        help="grava cópias corrigidas espelhando os caminhos relativos do lote",
    )
    # Defaults stay None so an explicit flag can override the chosen profile
    # while an omitted flag keeps the profile value.
    parser.add_argument("--max-cps", type=float, default=None,
                        help="caracteres/s acima do qual alerta")
    parser.add_argument("--max-cps-error", type=float, default=None,
                        help="caracteres/s acima do qual é erro")
    parser.add_argument("--min-duration-ms", type=int, default=None,
                        help="duração mínima recomendada em ms")
    parser.add_argument("--min-duration-error-ms", type=int, default=None,
                        help="duração abaixo da qual é erro em ms")
    parser.add_argument("--max-duration-ms", type=int, default=None,
                        help="duração máxima recomendada em ms")
    parser.add_argument("--max-lines", type=int, default=None,
                        help="linhas por legenda acima das quais alerta")
    parser.add_argument("--max-lines-error", type=int, default=None,
                        help="linhas por legenda acima das quais é erro")
    parser.add_argument("--max-chars-per-line", type=int, default=None,
                        help="caracteres por linha acima do qual alerta")
    parser.add_argument("--max-chars-per-line-error", type=int, default=None,
                        help="caracteres por linha acima dos quais é erro")
    parser.add_argument("--min-gap-ms", type=int, default=None,
                        help="intervalo mínimo recomendado entre legendas em ms")
    return parser


def _collect_inputs(raw_inputs: list[str]) -> list[tuple[Path, str]]:
    """Expand files/directories into (path, display name) pairs, sorted."""
    collected: list[tuple[Path, str]] = []
    seen: set[Path] = set()
    for raw in raw_inputs:
        path = Path(raw)
        if path.is_dir():
            found = sorted(
                (
                    item
                    for item in path.rglob("*")
                    if item.is_file() and item.suffix.lower() in CAPTION_SUFFIXES
                ),
                key=lambda item: item.relative_to(path).as_posix(),
            )
            for item in found:
                resolved = item.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    collected.append((item, item.relative_to(path).as_posix()))
        else:
            resolved = path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                collected.append((path, path.name))
    return collected


def _audit_one(path: Path, display: str, thresholds: Thresholds, profile: str) -> dict:
    try:
        content = path.read_text(encoding="utf-8-sig")
        fmt = detect_format(path, content)
        cues = parse_captions(content, fmt)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return {
            "source": display,
            "format": path.suffix.lower().lstrip("."),
            "error": str(exc),
            "_path": path,
        }
    if not cues:
        return {
            "source": display,
            "format": fmt,
            "error": "nenhuma legenda encontrada",
            "_path": path,
        }
    reports = check_cues(cues, thresholds)
    report = build_report(display, fmt, reports, thresholds, profile)
    report["_path"] = path
    report["_cues"] = cues
    report["_reports"] = reports
    return report


def _public(item: dict) -> dict:
    return {key: value for key, value in item.items() if not key.startswith("_")}


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        thresholds = profile_thresholds(
            args.profile,
            {
                "max_cps_warning": args.max_cps,
                "max_cps_error": args.max_cps_error,
                "min_duration_ms": args.min_duration_ms,
                "min_duration_error_ms": args.min_duration_error_ms,
                "max_duration_ms": args.max_duration_ms,
                "max_lines": args.max_lines,
                "max_lines_error": args.max_lines_error,
                "max_chars_per_line": args.max_chars_per_line,
                "max_chars_per_line_error": args.max_chars_per_line_error,
                "min_gap_ms": args.min_gap_ms,
            },
        )
    except ValueError as exc:
        parser.error(str(exc))

    inputs = _collect_inputs(args.inputs)
    if not inputs:
        print(
            "captionqc: nenhuma legenda .srt/.vtt/.ass/.ssa encontrada na entrada",
            file=sys.stderr,
        )
        return 2

    batch = len(inputs) > 1 or any(Path(raw).is_dir() for raw in args.inputs)
    compare_path = Path(args.compare) if args.compare else None
    if compare_path is not None:
        if batch or len(inputs) != 1:
            parser.error("--compare exige exatamente um arquivo de entrada")
        if args.fix_dir:
            parser.error("--compare usa --fix, não --fix-dir")
        if not compare_path.is_file():
            parser.error(f"referência de comparação não encontrada: {compare_path}")
        if args.sync_tolerance_ms < 0 or args.sync_error_ms < args.sync_tolerance_ms:
            parser.error(
                "--sync-tolerance-ms deve ser não negativo e não superar --sync-error-ms"
            )
    if args.fix and batch:
        parser.error("em lote, use --fix-dir em vez de --fix")
    if args.fix and args.fix_dir:
        parser.error("use --fix ou --fix-dir, não os dois")
    if args.split_long and not (args.fix or args.fix_dir):
        parser.error("--split-long exige --fix ou --fix-dir")

    input_resolved = {path.resolve() for path, _ in inputs}
    if compare_path is not None:
        input_resolved.add(compare_path.resolve())
    output_paths = [
        Path(value)
        for value in (args.json, args.html, args.csv, args.sarif, args.rhythm_csv, args.fix)
        if value
    ]
    resolved_outputs = [output.resolve() for output in output_paths]
    if input_resolved & set(resolved_outputs):
        parser.error("a saída não pode sobrescrever um arquivo de entrada")
    if len(set(resolved_outputs)) != len(resolved_outputs):
        parser.error("cada saída precisa de um arquivo diferente")
    for output in output_paths:
        if output.exists() and output.is_dir():
            parser.error(f"a saída é um diretório: {output}")
        if not output.parent.exists() or not output.parent.is_dir():
            parser.error(f"diretório de saída não existe: {output.parent}")
    fix_dir = Path(args.fix_dir) if args.fix_dir else None
    if fix_dir is not None:
        if fix_dir.exists() and not fix_dir.is_dir():
            parser.error(f"--fix-dir não é um diretório: {fix_dir}")
        resolved_fix = fix_dir.resolve()
        for raw in args.inputs:
            raw_path = Path(raw)
            if raw_path.is_dir() and (
                resolved_fix == raw_path.resolve()
                or raw_path.resolve() in resolved_fix.parents
            ):
                parser.error("--fix-dir não pode ficar dentro do diretório auditado")

    audited = [
        _audit_one(path, display, thresholds, args.profile)
        for path, display in inputs
    ]

    for item in audited:
        if item.get("error"):
            print(
                f"{item['source']}: não foi possível ler ({item['error']})",
                file=sys.stderr,
            )
            continue
        summary = item["summary"]
        print(
            f"{item['source']}: {summary['total_cues']} legendas · "
            f"ok {summary['counts']['ok']} · alertas {summary['counts']['warning']} · "
            f"erros {summary['counts']['error']} · resultado: {summary['status']}"
        )
        rhythm = summary.get("rhythm", {})
        if rhythm:
            busiest = rhythm.get("busiest_minute") or {}
            silence = rhythm.get("longest_silence")
            silence_text = (
                f"maior silêncio {silence['gap_ms']} ms"
                if silence else "sem silêncio entre legendas"
            )
            print(
                f"  ritmo: {rhythm['cues_per_minute']:.1f} legendas/min · "
                f"{rhythm['chars_per_minute']:.0f} caracteres/min · "
                f"fala em {rhythm['coverage_ratio'] * 100:.0f}% do trecho · "
                f"minuto mais cheio {busiest.get('minute', '—')} · {silence_text}"
            )
        for cue in item["_reports"]:
            for issue in cue.issues:
                print(f"  #{cue.index} [{issue.severity}] {issue.message}")

    compare_report = None
    if compare_path is not None:
        item = audited[0]
        reference = _audit_one(
            compare_path, compare_path.name, thresholds, args.profile
        )
        if item.get("error") or reference.get("error"):
            bad = item if item.get("error") else reference
            print(
                f"captionqc: comparação impossível, {bad['source']} não pôde "
                f"ser lida ({bad['error']})",
                file=sys.stderr,
            )
            return 2
        compare_report = build_compare_report(
            item["source"], item["format"], item["_cues"],
            reference["source"], reference["format"], reference["_cues"],
            args.sync_tolerance_ms, args.sync_error_ms,
        )
        report = compare_report
        summary = report["summary"]
        print(
            f"comparação: {summary['matched_pairs']} pares · "
            f"ok {summary['counts']['ok']} · alertas {summary['counts']['warning']} · "
            f"erros {summary['counts']['error']} · "
            f"só na origem {summary['only_in_source']} · "
            f"só na referência {summary['only_in_reference']} · "
            f"resultado: {summary['status']}"
        )
        print(
            f"  deslocamento mediano {summary['median_start_offset_ms']:+d} ms · "
            f"p95 absoluto {summary['p95_abs_start_offset_ms']} ms · "
            f"deriva {summary['drift_ms_per_minute']:+.1f} ms/min"
        )
        if summary["systematic_shift"]:
            print(
                "  deslocamento sistemático: mover a origem em "
                f"{summary['suggested_shift_ms']:+d} ms alinha com a referência"
            )
        for pair in report["pairs"]:
            for issue in pair["issues"]:
                print(
                    f"  #{pair['source_index']}↔#{pair['reference_index']} "
                    f"[{issue['severity']}] {issue['message']}"
                )
        for cue in report["only_in_source"]:
            print(f"  só na origem #{cue['index']}: {cue['text']}")
        for cue in report["only_in_reference"]:
            print(f"  só na referência #{cue['index']}: {cue['text']}")
    elif batch:
        report = build_batch_report(
            [_public(item) for item in audited], thresholds, args.profile
        )
        summary = report["summary"]
        print(
            f"lote: {summary['files']} arquivos · {summary['total_cues']} legendas · "
            f"ok {summary['counts']['ok']} · alertas {summary['counts']['warning']} · "
            f"erros {summary['counts']['error']} · "
            f"ilegíveis {summary['file_counts']['unreadable']} · "
            f"resultado: {summary['status']}"
        )
        for file_summary in summary["file_summaries"]:
            worst = "; ".join(
                f"#{cue['index']} {','.join(cue['issue_codes'])}"
                for cue in file_summary["worst_cues"]
            ) or "sem problemas"
            print(
                f"  resumo {file_summary['source']}: "
                f"{file_summary['status']} · piores: {worst}"
            )
    else:
        report = _public(audited[0])

    try:
        if args.json:
            Path(args.json).write_text(render_json(report), encoding="utf-8")
            print(f"relatório JSON: {args.json}")
        if args.html:
            Path(args.html).write_text(render_html(report), encoding="utf-8")
            print(f"relatório HTML: {args.html}")
        if args.csv:
            Path(args.csv).write_text(render_csv(report), encoding="utf-8")
            print(f"relatório CSV: {args.csv}")
        if args.sarif:
            Path(args.sarif).write_text(render_sarif(report), encoding="utf-8")
            print(f"relatório SARIF: {args.sarif}")
        if args.rhythm_csv:
            Path(args.rhythm_csv).write_text(
                render_rhythm_csv(report), encoding="utf-8"
            )
            print(f"ritmo por minuto CSV: {args.rhythm_csv}")
        if args.fix:
            item = audited[0]
            if item.get("error"):
                print(
                    "captionqc: sem cópia corrigida, a entrada não pôde ser lida",
                    file=sys.stderr,
                )
                return 2
            cues_to_fix = item["_cues"]
            shift_notes: list[str] = []
            if compare_report is not None:
                shift = compare_report["summary"]["suggested_shift_ms"]
                if shift and compare_report["summary"]["matched_pairs"]:
                    earliest = min(cue.start_ms for cue in cues_to_fix)
                    applied = max(shift, -earliest)
                    from dataclasses import replace as _replace

                    cues_to_fix = [
                        _replace(
                            cue,
                            start_ms=cue.start_ms + applied,
                            end_ms=cue.end_ms + applied,
                        )
                        for cue in cues_to_fix
                    ]
                    shift_notes.append(
                        f"deslocamento de sincronia aplicado: {applied:+d} ms"
                        + (" (limitado para não começar antes de zero)"
                           if applied != shift else "")
                    )
            fixed, notes = apply_safe_fixes(cues_to_fix, thresholds, split_long=args.split_long)
            notes = shift_notes + notes
            Path(args.fix).write_text(
                render_captions(fixed, item["format"]), encoding="utf-8"
            )
            print(f"cópia corrigida: {args.fix}")
            for note in notes:
                print(f"  correção: {note}")
            if not notes:
                print("  correção: nenhuma necessária")
        if fix_dir is not None:
            for item in audited:
                if item.get("error"):
                    continue
                target = fix_dir / item["source"]
                target.parent.mkdir(parents=True, exist_ok=True)
                fixed, notes = apply_safe_fixes(item["_cues"], thresholds, split_long=args.split_long)
                target.write_text(
                    render_captions(fixed, item["format"]), encoding="utf-8"
                )
                print(f"cópia corrigida: {target}")
                for note in notes:
                    print(f"  correção: {note}")
                if not notes:
                    print("  correção: nenhuma necessária")
    except OSError as exc:
        print(f"captionqc: erro ao gravar saída: {exc}", file=sys.stderr)
        return 2

    if any(item.get("error") for item in audited):
        return 2
    if compare_report is not None:
        audit_errors = audited[0]["summary"]["counts"]["error"]
        return 1 if compare_report["summary"]["status"] == "error" or audit_errors else 0
    if batch:
        return 1 if report["summary"]["counts"]["error"] else 0
    return 1 if report["summary"]["counts"]["error"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
