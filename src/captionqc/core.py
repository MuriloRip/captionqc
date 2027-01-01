"""Core parsing, quality checks, safe fixes and report rendering for CaptionQC.

Standard library only. All times are stored as integer milliseconds to avoid
floating-point drift in overlap/gap calculations.
"""
from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import math
import re
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from . import __version__

TAG_RE = re.compile(r"<[^>]+>")
# SRT: 00:00:01,000 --> 00:00:03,000   VTT: 00:01.000 --> 00:03.000 (hours optional)
TIMING_RE = re.compile(
    r"(?P<start>\d{1,2}:\d{2}(?::\d{2})?[,.]\d{1,3})\s*-->\s*"
    r"(?P<end>\d{1,2}:\d{2}(?::\d{2})?[,.]\d{1,3})"
)

SEVERITY_ORDER = {"ok": 0, "warning": 1, "error": 2}


@dataclass
class Cue:
    index: int  # 1-based position in the source file
    start_ms: int
    end_ms: int
    lines: list[str] = field(default_factory=list)
    identifier: str | None = None  # WebVTT cue identifier, when present
    settings: str = ""  # WebVTT cue settings after the end timestamp

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    @property
    def visible_text(self) -> str:
        """Text without markup tags, lines joined by a single space."""
        parts = [TAG_RE.sub("", line).strip() for line in self.lines]
        return " ".join(part for part in parts if part)

    @property
    def char_count(self) -> int:
        # Visible characters, including spaces between words, excluding tags
        # and line breaks. Documented in README so CPS is reproducible.
        return len(self.visible_text)

    @property
    def cps(self) -> float | None:
        if self.duration_ms <= 0:
            return None
        return self.char_count / (self.duration_ms / 1000)


@dataclass
class Thresholds:
    max_cps_warning: float = 20.0
    max_cps_error: float = 25.0
    min_duration_ms: int = 1000
    min_duration_error_ms: int = 500
    max_duration_ms: int = 7000
    max_lines: int = 2
    max_lines_error: int = 3
    max_chars_per_line: int = 42
    max_chars_per_line_error: int = 50
    min_gap_ms: int = 80

    def __post_init__(self) -> None:
        numeric = (
            self.max_cps_warning,
            self.max_cps_error,
            self.min_duration_ms,
            self.min_duration_error_ms,
            self.max_duration_ms,
            self.max_lines,
            self.max_lines_error,
            self.max_chars_per_line,
            self.max_chars_per_line_error,
            self.min_gap_ms,
        )
        if any(not math.isfinite(value) or value < 0 for value in numeric):
            raise ValueError("limites devem ser números finitos e não negativos")
        if self.max_cps_warning > self.max_cps_error:
            raise ValueError("o alerta de CPS não pode ser maior que o erro de CPS")
        if self.min_duration_error_ms > self.min_duration_ms:
            raise ValueError("a duração mínima de erro não pode superar a recomendada")
        if self.max_duration_ms < self.min_duration_ms:
            raise ValueError("a duração máxima não pode ser menor que a mínima recomendada")
        if self.max_lines > self.max_lines_error:
            raise ValueError("o alerta de linhas não pode superar o limite de erro")
        if self.max_chars_per_line > self.max_chars_per_line_error:
            raise ValueError("o alerta de caracteres por linha não pode superar o erro")


@dataclass(frozen=True)
class Profile:
    name: str
    description: str
    thresholds: Thresholds


# Presets are starting points chosen for common reading situations. They are
# not presented as a platform rule or an accessibility standard; every limit
# can still be overridden from the command line.
PROFILES: dict[str, Profile] = {
    "padrao": Profile(
        "padrao",
        "referência geral da v1, sem assumir plataforma ou público",
        Thresholds(),
    ),
    "streaming": Profile(
        "streaming",
        "tela de TV ou computador, leitura acompanhando a cena",
        Thresholds(),
    ),
    "curso": Profile(
        "curso",
        "aula gravada, com mais tempo para ler termo técnico e acompanhar a tela",
        Thresholds(
            max_cps_warning=17.0,
            max_cps_error=21.0,
            min_duration_ms=1200,
            min_duration_error_ms=600,
            max_chars_per_line=37,
            max_chars_per_line_error=42,
            min_gap_ms=100,
        ),
    ),
    "infantil": Profile(
        "infantil",
        "criança em fase de leitura, frases curtas e permanência maior na tela",
        Thresholds(
            max_cps_warning=14.0,
            max_cps_error=17.0,
            min_duration_ms=1500,
            min_duration_error_ms=800,
            max_lines=2,
            max_lines_error=2,
            max_chars_per_line=32,
            max_chars_per_line_error=37,
            min_gap_ms=120,
        ),
    ),
}


