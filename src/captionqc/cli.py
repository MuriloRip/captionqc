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
    apply_drift_correction,
    apply_segmented_drift_correction,
    apply_safe_fixes,
    build_batch_report,
    build_compare_batch_report,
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

CAPTION_SUFFIXES = {".srt", ".vtt", ".ass", ".ssa", ".ttml", ".dfxp", ".sbv"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="captionqc",
        description=(
            "Valida legibilidade de legendas .srt/.vtt/.ass/.ssa/.ttml/.dfxp/.sbv, "
            "de um arquivo ou de "
            "um diretório inteiro, e gera relatório em texto, JSON, HTML, CSV ou SARIF."
        ),
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        metavar="ENTRADA",
        help="arquivo de legenda ou diretório com legendas (busca recursiva)",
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
        "--compare-dir", metavar="DIRETORIO",
        help=(
            "compara a pasta de entrada com uma pasta de referência, "
            "pareando arquivos pelo caminho relativo sem extensão; "
            "com --fix-dir, grava as cópias alinhadas"
        ),
    )
    parser.add_argument(
        "--fix-drift",
        action="store_true",
        help=(
            "com --compare/--compare-dir e --fix/--fix-dir, corrige a "
            "deriva por escala de tempo (modelo afim) em vez de só "
            "deslocar pelo valor mediano"
        ),
    )
    parser.add_argument(
        "--fix-segmented-drift",
        action="store_true",
        help=(
            "com --compare/--compare-dir e --fix/--fix-dir, corrige "
            "deriva segmentada (corte removido ou inserido no meio do "
            "vídeo) com um modelo afim por trecho; só aplica com corte "
            "claro e confiante"
        ),
    )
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
    parser.add_argument("--max-chars-per-minute", type=float, default=None,
                        help="caracteres/min acima do qual o ritmo alerta (desligado por padrão)")
    parser.add_argument("--max-chars-per-minute-error", type=float, default=None,
                        help="caracteres/min acima do qual o ritmo é erro")
    parser.add_argument("--max-cues-per-minute", type=float, default=None,
                        help="legendas/min acima das quais o ritmo alerta (desligado por padrão)")
    parser.add_argument("--max-cues-per-minute-error", type=float, default=None,
                        help="legendas/min acima das quais o ritmo é erro")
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
        raw = path.read_bytes()
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            # Legacy Brazilian subtitle files are often windows-1252;
            # decode them instead of failing, the corrected copy is UTF-8.
            content = raw.decode("cp1252")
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


def _collect_dir(directory: Path) -> list[tuple[Path, str]]:
    return [
        (item, item.relative_to(directory).as_posix())
        for item in sorted(
            (
                item for item in directory.rglob("*")
                if item.is_file() and item.suffix.lower() in CAPTION_SUFFIXES
            ),
            key=lambda item: item.relative_to(directory).as_posix(),
        )
    ]


