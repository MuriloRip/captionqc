"""Command-line interface for CaptionQC.

Exit codes: 0 = no errors (warnings allowed), 1 = errors found,
2 = usage / unreadable or unparseable input.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .core import (
    Thresholds,
    apply_safe_fixes,
    build_report,
    check_cues,
    detect_format,
    parse_captions,
    render_captions,
    render_html,
    render_json,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="captionqc",
        description="Valida legibilidade de legendas .srt/.vtt e gera relatório HTML/JSON.",
    )
    parser.add_argument("input", help="arquivo de legenda .srt ou .vtt")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--json", metavar="ARQUIVO", help="grava o relatório JSON neste arquivo")
    parser.add_argument("--html", metavar="ARQUIVO", help="grava o relatório HTML neste arquivo")
    parser.add_argument(
        "--fix", metavar="ARQUIVO",
        help="grava uma cópia corrigida (ordenar, espaçamento, sobreposição simples)",
    )
    parser.add_argument("--max-cps", type=float, default=20.0,
                        help="caracteres/s acima do qual alerta (padrão: 20)")
    parser.add_argument("--max-cps-error", type=float, default=25.0,
                        help="caracteres/s acima do qual é erro (padrão: 25)")
    parser.add_argument("--min-duration-ms", type=int, default=1000,
                        help="duração mínima recomendada em ms (padrão: 1000)")
    parser.add_argument("--min-duration-error-ms", type=int, default=500,
                        help="duração abaixo da qual é erro em ms (padrão: 500)")
    parser.add_argument("--max-duration-ms", type=int, default=7000,
                        help="duração máxima recomendada em ms (padrão: 7000)")
    parser.add_argument("--max-lines", type=int, default=2,
                        help="linhas por legenda acima das quais alerta (padrão: 2)")
    parser.add_argument("--max-lines-error", type=int, default=3,
                        help="linhas por legenda acima das quais é erro (padrão: 3)")
    parser.add_argument("--max-chars-per-line", type=int, default=42,
                        help="caracteres por linha acima do qual alerta (padrão: 42)")
    parser.add_argument("--max-chars-per-line-error", type=int, default=50,
                        help="caracteres por linha acima dos quais é erro (padrão: 50)")
    parser.add_argument("--min-gap-ms", type=int, default=80,
                        help="intervalo mínimo recomendado entre legendas em ms (padrão: 80)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    path = Path(args.input)
    output_paths = [Path(value) for value in (args.json, args.html, args.fix) if value]
    resolved_outputs = [output.resolve() for output in output_paths]
    if path.resolve() in resolved_outputs:
        parser.error("a saída não pode sobrescrever o arquivo de entrada")
    if len(set(resolved_outputs)) != len(resolved_outputs):
        parser.error("cada saída precisa de um arquivo diferente")
    for output in output_paths:
        if output.exists() and output.is_dir():
            parser.error(f"a saída é um diretório: {output}")
        if not output.parent.exists() or not output.parent.is_dir():
            parser.error(f"diretório de saída não existe: {output.parent}")
    try:
        content = path.read_text(encoding="utf-8-sig")
        fmt = detect_format(path, content)
        cues = parse_captions(content, fmt)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"captionqc: erro ao ler {path}: {exc}", file=sys.stderr)
        return 2
    if not cues:
        print(f"captionqc: nenhuma legenda encontrada em {path}", file=sys.stderr)
        return 2

    try:
        thresholds = Thresholds(
            max_cps_warning=args.max_cps,
            max_cps_error=args.max_cps_error,
            min_duration_ms=args.min_duration_ms,
            min_duration_error_ms=args.min_duration_error_ms,
            max_duration_ms=args.max_duration_ms,
            max_lines=args.max_lines,
            max_lines_error=args.max_lines_error,
            max_chars_per_line=args.max_chars_per_line,
            max_chars_per_line_error=args.max_chars_per_line_error,
            min_gap_ms=args.min_gap_ms,
        )
    except ValueError as exc:
        parser.error(str(exc))
    reports = check_cues(cues, thresholds)
    report = build_report(path.name, fmt, reports, thresholds)
    summary = report["summary"]

    print(
        f"{path.name}: {summary['total_cues']} legendas · "
        f"ok {summary['counts']['ok']} · alertas {summary['counts']['warning']} · "
        f"erros {summary['counts']['error']} · resultado: {summary['status']}"
    )
    for cue in reports:
        for issue in cue.issues:
            print(f"  #{cue.index} [{issue.severity}] {issue.message}")

    try:
        if args.json:
            Path(args.json).write_text(render_json(report), encoding="utf-8")
            print(f"relatório JSON: {args.json}")
        if args.html:
            Path(args.html).write_text(render_html(report), encoding="utf-8")
            print(f"relatório HTML: {args.html}")
        if args.fix:
            fixed, notes = apply_safe_fixes(cues, thresholds)
            Path(args.fix).write_text(render_captions(fixed, fmt), encoding="utf-8")
            print(f"cópia corrigida: {args.fix}")
            for note in notes:
                print(f"  correção: {note}")
            if not notes:
                print("  correção: nenhuma necessária")
    except OSError as exc:
        print(f"captionqc: erro ao gravar saída: {exc}", file=sys.stderr)
        return 2

    return 1 if summary["counts"]["error"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