def profile_thresholds(name: str, overrides: dict | None = None) -> Thresholds:
    """Return a profile's thresholds with explicit overrides applied."""
    try:
        base = PROFILES[name].thresholds
    except KeyError as exc:
        raise ValueError(f"perfil desconhecido: {name}") from exc
    clean = {k: v for k, v in (overrides or {}).items() if v is not None}
    return replace(base, **clean)


@dataclass
class Issue:
    code: str
    severity: str  # "warning" | "error"
    message: str


@dataclass
class CueReport:
    index: int
    start_ms: int
    end_ms: int
    duration_ms: int
    gap_to_next_ms: int | None
    lines: list[str]
    line_count: int
    max_chars_per_line: int
    char_count: int
    cps: float | None
    status: str  # "ok" | "warning" | "error"
    issues: list[Issue] = field(default_factory=list)
    identifier: str | None = None
    settings: str = ""


def parse_timestamp(value: str) -> int:
    value = value.strip().replace(".", ",")
    main, _, frac = value.partition(",")
    parts = [int(p) for p in main.split(":")]
    if len(parts) == 2:  # MM:SS
        hours, minutes, seconds = 0, parts[0], parts[1]
    elif len(parts) == 3:  # HH:MM:SS
        hours, minutes, seconds = parts
    else:
        raise ValueError(f"timestamp inválido: {value!r}")
    if seconds >= 60 or (len(parts) == 3 and minutes >= 60):
        raise ValueError(f"timestamp inválido: {value!r}")
    millis = int((frac + "000")[:3]) if frac else 0
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def format_timestamp(ms: int, fmt: str) -> str:
    ms = max(0, ms)
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    sep = "," if fmt == "srt" else "."
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{sep}{millis:03d}"


def detect_format(path: str | Path, content: str) -> str:
    suffix = Path(path).suffix.lower()
    if suffix == ".srt":
        return "srt"
    if suffix == ".vtt":
        return "vtt"
    if content.lstrip("\ufeff \r\n").startswith("WEBVTT"):
        return "vtt"
    raise ValueError("formato não suportado: use um arquivo .srt ou .vtt")


def parse_captions(content: str, fmt: str) -> list[Cue]:
    """Parse SRT or VTT content into cues.

    Handles: BOM, CRLF, VTT header/NOTE/STYLE/REGION blocks, cue identifiers
    and cue settings after the end timestamp. Raises ValueError with the
    offending block when a timing line cannot be parsed.
    """
    content = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if fmt == "vtt" and not content.lstrip().startswith("WEBVTT"):
        raise ValueError("arquivo VTT sem cabeçalho WEBVTT")
    blocks = re.split(r"\n\s*\n", content.strip())
    cues: list[Cue] = []
    for block in blocks:
        lines = [line.rstrip() for line in block.split("\n") if line.strip() != ""]
        if not lines:
            continue
        first = lines[0].strip()
        if fmt == "vtt" and (
            first.startswith("WEBVTT")
            or first == "NOTE"
            or first.startswith(("NOTE ", "NOTE\t"))
            or first in ("STYLE", "REGION")
        ):
            # Header block may also carry metadata lines; skip the whole block.
            # A cue sharing the header block is not valid VTT, so nothing is lost.
            continue
        timing_at = next(
            (i for i, line in enumerate(lines) if "-->" in line), None
        )
        if timing_at is None:
            raise ValueError(f"bloco sem linha de tempo: {block[:80]!r}")
        timing_line = lines[timing_at].strip()
        match = TIMING_RE.match(timing_line)
        trailing = timing_line[match.end():] if match else ""
        if not match or (trailing and not trailing[0].isspace()):
            raise ValueError(f"linha de tempo inválida: {lines[timing_at]!r}")
        identifier = None
        if fmt == "vtt" and timing_at > 0:
            identifier = "\n".join(lines[:timing_at])
        cues.append(
            Cue(
                index=len(cues) + 1,
                start_ms=parse_timestamp(match.group("start")),
                end_ms=parse_timestamp(match.group("end")),
                lines=lines[timing_at + 1 :],
                identifier=identifier,
                settings=trailing.strip() if fmt == "vtt" else "",
            )
        )
    return cues