def _align_cues_for_fix(
    cues, compare_summary: dict, fix_drift: bool,
    fix_segmented_drift: bool = False,
):
    """Shift by median, rescale drift, or correct a mid-video cut."""
    if fix_segmented_drift:
        return apply_segmented_drift_correction(
            cues, compare_summary["segmented_drift_model"]
        )
    if fix_drift:
        return apply_drift_correction(cues, compare_summary["drift_model"])
    shift = compare_summary["suggested_shift_ms"]
    if not shift or not compare_summary["matched_pairs"]:
        return list(cues), []
    earliest = min(cue.start_ms for cue in cues)
    applied = max(shift, -earliest)
    from dataclasses import replace as _replace

    aligned = [
        _replace(
            cue,
            start_ms=cue.start_ms + applied,
            end_ms=cue.end_ms + applied,
        )
        for cue in cues
    ]
    note = f"deslocamento de sincronia aplicado: {applied:+d} ms" + (
        " (limitado para não começar antes de zero)" if applied != shift else ""
    )
    return aligned, [note]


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
                "max_chars_per_minute_warning": args.max_chars_per_minute,
                "max_chars_per_minute_error": args.max_chars_per_minute_error,
                "max_cues_per_minute_warning": args.max_cues_per_minute,
                "max_cues_per_minute_error": args.max_cues_per_minute_error,
            },
        )
    except ValueError as exc:
        parser.error(str(exc))

    inputs = _collect_inputs(args.inputs)
    if not inputs:
        print(
            "captionqc: nenhuma legenda encontrada na entrada",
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
    compare_dir = Path(args.compare_dir) if args.compare_dir else None
    if compare_path is not None and compare_dir is not None:
        parser.error("use --compare ou --compare-dir, não os dois")
    if compare_dir is not None:
        if len(args.inputs) != 1 or not Path(args.inputs[0]).is_dir():
            parser.error("--compare-dir exige uma pasta de entrada")
        if not compare_dir.is_dir():
            parser.error(f"pasta de referência não encontrada: {compare_dir}")
        if args.fix:
            parser.error("--compare-dir usa --fix-dir, não --fix")
        if args.sync_tolerance_ms < 0 or args.sync_error_ms < args.sync_tolerance_ms:
            parser.error(
                "--sync-tolerance-ms deve ser não negativo e não superar --sync-error-ms"
            )
    if args.fix_drift and args.fix_segmented_drift:
        parser.error("use --fix-drift ou --fix-segmented-drift, não os dois")
    if (args.fix_drift or args.fix_segmented_drift) and not (
        (compare_path is not None and args.fix)
        or (compare_dir is not None and args.fix_dir)
    ):
        parser.error(
            "--fix-drift/--fix-segmented-drift exige --compare com --fix "
            "ou --compare-dir com --fix-dir"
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
    reference_inputs: list[tuple[Path, str]] = []
    if compare_dir is not None:
        reference_inputs = _collect_dir(compare_dir)
        input_resolved.update(path.resolve() for path, _ in reference_inputs)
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
        guarded = [Path(raw) for raw in args.inputs]
        if compare_dir is not None:
            guarded.append(compare_dir)
        for raw_path in guarded:
            if raw_path.is_dir() and (
                resolved_fix == raw_path.resolve()
                or raw_path.resolve() in resolved_fix.parents
            ):
                parser.error("--fix-dir não pode ficar dentro do diretório auditado")
        # Targets mirror display names; two inputs can map to the same
        # target (a/aula.srt and b/aula.srt passed as files) and a target
        # can land on an input or on a report output. Refuse up front
        # instead of overwriting silently halfway through the batch.
        targets = [(fix_dir / display).resolve() for _, display in inputs]
        if len(set(targets)) != len(targets):
            parser.error(
                "--fix-dir geraria cópias com o mesmo caminho para "
                "entradas diferentes; passe um diretório pai comum ou "
                "renomeie os arquivos"
            )
        if set(targets) & (input_resolved | set(resolved_outputs)):
            parser.error(
                "--fix-dir sobrescreveria um arquivo de entrada ou de saída"
            )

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
        for alert in rhythm.get("alerts", []):
            print(f"  ritmo [{alert['severity']}] {alert['message']}")
        for cue in item["_reports"]:
            for issue in cue.issues:
                print(f"  #{cue.index} [{issue.severity}] {issue.message}")

    compare_report = None
    compare_batch_fixes: dict = {}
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
    elif compare_dir is not None:
        references = {
            display: _audit_one(path, display, thresholds, args.profile)
            for path, display in reference_inputs
        }
        sources = {item["source"]: item for item in audited}

        def stem(display: str) -> str:
            return display.rsplit(".", 1)[0] if "." in display else display

        source_by_stem: dict[str, list[str]] = {}
        for display in sources:
            source_by_stem.setdefault(stem(display), []).append(display)
        reference_by_stem: dict[str, list[str]] = {}
        for display in references:
            reference_by_stem.setdefault(stem(display), []).append(display)
        entries = []
        compare_fixes: dict[str, tuple[dict, dict]] = {}
        for key in sorted(set(source_by_stem) | set(reference_by_stem)):
            source_names = sorted(source_by_stem.get(key, []))
            reference_names = sorted(reference_by_stem.get(key, []))
            exact = [name for name in source_names if name in reference_names]
            if exact:
                pairs = [(name, name) for name in exact]
                source_names = [n for n in source_names if n not in exact]
                reference_names = [n for n in reference_names if n not in exact]
                if len(source_names) == 1 and len(reference_names) == 1:
                    pairs.append((source_names[0], reference_names[0]))
                    source_names = reference_names = []
            elif len(source_names) == 1 and len(reference_names) == 1:
                pairs = [(source_names[0], reference_names[0])]
                source_names = reference_names = []
            else:
                pairs = []
            for source_name, reference_name in pairs:
                item, reference = sources[source_name], references[reference_name]
                if item.get("error") or reference.get("error"):
                    bad = item if item.get("error") else reference
                    entries.append({
                        "relative_path": source_name,
                        "error": f"{bad['source']}: {bad['error']}",
                    })
                    continue
                compare = build_compare_report(
                    item["source"], item["format"], item["_cues"],
                    reference["source"], reference["format"],
                    reference["_cues"],
                    args.sync_tolerance_ms, args.sync_error_ms,
                )
                entries.append({
                    "relative_path": source_name,
                    "compare": compare,
                })
                compare_fixes[source_name] = (item, compare)
            for name in source_names:
                entries.append({
                    "relative_path": name,
                    "missing": "referência",
                    "source": name,
                })
            for name in reference_names:
                entries.append({
                    "relative_path": name,
                    "missing": "origem",
                    "reference": name,
                })
        entries.sort(key=lambda entry: entry["relative_path"])
        report = build_compare_batch_report(entries)
        compare_batch_fixes = compare_fixes
        summary = report["summary"]
        print(
            f"comparação em lote: {summary['files']} arquivos · "
            f"{summary['matched_pairs']} pares · "
            f"ok {summary['counts']['ok']} · alertas {summary['counts']['warning']} · "
            f"erros {summary['counts']['error']} · "
            f"sem correspondente {summary['file_counts']['missing']} · "
            f"ilegíveis {summary['file_counts']['unreadable']} · "
            f"resultado: {summary['status']}"
        )
        for entry in entries:
            if entry.get("compare"):
                item_summary = entry["compare"]["summary"]
                print(
                    f"  {entry['relative_path']}: {entry['status']} · "
                    f"{item_summary['matched_pairs']} pares · mediana "
                    f"{item_summary['median_start_offset_ms']:+d} ms · deriva "
                    f"{item_summary['drift_ms_per_minute']:+.1f} ms/min"
                )
            elif entry.get("error"):
                print(
                    f"  {entry['relative_path']}: ilegível ({entry['error']})",
                    file=sys.stderr,
                )
            else:
                print(
                    f"  {entry['relative_path']}: sem correspondente "
                    f"na {entry['missing']}"
                )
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
                cues_to_fix, shift_notes = _align_cues_for_fix(
                    cues_to_fix, compare_report["summary"], args.fix_drift,
                    args.fix_segmented_drift,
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
                cues_to_fix = item["_cues"]
                align_notes: list[str] = []
                if item["source"] in compare_batch_fixes:
                    _, compare = compare_batch_fixes[item["source"]]
                    cues_to_fix, align_notes = _align_cues_for_fix(
                        cues_to_fix, compare["summary"], args.fix_drift,
                        args.fix_segmented_drift,
                    )
                fixed, notes = apply_safe_fixes(cues_to_fix, thresholds, split_long=args.split_long)
                notes = align_notes + notes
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

    if report.get("mode") == "compare_batch":
        if report["summary"]["status"] == "unreadable":
            return 2
        audit_errors = any(
            item["summary"]["status"] == "error"
            for item in audited if not item.get("error")
        )
        return 1 if report["summary"]["status"] == "error" or audit_errors else 0
    if any(item.get("error") for item in audited):
        return 2
    if compare_report is not None:
        audit_errors = audited[0]["summary"]["status"] == "error"
        return 1 if compare_report["summary"]["status"] == "error" or audit_errors else 0
    if batch:
        return 1 if report["summary"]["status"] == "error" else 0
    return 1 if report["summary"]["status"] == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
