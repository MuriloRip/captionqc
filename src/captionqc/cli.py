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
    build_report,
    check_cues,
    detect_format,
    parse_captions,
    profile_thresholds,
    render_captions,
    render_csv,
    render_html,
    render_json,
    render_sarif,
)

CAPTION_SUFFIXES = {".srt", ".vtt"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="captionqc",
        description=(
            "Valida legibilidade de legendas .srt/.vtt, de um arquivo ou de "
            "um diretório inteiro, e gera relatório em texto, JSON, HTML, CSV ou SARIF."
        ),
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        metavar="ENTRADA",
        help="arquivo .srt/.vtt ou diretório com legendas (busca recursiva)",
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
            "captionqc: nenhuma legenda .srt/.vtt encontrada na entrada",
            file=sys.stderr,
        )
        return 2

    batch = len(inputs) > 1 or any(Path(raw).is_dir() for raw in args.inputs)
    if args.fix and batch:
        parser.error("em lote, use --fix-dir em vez de --fix")
    if args.fix and args.fix_dir:
        parser.error("use --fix ou --fix-dir, não os dois")
    if args.split_long and not (args.fix or args.fix_dir):
        parser.error("--split-long exige --fix ou --fix-dir")

    input_resolved = {path.resolve() for path, _ in inputs}
    output_paths = [
        Path(value) for value in (args.json, args.html, args.csv, args.sarif, args.fix) if value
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
        for cue in item["_reports"]:
            for issue in cue.issues:
                print(f"  #{cue.index} [{issue.severity}] {issue.message}")

    if batch:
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
        if args.fix:
            item = audited[0]
            if item.get("error"):
                print(
                    "captionqc: sem cópia corrigida, a entrada não pôde ser lida",
                    file=sys.stderr,
                )
                return 2
            fixed, notes = apply_safe_fixes(item["_cues"], thresholds, split_long=args.split_long)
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
    if batch:
        return 1 if report["summary"]["counts"]["error"] else 0
    return 1 if report["summary"]["counts"]["error"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