def _normalized_visible_text(cue: Cue) -> str:
    return re.sub(r"\s+", " ", cue.visible_text).strip().casefold()


def _all_caps_issue(cue: Cue) -> Issue | None:
    text = cue.visible_text
    letters = [char for char in text if char.isalpha()]
    words = re.findall(r"[^\W\d_]+", text, flags=re.UNICODE)
    if len(letters) < 12 or len(words) < 3:
        return None
    uppercase = sum(char.isupper() for char in letters)
    if uppercase / len(letters) < 0.9:
        return None
    return Issue(
        "all_caps_text",
        "warning",
        "texto quase todo em maiúsculas, o que dificulta distinguir o formato das palavras",
    )

def check_cues(cues: list[Cue], thresholds: Thresholds | None = None) -> list[CueReport]:
    t = thresholds or Thresholds()
    reports: list[CueReport] = []
    for pos, cue in enumerate(cues):
        issues: list[Issue] = []
        gap = cues[pos + 1].start_ms - cue.end_ms if pos + 1 < len(cues) else None

        if cue.duration_ms <= 0:
            issues.append(Issue("invalid_duration", "error",
                                f"duração não positiva ({cue.duration_ms} ms)"))
        elif cue.duration_ms < t.min_duration_error_ms:
            issues.append(Issue("duration_too_short", "error",
                                f"duração de {cue.duration_ms} ms, abaixo do mínimo de {t.min_duration_error_ms} ms"))
        elif cue.duration_ms < t.min_duration_ms:
            issues.append(Issue("duration_short", "warning",
                                f"duração de {cue.duration_ms} ms, abaixo do recomendado de {t.min_duration_ms} ms"))
        if cue.duration_ms > t.max_duration_ms:
            issues.append(Issue("duration_long", "warning",
                                f"duração de {cue.duration_ms} ms, acima do recomendado de {t.max_duration_ms} ms"))

        if not cue.visible_text:
            issues.append(Issue("empty_text", "error", "legenda sem texto visível"))

        cps = cue.cps
        if cps is not None and cps > t.max_cps_error:
            issues.append(Issue("cps_too_high", "error",
                                f"{cps:.1f} caracteres/s, acima do limite de {t.max_cps_error:.0f}"))
        elif cps is not None and cps > t.max_cps_warning:
            issues.append(Issue("cps_high", "warning",
                                f"{cps:.1f} caracteres/s, acima do recomendado de {t.max_cps_warning:.0f}"))

        line_count = len(cue.lines)
        if line_count > t.max_lines_error:
            issues.append(Issue("too_many_lines", "error",
                                f"{line_count} linhas, acima do limite de {t.max_lines_error}"))
        elif line_count > t.max_lines:
            issues.append(Issue("many_lines", "warning",
                                f"{line_count} linhas, acima do recomendado de {t.max_lines}"))

        line_lengths = [len(TAG_RE.sub("", line).strip()) for line in cue.lines]
        longest = max(line_lengths, default=0)
        if longest > t.max_chars_per_line_error:
            issues.append(Issue("line_too_long", "error",
                                f"linha com {longest} caracteres, acima do limite de {t.max_chars_per_line_error}"))
        elif longest > t.max_chars_per_line:
            issues.append(Issue("line_long", "warning",
                                f"linha com {longest} caracteres, acima do recomendado de {t.max_chars_per_line}"))

        if gap is not None and gap < 0:
            issues.append(Issue("overlap", "error",
                                f"sobrepõe a próxima legenda em {-gap} ms"))
        elif gap is not None and gap < t.min_gap_ms:
            issues.append(Issue("gap_too_short", "warning",
                                f"intervalo de {gap} ms até a próxima, abaixo do recomendado de {t.min_gap_ms} ms"))

        if pos > 0 and cue.start_ms < cues[pos - 1].start_ms:
            issues.append(Issue("out_of_order", "warning",
                                "começa antes da legenda anterior (fora de ordem)"))

        if (
            pos > 0
            and cue.visible_text
            and _normalized_visible_text(cue)
            == _normalized_visible_text(cues[pos - 1])
        ):
            issues.append(Issue(
                "repeated_cue", "warning",
                "repete o texto da legenda anterior sem mudança visível",
            ))

        caps_issue = _all_caps_issue(cue)
        if caps_issue is not None:
            issues.append(caps_issue)

        status = "ok"
        for issue in issues:
            if SEVERITY_ORDER[issue.severity] > SEVERITY_ORDER[status]:
                status = issue.severity

        reports.append(CueReport(
            index=cue.index,
            start_ms=cue.start_ms,
            end_ms=cue.end_ms,
            duration_ms=cue.duration_ms,
            gap_to_next_ms=gap,
            lines=cue.lines,
            line_count=line_count,
            max_chars_per_line=longest,
            char_count=cue.char_count,
            cps=round(cps, 2) if cps is not None else None,
            status=status,
            issues=issues,
            identifier=cue.identifier,
            settings=cue.settings,
        ))
    return reports


def summarize(reports: list[CueReport]) -> dict:
    counts = {"ok": 0, "warning": 0, "error": 0}
    for report in reports:
        counts[report.status] += 1
    overall = "ok"
    for status, count in counts.items():
        if count and SEVERITY_ORDER[status] > SEVERITY_ORDER[overall]:
            overall = status
    ranked = sorted(
        (report for report in reports if report.issues),
        key=lambda report: (
            -SEVERITY_ORDER[report.status],
            -len(report.issues),
            -(report.cps or 0),
            report.index,
        ),
    )
    worst_cues = [
        {
            "index": report.index,
            "status": report.status,
            "start_ms": report.start_ms,
            "end_ms": report.end_ms,
            "cps": report.cps,
            "issue_codes": [issue.code for issue in report.issues],
            "text": " / ".join(report.lines),
        }
        for report in ranked[:3]
    ]
    return {
        "total_cues": len(reports),
        "counts": counts,
        "status": overall,
        "worst_cues": worst_cues,
    }


def build_report(source: str, fmt: str, reports: list[CueReport],
                 thresholds: Thresholds | None = None,
                 profile: str = "padrao") -> dict:
    return {
        "tool": "CaptionQC",
        "version": __version__,
        "profile": profile,
        "source": source,
        "format": fmt,
        "thresholds": asdict(thresholds or Thresholds()),
        "summary": summarize(reports),
        "cues": [asdict(r) for r in reports],
    }


def build_batch_report(files: list[dict], thresholds: Thresholds | None = None,
                       profile: str = "padrao") -> dict:
    counts = {"ok": 0, "warning": 0, "error": 0}
    file_counts = {"ok": 0, "warning": 0, "error": 0, "unreadable": 0}
    total_cues = 0
    for item in files:
        if item.get("error"):
            file_counts["unreadable"] += 1
            continue
        summary = item["summary"]
        total_cues += summary["total_cues"]
        for status in counts:
            counts[status] += summary["counts"][status]
        file_counts[summary["status"]] += 1
    if file_counts["unreadable"]:
        status = "unreadable"
    elif counts["error"]:
        status = "error"
    elif counts["warning"]:
        status = "warning"
    else:
        status = "ok"
    file_summaries = []
    for item in files:
        if item.get("error"):
            file_summaries.append({
                "source": item.get("source", ""),
                "format": item.get("format", ""),
                "status": "unreadable",
                "total_cues": 0,
                "counts": {"ok": 0, "warning": 0, "error": 0},
                "worst_cues": [],
                "error": item["error"],
            })
        else:
            summary = item["summary"]
            file_summaries.append({
                "source": item.get("source", ""),
                "format": item.get("format", ""),
                "status": summary["status"],
                "total_cues": summary["total_cues"],
                "counts": summary["counts"],
                "worst_cues": summary.get("worst_cues", []),
            })
    return {
        "tool": "CaptionQC",
        "version": __version__,
        "profile": profile,
        "thresholds": asdict(thresholds or Thresholds()),
        "summary": {
            "files": len(files),
            "total_cues": total_cues,
            "counts": counts,
            "file_counts": file_counts,
            "status": status,
            "file_summaries": file_summaries,
        },
        "files": files,
    }


def render_json(report: dict) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2) + "\n"



_RULE_DESCRIPTIONS = {
    "invalid_duration": "Legenda com duração não positiva.",
    "duration_too_short": "Legenda curta demais para leitura.",
    "duration_short": "Legenda abaixo da duração recomendada.",
    "duration_long": "Legenda acima da duração recomendada.",
    "empty_text": "Legenda sem texto visível.",
    "cps_too_high": "Caracteres por segundo acima do limite de erro.",
    "cps_high": "Caracteres por segundo acima do recomendado.",
    "too_many_lines": "Linhas demais em uma legenda.",
    "many_lines": "Mais linhas que o recomendado em uma legenda.",
    "line_too_long": "Linha longa demais para leitura.",
    "line_long": "Linha acima do comprimento recomendado.",
    "overlap": "Legenda sobrepõe a próxima.",
    "gap_too_short": "Intervalo curto demais até a próxima legenda.",
    "out_of_order": "Legenda fora da ordem de início.",
    "repeated_cue": "Legenda repete consecutivamente o texto anterior.",
    "all_caps_text": "Texto quase todo em maiúsculas.",
    "unreadable_file": "Arquivo de legenda ilegível ou malformado.",
}


def render_sarif(report: dict) -> str:
    """Render findings as SARIF 2.1.0 for code-scanning tools and CI."""
    files = report.get("files") or [report]
    codes: list[str] = []
    results = []
    for item in files:
        source = str(item.get("source", ""))
        if item.get("error"):
            code = "unreadable_file"
            if code not in codes:
                codes.append(code)
            fingerprint = hashlib.sha256(
                f"{source}\0{code}\0{item['error']}".encode()
            ).hexdigest()
            results.append({
                "ruleId": code,
                "level": "error",
                "message": {"text": f"Não foi possível ler a legenda: {item['error']}"},
                "locations": [{
                    "physicalLocation": {
                        "artifactLocation": {"uri": source},
                    },
                }],
                "partialFingerprints": {"captionqc/v1": fingerprint},
                "properties": {"format": item.get("format", "")},
            })
            continue
        for cue in item["cues"]:
            for issue in cue["issues"]:
                code = issue["code"]
                if code not in codes:
                    codes.append(code)
                fingerprint = hashlib.sha256(
                    (
                        f"{source}\0{cue['index']}\0{cue['start_ms']}\0"
                        f"{cue['end_ms']}\0{code}"
                    ).encode()
                ).hexdigest()
                results.append({
                    "ruleId": code,
                    "level": issue["severity"],
                    "message": {
                        "text": f"Legenda {cue['index']}: {issue['message']}"
                    },
                    "locations": [{
                        "physicalLocation": {
                            "artifactLocation": {"uri": source},
                            "region": {
                                "snippet": {
                                    "text": " / ".join(cue["lines"]),
                                },
                            },
                        },
                    }],
                    "partialFingerprints": {"captionqc/v1": fingerprint},
                    "properties": {
                        "cue": cue["index"],
                        "startMs": cue["start_ms"],
                        "endMs": cue["end_ms"],
                        "durationMs": cue["duration_ms"],
                        "cps": cue["cps"],
                        "identifier": cue.get("identifier"),
                    },
                })
    rules = [
        {
            "id": code,
            "name": "".join(part.title() for part in code.split("_")),
            "shortDescription": {
                "text": _RULE_DESCRIPTIONS.get(code, code.replace("_", " "))
            },
            "fullDescription": {
                "text": _RULE_DESCRIPTIONS.get(code, code.replace("_", " "))
            },
        }
        for code in codes
    ]
    sarif = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {
                "driver": {
                    "name": "CaptionQC",
                    "version": __version__,
                    "informationUri": "https://github.com/MuriloRip/captionqc",
                    "rules": rules,
                },
            },
            "results": results,
            "properties": {
                "profile": report.get("profile", "padrao"),
                "summary": report.get("summary", {}),
            },
        }],
    }
    return json.dumps(sarif, ensure_ascii=False, indent=2) + "\n"

def render_csv(report: dict) -> str:
    """One row per cue; batch reports add one row per unreadable file."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([
        "source", "format", "cue", "identifier", "settings", "start_ms",
        "end_ms", "duration_ms", "gap_to_next_ms", "line_count",
        "max_chars_per_line", "char_count", "cps", "status", "issue_codes",
        "issues", "text", "file_error",
    ])
    files = report.get("files") or [report]
    for item in files:
        if item.get("error"):
            writer.writerow([
                item.get("source", ""), item.get("format", ""), "", "", "",
                "", "", "", "", "", "", "", "", "unreadable", "", "", "",
                item["error"],
            ])
            continue
        for cue in item["cues"]:
            writer.writerow([
                item.get("source", ""),
                item.get("format", ""),
                cue["index"],
                cue.get("identifier") or "",
                cue.get("settings", ""),
                cue["start_ms"],
                cue["end_ms"],
                cue["duration_ms"],
                "" if cue["gap_to_next_ms"] is None else cue["gap_to_next_ms"],
                cue["line_count"],
                cue["max_chars_per_line"],
                cue["char_count"],
                "" if cue["cps"] is None else cue["cps"],
                cue["status"],
                ";".join(i["code"] for i in cue["issues"]),
                " | ".join(i["message"] for i in cue["issues"]),
                " / ".join(cue["lines"]),
                "",
            ])
    return output.getvalue()


def render_html(report: dict) -> str:
    if "files" in report:
        return _render_batch_html(report)
    summary = report["summary"]
    rows = []
    for cue in report["cues"]:
        issues = "<br>".join(
            f"[{html.escape(i['severity'])}] {html.escape(i['message'])}"
            for i in cue["issues"]
        ) or "—"
        text = "<br>".join(html.escape(line) for line in cue["lines"]) or "—"
        cps = f"{cue['cps']:.1f}" if cue["cps"] is not None else "—"
        gap = cue["gap_to_next_ms"] if cue["gap_to_next_ms"] is not None else "—"
        rows.append(
            "<tr>"
            f"<td>{cue['index']}</td>"
            f"<td>{format_timestamp(cue['start_ms'], 'vtt')} → {format_timestamp(cue['end_ms'], 'vtt')}</td>"
            f"<td>{cue['duration_ms']} ms</td><td>{gap}</td><td>{cps}</td>"
            f"<td>{cue['line_count']}</td><td>{cue['max_chars_per_line']}</td>"
            f"<td class=\"status-{cue['status']}\">{cue['status']}</td>"
            f"<td>{text}</td><td>{issues}</td></tr>"
        )
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>CaptionQC — {html.escape(report['source'])}</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 2rem; color: #1a1a1a; }}
table {{ border-collapse: collapse; width: 100%; font-size: 0.9rem; }}
th, td {{ border: 1px solid #ccc; padding: 0.4rem 0.6rem; text-align: left; vertical-align: top; }}
th {{ background: #f0f0f0; }}
.status-ok {{ color: #137333; font-weight: 600; }}
.status-warning {{ color: #b06000; font-weight: 600; }}
.status-error {{ color: #b3261e; font-weight: 600; }}
</style>
</head>
<body>
<h1>CaptionQC — relatório de qualidade de legendas</h1>
<p>Arquivo: <strong>{html.escape(report['source'])}</strong> ({html.escape(report['format'])}) ·
Legendas: {summary['total_cues']} ·
<span class="status-ok">ok: {summary['counts']['ok']}</span> ·
<span class="status-warning">alertas: {summary['counts']['warning']}</span> ·
<span class="status-error">erros: {summary['counts']['error']}</span> ·
Resultado geral: <span class="status-{summary['status']}">{summary['status']}</span></p>
<table>
<thead><tr><th>#</th><th>Tempo</th><th>Duração</th><th>Intervalo p/ próxima (ms)</th>
<th>Caracteres/s</th><th>Linhas</th><th>Maior linha</th><th>Status</th><th>Texto</th><th>Problemas</th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody>
</table>
</body>
</html>
"""


def _render_batch_html(report: dict) -> str:
    summary = report["summary"]
    summary_rows = []
    for item in summary.get("file_summaries", []):
        if item["status"] == "unreadable":
            worst = html.escape(item.get("error", "ilegível"))
        elif item["worst_cues"]:
            worst = "<br>".join(
                f"#{cue['index']} [{html.escape(cue['status'])}] "
                f"{html.escape(', '.join(cue['issue_codes']))}: "
                f"{html.escape(cue['text'])}"
                for cue in item["worst_cues"]
            )
        else:
            worst = "—"
        counts = item["counts"]
        summary_rows.append(
            "<tr>"
            f"<td>{html.escape(item['source'])}</td>"
            f"<td>{item['total_cues']}</td>"
            f"<td>{counts['ok']}</td><td>{counts['warning']}</td>"
            f"<td>{counts['error']}</td>"
            f"<td class=\"status-{item['status']}\">{item['status']}</td>"
            f"<td>{worst}</td></tr>"
        )
    file_summary_table = (
        "<h2>Resumo por arquivo</h2><table><thead><tr><th>Arquivo</th>"
        "<th>Legendas</th><th>Ok</th><th>Alertas</th><th>Erros</th>"
        "<th>Resultado</th><th>Piores legendas</th></tr></thead><tbody>"
        + chr(10).join(summary_rows)
        + "</tbody></table>"
    )
    sections = []
    for item in report["files"]:
        if item.get("error"):
            sections.append(
                f"<h2>{html.escape(item['source'])}</h2>"
                f"<p class=\"status-error\">Não foi possível ler: "
                f"{html.escape(item['error'])}</p>"
            )
        else:
            single = {
                "source": item["source"],
                "format": item["format"],
                "summary": item["summary"],
                "cues": item["cues"],
            }
            body = render_html(single)
            sections.append(body[body.index("<h1>"):body.rindex("</body>")])
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>CaptionQC — lote</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 2rem; color: #1a1a1a; }}
table {{ border-collapse: collapse; width: 100%; font-size: 0.9rem; margin-bottom: 2rem; }}
th, td {{ border: 1px solid #ccc; padding: 0.4rem 0.6rem; text-align: left; vertical-align: top; }}
th {{ background: #f0f0f0; }}
.status-ok {{ color: #137333; font-weight: 600; }}
.status-warning {{ color: #b06000; font-weight: 600; }}
.status-error, .status-unreadable {{ color: #b3261e; font-weight: 600; }}
</style>
</head>
<body>
<h1>CaptionQC — auditoria em lote</h1>
<p>Arquivos: {summary['files']} · Legendas: {summary['total_cues']} ·
ok: {summary['counts']['ok']} · alertas: {summary['counts']['warning']} ·
erros: {summary['counts']['error']} ·
ilegíveis: {summary['file_counts']['unreadable']} ·
Resultado geral: {summary['status']}</p>
{file_summary_table}
{chr(10).join(sections)}
</body>
</html>
"""


def normalize_spacing(lines: list[str]) -> list[str]:
    normalized = []
    for line in lines:
        parts = TAG_RE.split(line)
        tags = TAG_RE.findall(line)
        rebuilt = []
        for i, part in enumerate(parts):
            rebuilt.append(re.sub(r"[ \t]+", " ", part))
            if i < len(tags):
                rebuilt.append(tags[i])
        cleaned = "".join(rebuilt).strip()
        if cleaned:
            normalized.append(cleaned)
    return normalized



def _wrap_caption_text(text: str, thresholds: Thresholds) -> list[str] | None:
    words = text.split()
    if not words:
        return None
    lines: list[str] = []
    current = ""
    for word in words:
        if len(word) > thresholds.max_chars_per_line_error:
            return None
        candidate = f"{current} {word}".strip()
        if len(candidate) <= thresholds.max_chars_per_line:
            current = candidate
        elif current:
            lines.append(current)
            current = word
        else:
            current = word
    if current:
        lines.append(current)
    if len(lines) > thresholds.max_lines:
        return None
    return lines


def _split_candidate(cue: Cue, thresholds: Thresholds) -> tuple[Cue, Cue] | None:
    """Split one long cue only at punctuation and only with ample time."""
    if any(TAG_RE.search(line) for line in cue.lines):
        return None
    text = cue.visible_text
    too_long = (
        cue.char_count > thresholds.max_chars_per_line * thresholds.max_lines
        or len(cue.lines) > thresholds.max_lines
        or max((len(line) for line in cue.lines), default=0)
        > thresholds.max_chars_per_line_error
        or (cue.cps is not None and cue.cps > thresholds.max_cps_warning)
    )
    if not too_long:
        return None
    available = cue.duration_ms - thresholds.min_gap_ms
    if available < 2 * thresholds.min_duration_ms:
        return None

    boundaries = []
    for match in re.finditer(r"[.!?;:…](?=\s|$)|[,—–](?=\s)", text):
        cut = match.end()
        left, right = text[:cut].strip(), text[cut:].strip()
        if len(left) < 12 or len(right) < 12:
            continue
        left_lines = _wrap_caption_text(left, thresholds)
        right_lines = _wrap_caption_text(right, thresholds)
        if left_lines is None or right_lines is None:
            continue
        total_chars = len(left) + len(right)
        left_duration = round(available * len(left) / total_chars)
        right_duration = available - left_duration
        if (
            left_duration < thresholds.min_duration_ms
            or right_duration < thresholds.min_duration_ms
        ):
            continue
        if (
            len(left) / (left_duration / 1000) > thresholds.max_cps_warning
            or len(right) / (right_duration / 1000)
            > thresholds.max_cps_warning
        ):
            continue
        balance = abs(len(left) - len(right))
        punctuation_rank = 0 if match.group() in ".!?…;" else 1
        boundaries.append((
            punctuation_rank,
            balance,
            left,
            right,
            left_lines,
            right_lines,
            left_duration,
        ))
    if not boundaries:
        return None
    _, _, _, _, left_lines, right_lines, left_duration = min(boundaries)
    split_end = cue.start_ms + left_duration
    second_start = split_end + thresholds.min_gap_ms
    second_identifier = f"{cue.identifier}-2" if cue.identifier else None
    return (
        Cue(cue.index, cue.start_ms, split_end, left_lines,
            cue.identifier, cue.settings),
        Cue(cue.index, second_start, cue.end_ms, right_lines,
            second_identifier, cue.settings),
    )

def apply_safe_fixes(
    cues: list[Cue],
    thresholds: Thresholds | None = None,
    *,
    split_long: bool = False,
) -> tuple[list[Cue], list[str]]:
    """Apply only safe corrections: sort, normalize spacing, trim simple overlap.

    Splitting a long cue is opt-in and happens only at a natural
    punctuation boundary when both parts keep the recommended duration and
    reading speed. Overlap is trimmed by moving the earlier cue's end to the next cue's start
    minus the minimum gap, so the corrected copy does not gain a short-gap
    warning; that target is used only when the earlier cue keeps at least the
    minimum error duration. When it does not fit, the end falls back to the
    next cue's start (gap 0), and when even that would zero the duration the
    overlap is left untouched. Anything that would require guessing
    (rewriting text, retiming speech) is reported in the returned notes.
    """
    t = thresholds or Thresholds()
    notes: list[str] = []
    fixed = [Cue(c.index, c.start_ms, c.end_ms, normalize_spacing(c.lines), c.identifier, c.settings) for c in cues]
    if any(f.lines != c.lines for f, c in zip(fixed, cues)):
        notes.append("espaçamento normalizado")
    ordered = sorted(fixed, key=lambda c: (c.start_ms, c.end_ms))
    if [c.index for c in ordered] != [c.index for c in fixed]:
        notes.append("legendas reordenadas por tempo de início")
    if split_long:
        split_cues: list[Cue] = []
        for cue in ordered:
            pair = _split_candidate(cue, t)
            if pair is None:
                split_cues.append(cue)
            else:
                split_cues.extend(pair)
                notes.append(
                    f"legenda longa dividida: legenda original {cue.index} "
                    "separada em duas no ponto natural"
                )
        ordered = split_cues
    for current, nxt in zip(ordered, ordered[1:]):
        if current.end_ms > nxt.start_ms:
            with_gap = nxt.start_ms - t.min_gap_ms
            if with_gap - current.start_ms >= t.min_duration_error_ms:
                new_end = with_gap
            elif nxt.start_ms > current.start_ms:
                new_end = nxt.start_ms
            else:
                new_end = None
            if new_end is not None:
                notes.append(
                    f"sobreposição removida: fim da legenda {current.index} "
                    f"ajustado de {current.end_ms} ms para {new_end} ms"
                )
                current.end_ms = new_end
            else:
                notes.append(
                    f"sobreposição não corrigida na legenda {current.index}: "
                    "ajustar o fim zeraria a duração"
                )
    for i, cue in enumerate(ordered, start=1):
        cue.index = i
    return ordered, notes


def render_captions(cues: list[Cue], fmt: str) -> str:
    blocks = []
    if fmt == "vtt":
        blocks.append("WEBVTT")
    for cue in cues:
        timing = (
            f"{format_timestamp(cue.start_ms, fmt)} --> "
            f"{format_timestamp(cue.end_ms, fmt)}"
        )
        if fmt == "vtt" and cue.settings:
            timing = f"{timing} {cue.settings}"
        if fmt == "srt":
            blocks.append("\n".join([str(cue.index), timing, *cue.lines]))
        else:
            parts = []
            if cue.identifier:
                parts.append(cue.identifier)
            parts.extend([timing, *cue.lines])
            blocks.append("\n".join(parts))
    return "\n\n".join(blocks) + "\n"
