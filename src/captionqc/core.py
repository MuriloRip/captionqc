"""Core parsing, quality checks, safe fixes and report rendering for CaptionQC.

Standard library only. All times are stored as integer milliseconds to avoid
floating-point drift in overlap/gap calculations.
"""
from __future__ import annotations

import csv
import difflib
import hashlib
import html
import io
import json
import math
import re
import statistics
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

ASS_OVERRIDE_RE = re.compile(r"\{[^}]*\}")
ASS_DRAWING_RE = re.compile(
    r"\{[^}]*\\p[1-9][^}]*\}.*?\{[^}]*\\p0[^}]*\}", re.DOTALL
)


def _visible_line(line: str) -> str:
    """Visible text of one line: no HTML tags, no ASS override/drawing."""
    text = ASS_DRAWING_RE.sub("", line)
    text = ASS_OVERRIDE_RE.sub("", text)
    text = TAG_RE.sub("", text)
    return text.replace("\\h", " ").strip()


@dataclass
class Cue:
    index: int  # 1-based position in the source file
    start_ms: int
    end_ms: int
    lines: list[str] = field(default_factory=list)
    identifier: str | None = None  # WebVTT cue identifier, when present
    settings: str = ""  # WebVTT cue settings after the end timestamp
    style: str = ""  # ASS/SSA style name, when present
    speaker: str = ""  # ASS/SSA Name/Actor field, when present
    ass_format: tuple[str, ...] = ()  # original ASS/SSA Events field order
    ass_fields: tuple[str, ...] = ()  # original ASS/SSA field values

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    @property
    def visible_text(self) -> str:
        """Text without markup tags, lines joined by a single space."""
        parts = [_visible_line(line) for line in self.lines]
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
    style: str = ""
    speaker: str = ""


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
    if fmt in ("ass", "ssa"):
        centis = round(millis / 10)
        if centis == 100:
            return format_timestamp(ms + 10, fmt)
        return f"{hours}:{minutes:02d}:{seconds:02d}.{centis:02d}"
    sep = "," if fmt == "srt" else "."
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{sep}{millis:03d}"


def detect_format(path: str | Path, content: str) -> str:
    suffix = Path(path).suffix.lower()
    if suffix == ".srt":
        return "srt"
    if suffix == ".vtt":
        return "vtt"
    if suffix in (".ass", ".ssa"):
        return suffix.lstrip(".")
    stripped = content.lstrip("\ufeff \r\n")
    if stripped.startswith("WEBVTT"):
        return "vtt"
    lowered = stripped.lower()
    if "[events]" in lowered and ("dialogue:" in lowered or "format:" in lowered):
        return "ass"
    raise ValueError("formato não suportado: use um arquivo .srt, .vtt, .ass ou .ssa")


def parse_captions(content: str, fmt: str) -> list[Cue]:
    """Parse SRT or VTT content into cues.

    Handles: BOM, CRLF, VTT header/NOTE/STYLE/REGION blocks, cue identifiers
    and cue settings after the end timestamp. Raises ValueError with the
    offending block when a timing line cannot be parsed.
    """
    content = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if fmt in ("ass", "ssa"):
        return _parse_ass(content, fmt)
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



def _parse_ass_timestamp(value: str) -> int:
    """ASS/SSA time: H:MM:SS.cc (centiseconds; milliseconds tolerated)."""
    match = re.fullmatch(r"(\d+):(\d{2}):(\d{2})\.(\d{1,3})", value.strip())
    if not match:
        raise ValueError(f"timestamp ASS/SSA inválido: {value!r}")
    hours, minutes, seconds, frac = match.groups()
    if int(minutes) >= 60 or int(seconds) >= 60:
        raise ValueError(f"timestamp ASS/SSA inválido: {value!r}")
    millis = int((frac + "000")[:3]) if len(frac) == 3 else int(frac.ljust(2, "0")) * 10
    return ((int(hours) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + millis


def _parse_ass(content: str, fmt: str) -> list[Cue]:
    """Parse the [Events] section of an ASS/SSA file.

    Only Dialogue lines become cues; Comment lines are production notes and
    are skipped. Field order comes from the section's Format line, so files
    from different editors (and old SSA layouts) parse the same way. Style
    and Name/Actor are kept on the cue; override tags stay in the text lines
    so a corrected copy does not lose positioning or karaoke timing.
    """
    section = ""
    fields: list[str] | None = None
    cues: list[Cue] = []
    saw_events = False
    for raw_line in content.split("\n"):
        line = raw_line.strip()
        if not line or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().casefold()
            saw_events = saw_events or section == "events"
            continue
        if section != "events":
            continue
        key, sep, rest = line.partition(":")
        if not sep:
            continue
        key = key.strip().casefold()
        rest = rest.strip()
        if key == "format":
            fields = [part.strip() for part in rest.split(",")]
            lowered = [part.casefold() for part in fields]
            for required in ("start", "end", "text"):
                if required not in lowered:
                    raise ValueError(
                        f"Format de Events sem o campo {required.capitalize()}"
                    )
            continue
        if key == "comment":
            continue
        if key != "dialogue":
            continue
        if fields is None:
            raise ValueError("linha Dialogue antes do Format da seção [Events]")
        values = rest.split(",", len(fields) - 1)
        if len(values) != len(fields):
            raise ValueError(
                f"linha Dialogue com {len(values)} campos, esperado {len(fields)}: "
                f"{line[:80]!r}"
            )
        record = {
            name.casefold(): value.strip()
            for name, value in zip(fields, values)
        }
        text = record["text"].replace("\\N", "\n").replace("\\n", "\n")
        cues.append(
            Cue(
                index=len(cues) + 1,
                start_ms=_parse_ass_timestamp(record["start"]),
                end_ms=_parse_ass_timestamp(record["end"]),
                lines=text.split("\n"),
                style=record.get("style", ""),
                speaker=record.get("name") or record.get("actor", ""),
                ass_format=tuple(fields),
                ass_fields=tuple(values),
            )
        )
    if not saw_events:
        raise ValueError("arquivo ASS/SSA sem seção [Events]")
    if fields is None:
        raise ValueError("seção [Events] sem linha Format")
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

        line_lengths = [len(_visible_line(line)) for line in cue.lines]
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
            style=cue.style,
            speaker=cue.speaker,
        ))
    return reports



def compute_rhythm(items: list) -> dict:
    """Reading rhythm per minute plus whole-file pace and longest silence.

    ``items`` are Cue or CueReport objects. A cue counts in the minute where
    it starts; speaking time is clipped to each minute window, so a cue
    crossing a boundary contributes to both. The last minute window ends at
    the last cue end instead of pretending a full minute of silence.
    """
    rows = []
    for item in items:
        text = item.visible_text if hasattr(item, "visible_text") else " ".join(
            _visible_line(line) for line in item.lines
        )
        rows.append({
            "index": item.index,
            "start_ms": item.start_ms,
            "end_ms": item.end_ms,
            "char_count": item.char_count,
            "word_count": len(text.split()),
            "status": getattr(item, "status", "ok"),
            "cps": item.cps,
        })
    if not rows:
        return {
            "duration_ms": 0, "speaking_ms": 0, "coverage_ratio": 0.0,
            "cues_per_minute": 0.0, "chars_per_minute": 0.0,
            "busiest_minute": None, "longest_silence": None, "minutes": [],
        }
    first_start = min(row["start_ms"] for row in rows)
    last_end = max(row["end_ms"] for row in rows)
    span_ms = max(0, last_end - first_start)
    merged: list[list[int]] = []
    for start, end in sorted((r["start_ms"], r["end_ms"]) for r in rows if r["end_ms"] > r["start_ms"]):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    minute_count = int(last_end // 60_000) + 1
    minutes = []
    for minute in range(minute_count):
        window_start = minute * 60_000
        window_end = min(window_start + 60_000, max(last_end, window_start))
        window_ms = max(0, window_end - window_start)
        starting = [r for r in rows if window_start <= r["start_ms"] < window_start + 60_000]
        speaking = sum(
            max(0, min(end, window_start + 60_000) - max(start, window_start))
            for start, end in merged
        )
        speaking = min(speaking, window_ms) if window_ms else speaking
        chars = sum(r["char_count"] for r in starting)
        cue_duration = sum(max(0, r["end_ms"] - r["start_ms"]) for r in starting)
        minutes.append({
            "minute": minute,
            "start_ms": window_start,
            "end_ms": window_end,
            "cue_count": len(starting),
            "char_count": chars,
            "word_count": sum(r["word_count"] for r in starting),
            "speaking_ms": speaking,
            "silence_ms": max(0, window_ms - speaking),
            "coverage_ratio": round(speaking / window_ms, 4) if window_ms else 0.0,
            "avg_cps": round(chars / (cue_duration / 1000), 2) if cue_duration else None,
            "max_cps": max((r["cps"] for r in starting if r["cps"] is not None), default=None),
            "warning_count": sum(r["status"] == "warning" for r in starting),
            "error_count": sum(r["status"] == "error" for r in starting),
        })
    speaking_total = sum(end - start for start, end in merged)
    longest = None
    ordered = sorted(rows, key=lambda r: (r["start_ms"], r["end_ms"]))
    running_end = None
    running_index = None
    for row in ordered:
        if running_end is not None and row["start_ms"] > running_end:
            gap = row["start_ms"] - running_end
            if longest is None or gap > longest["gap_ms"]:
                longest = {
                    "gap_ms": gap,
                    "after_cue": running_index,
                    "before_cue": row["index"],
                    "start_ms": running_end,
                    "end_ms": row["start_ms"],
                }
        if running_end is None or row["end_ms"] > running_end:
            running_end = row["end_ms"]
            running_index = row["index"]
    busiest = max(minutes, key=lambda m: (m["char_count"], m["cue_count"], -m["minute"]))
    span_minutes = span_ms / 60_000
    return {
        "duration_ms": span_ms,
        "first_start_ms": first_start,
        "last_end_ms": last_end,
        "speaking_ms": speaking_total,
        "coverage_ratio": round(speaking_total / span_ms, 4) if span_ms else 0.0,
        "cues_per_minute": round(len(rows) / span_minutes, 2) if span_minutes else 0.0,
        "chars_per_minute": round(sum(r["char_count"] for r in rows) / span_minutes, 2) if span_minutes else 0.0,
        "busiest_minute": {
            "minute": busiest["minute"],
            "cue_count": busiest["cue_count"],
            "char_count": busiest["char_count"],
        },
        "longest_silence": longest,
        "minutes": minutes,
    }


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
        "rhythm": compute_rhythm(reports),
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
                "rhythm": {
                    key: summary.get("rhythm", {}).get(key)
                    for key in (
                        "duration_ms", "coverage_ratio", "cues_per_minute",
                        "chars_per_minute", "busiest_minute", "longest_silence",
                    )
                },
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


def _cue_snapshot(cue: Cue) -> dict:
    return {
        "index": cue.index,
        "start_ms": cue.start_ms,
        "end_ms": cue.end_ms,
        "duration_ms": cue.duration_ms,
        "style": cue.style,
        "speaker": cue.speaker,
        "text": cue.visible_text,
    }


def _text_similarity(left: Cue, right: Cue) -> float:
    a = _normalized_visible_text(left)
    b = _normalized_visible_text(right)
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _align_cues(source: list[Cue], reference: list[Cue]) -> list[tuple[int, int]]:
    """Sequence alignment of two cue lists from the same video.

    Dynamic programming over cue order, banded around the diagonal so a
    feature-length file stays fast. A pair scores well when start/end are
    close, the cues overlap and the text resembles; skipping a cue costs a
    fixed penalty, which is how a missing or extra cue shows up instead of
    shifting every later pair. Text is only a bonus, so a translation still
    aligns by timing and order.
    """
    n, m = len(source), len(reference)
    if not n or not m:
        return []
    band = max(60, abs(n - m) + 30)
    skip = -30.0
    # A constant shift must not look like every cue is wrong: estimate it
    # first from the most common start difference, then score residuals.
    diffs = []
    for i, a in enumerate(source):
        for b in reference[max(0, i - band): i + band + 1]:
            diff = a.start_ms - b.start_ms
            if abs(diff) <= 30_000:
                diffs.append(diff)
    estimated_offset = 0
    if diffs:
        bins: dict[int, int] = {}
        for diff in diffs:
            key = round(diff / 100)
            bins[key] = bins.get(key, 0) + 1
        best_bin, best_count = max(bins.items(), key=lambda item: item[1])
        if best_count >= 2:
            near = [d for d in diffs if abs(d - best_bin * 100) <= 250]
            estimated_offset = int(statistics.median(near))

    def pair_score(i: int, j: int) -> float | None:
        a, b = source[i], reference[j]
        start_diff = abs((a.start_ms - b.start_ms) - estimated_offset)
        end_diff = abs((a.end_ms - b.end_ms) - estimated_offset)
        similarity = _text_similarity(a, b)
        if start_diff > 5_000 and similarity < 0.8:
            return None
        overlap = max(0, min(a.end_ms, b.end_ms) - max(a.start_ms, b.start_ms))
        shortest = max(1, min(a.duration_ms, b.duration_ms))
        return (
            60.0
            - min(70.0, start_diff / 80.0)
            - min(30.0, end_diff / 160.0)
            + similarity * 45.0
            + (overlap / shortest) * 20.0
        )

    neg = float("-inf")
    # dp rows as dicts over the band; choice records the winning move.
    prev: dict[int, float] = {0: 0.0}
    choices: list[dict[int, str]] = []
    for i in range(n + 1):
        cur: dict[int, float] = {}
        choice: dict[int, str] = {}
        lo = max(0, i - band)
        hi = min(m, i + band)
        for j in range(lo, hi + 1):
            if i == 0 and j == 0:
                cur[j] = 0.0
                continue
            best, move = neg, ""
            if j > 0 and (j - 1) in cur and cur[j - 1] + skip > best:
                best, move = cur[j - 1] + skip, "skip_reference"
            if i > 0 and j in prev and prev[j] + skip > best:
                best, move = prev[j] + skip, "skip_source"
            if i > 0 and j > 0 and (j - 1) in prev:
                score = pair_score(i - 1, j - 1)
                if score is not None and prev[j - 1] + score > best:
                    best, move = prev[j - 1] + score, "pair"
            if move:
                cur[j] = best
                choice[j] = move
        choices.append(choice)
        prev = cur
    if m not in prev:
        # Counts differ by more than the band: fall back to pairing by order.
        return [(i, i) for i in range(min(n, m))]
    pairs: list[tuple[int, int]] = []
    i, j = n, m
    while i > 0 or j > 0:
        move = choices[i].get(j)
        if move == "pair":
            pairs.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif move == "skip_source":
            i -= 1
        elif move == "skip_reference":
            j -= 1
        else:  # pragma: no cover - defensive; band edge
            break
    pairs.reverse()
    return pairs


def compare_captions(
    source: list[Cue],
    reference: list[Cue],
    tolerance_ms: int = 250,
    error_ms: int = 1000,
) -> dict:
    """Compare two subtitle files of the same video, cue by cue.

    Offset is source minus reference: positive means the source cue appears
    late. The summary separates a constant shift (median offset, fixable by
    moving every cue) from drift (offset growing over time, typical of a
    frame-rate mismatch), and lists cues that exist on only one side.
    """
    if tolerance_ms < 0 or error_ms < tolerance_ms:
        raise ValueError(
            "a tolerância de sincronia deve ser não negativa e não superar o erro"
        )
    aligned = _align_cues(source, reference)
    matched_source = {i for i, _ in aligned}
    matched_reference = {j for _, j in aligned}
    pairs = []
    counts = {"ok": 0, "warning": 0, "error": 0}
    for i, j in aligned:
        a, b = source[i], reference[j]
        start_offset = a.start_ms - b.start_ms
        end_offset = a.end_ms - b.end_ms
        worst = max(abs(start_offset), abs(end_offset))
        status = (
            "ok" if worst <= tolerance_ms
            else "warning" if worst <= error_ms
            else "error"
        )
        counts[status] += 1
        issues = []
        if status != "ok":
            direction = "atrasada" if start_offset > 0 else "adiantada"
            issues.append({
                "code": "sync_offset",
                "severity": status,
                "message": (
                    f"começa {abs(start_offset)} ms {direction} em relação "
                    f"à referência (fim: {end_offset:+d} ms)"
                ),
            })
        if abs(a.duration_ms - b.duration_ms) > error_ms:
            issues.append({
                "code": "duration_mismatch",
                "severity": "warning",
                "message": (
                    f"duração difere {abs(a.duration_ms - b.duration_ms)} ms "
                    "da referência"
                ),
            })
        pairs.append({
            "source_index": a.index,
            "reference_index": b.index,
            "source_start_ms": a.start_ms,
            "source_end_ms": a.end_ms,
            "reference_start_ms": b.start_ms,
            "reference_end_ms": b.end_ms,
            "start_offset_ms": start_offset,
            "end_offset_ms": end_offset,
            "duration_diff_ms": a.duration_ms - b.duration_ms,
            "text_similarity": round(_text_similarity(a, b), 3),
            "status": status,
            "issues": issues,
            "source_text": a.visible_text,
            "reference_text": b.visible_text,
        })
    only_source = [
        _cue_snapshot(cue) for pos, cue in enumerate(source)
        if pos not in matched_source
    ]
    only_reference = [
        _cue_snapshot(cue) for pos, cue in enumerate(reference)
        if pos not in matched_reference
    ]
    offsets = [pair["start_offset_ms"] for pair in pairs]
    median_offset = int(statistics.median(offsets)) if offsets else 0
    mean_offset = round(statistics.fmean(offsets), 1) if offsets else 0.0
    abs_sorted = sorted(abs(value) for value in offsets)
    p95 = (
        abs_sorted[min(len(abs_sorted) - 1, math.ceil(0.95 * len(abs_sorted)) - 1)]
        if abs_sorted else 0
    )
    drift_ms_per_minute = 0.0
    if len(pairs) >= 2:
        xs = [pair["reference_start_ms"] / 60_000 for pair in pairs]
        ys = [float(pair["start_offset_ms"]) for pair in pairs]
        mean_x, mean_y = statistics.fmean(xs), statistics.fmean(ys)
        denominator = sum((x - mean_x) ** 2 for x in xs)
        if denominator > 0:
            drift_ms_per_minute = round(
                sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
                / denominator,
                1,
            )
    if counts["error"] or only_source or only_reference:
        status = "error"
    elif counts["warning"]:
        status = "warning"
    else:
        status = "ok"
    return {
        "summary": {
            "status": status,
            "source_cues": len(source),
            "reference_cues": len(reference),
            "matched_pairs": len(pairs),
            "counts": counts,
            "only_in_source": len(only_source),
            "only_in_reference": len(only_reference),
            "tolerance_ms": tolerance_ms,
            "error_ms": error_ms,
            "median_start_offset_ms": median_offset,
            "mean_start_offset_ms": mean_offset,
            "p95_abs_start_offset_ms": p95,
            "max_abs_start_offset_ms": max(abs_sorted, default=0),
            "drift_ms_per_minute": drift_ms_per_minute,
            "suggested_shift_ms": -median_offset if pairs else 0,
            "systematic_shift": bool(pairs) and abs(median_offset) > tolerance_ms,
        },
        "pairs": pairs,
        "only_in_source": only_source,
        "only_in_reference": only_reference,
    }


def build_compare_report(
    source: str,
    source_format: str,
    source_cues: list[Cue],
    reference: str,
    reference_format: str,
    reference_cues: list[Cue],
    tolerance_ms: int = 250,
    error_ms: int = 1000,
) -> dict:
    comparison = compare_captions(
        source_cues, reference_cues, tolerance_ms, error_ms
    )
    return {
        "tool": "CaptionQC",
        "version": __version__,
        "mode": "compare",
        "source": source,
        "format": source_format,
        "reference": reference,
        "reference_format": reference_format,
        "summary": comparison["summary"],
        "pairs": comparison["pairs"],
        "only_in_source": comparison["only_in_source"],
        "only_in_reference": comparison["only_in_reference"],
        "rhythm": {
            "source": compute_rhythm(source_cues),
            "reference": compute_rhythm(reference_cues),
        },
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
    "sync_offset": "Legenda dessincronizada em relação à referência.",
    "duration_mismatch": "Duração muito diferente da legenda de referência.",
    "unmatched_cue": "Legenda sem correspondente no outro arquivo.",
}


def render_sarif(report: dict) -> str:
    """Render findings as SARIF 2.1.0 for code-scanning tools and CI."""
    if report.get("mode") == "compare":
        return _render_compare_sarif(report)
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
                        "style": cue.get("style", ""),
                        "speaker": cue.get("speaker", ""),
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


def _render_compare_sarif(report: dict) -> str:
    codes: list[str] = []
    results = []

    def add(code, level, message, cue_index, text, properties):
        if code not in codes:
            codes.append(code)
        fingerprint = hashlib.sha256(
            f"{report['source']}\0{report['reference']}\0{cue_index}\0{code}".encode()
        ).hexdigest()
        results.append({
            "ruleId": code,
            "level": level,
            "message": {"text": message},
            "locations": [{
                "physicalLocation": {
                    "artifactLocation": {"uri": report["source"]},
                    "region": {"snippet": {"text": text}},
                },
            }],
            "partialFingerprints": {"captionqc/v1": fingerprint},
            "properties": properties,
        })

    for pair in report["pairs"]:
        for issue in pair["issues"]:
            add(
                issue["code"], issue["severity"],
                f"Legenda {pair['source_index']}: {issue['message']}",
                pair["source_index"], pair["source_text"],
                {
                    "referenceCue": pair["reference_index"],
                    "startOffsetMs": pair["start_offset_ms"],
                    "endOffsetMs": pair["end_offset_ms"],
                    "textSimilarity": pair["text_similarity"],
                },
            )
    for side, key in (("origem", "only_in_source"), ("referência", "only_in_reference")):
        for cue in report[key]:
            add(
                "unmatched_cue", "error",
                f"Legenda {cue['index']} só existe na {side}: {cue['text']}",
                f"{key}-{cue['index']}", cue["text"],
                {"side": side, "startMs": cue["start_ms"], "endMs": cue["end_ms"]},
            )
    rules = [
        {
            "id": code,
            "name": "".join(part.title() for part in code.split("_")),
            "shortDescription": {"text": _RULE_DESCRIPTIONS.get(code, code)},
            "fullDescription": {"text": _RULE_DESCRIPTIONS.get(code, code)},
        }
        for code in codes
    ]
    sarif = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {
                "name": "CaptionQC",
                "version": __version__,
                "informationUri": "https://github.com/MuriloRip/captionqc",
                "rules": rules,
            }},
            "results": results,
            "properties": {"mode": "compare", "summary": report["summary"]},
        }],
    }
    return json.dumps(sarif, ensure_ascii=False, indent=2) + "\n"


def _render_compare_csv(report: dict) -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([
        "source", "reference", "source_cue", "reference_cue",
        "source_start_ms", "source_end_ms", "reference_start_ms",
        "reference_end_ms", "start_offset_ms", "end_offset_ms",
        "duration_diff_ms", "text_similarity", "status", "issue_codes",
        "issues", "source_text", "reference_text",
    ])
    for pair in report["pairs"]:
        writer.writerow([
            report["source"], report["reference"], pair["source_index"],
            pair["reference_index"], pair["source_start_ms"],
            pair["source_end_ms"], pair["reference_start_ms"],
            pair["reference_end_ms"], pair["start_offset_ms"],
            pair["end_offset_ms"], pair["duration_diff_ms"],
            pair["text_similarity"], pair["status"],
            ";".join(i["code"] for i in pair["issues"]),
            " | ".join(i["message"] for i in pair["issues"]),
            pair["source_text"], pair["reference_text"],
        ])
    for cue in report["only_in_source"]:
        writer.writerow([
            report["source"], report["reference"], cue["index"], "",
            cue["start_ms"], cue["end_ms"], "", "", "", "", "", "",
            "only_in_source", "unmatched_cue",
            "legenda sem correspondente na referência", cue["text"], "",
        ])
    for cue in report["only_in_reference"]:
        writer.writerow([
            report["source"], report["reference"], "", cue["index"],
            "", "", cue["start_ms"], cue["end_ms"], "", "", "", "",
            "only_in_reference", "unmatched_cue",
            "legenda sem correspondente na origem", "", cue["text"],
        ])
    return output.getvalue()


def render_rhythm_csv(report: dict) -> str:
    """One row per minute, for a single file, a batch or a comparison."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([
        "source", "minute", "start_ms", "end_ms", "cue_count", "char_count",
        "word_count", "speaking_ms", "silence_ms", "coverage_ratio",
        "avg_cps", "max_cps", "warning_count", "error_count",
    ])
    if report.get("mode") == "compare":
        series = [
            (report["source"], report["rhythm"]["source"]),
            (report["reference"], report["rhythm"]["reference"]),
        ]
    elif report.get("files"):
        series = [
            (item["source"], item["summary"]["rhythm"])
            for item in report["files"] if not item.get("error")
        ]
    else:
        series = [(report["source"], report["summary"]["rhythm"])]
    for source, rhythm in series:
        for minute in rhythm["minutes"]:
            writer.writerow([
                source, minute["minute"], minute["start_ms"], minute["end_ms"],
                minute["cue_count"], minute["char_count"], minute["word_count"],
                minute["speaking_ms"], minute["silence_ms"],
                minute["coverage_ratio"],
                "" if minute["avg_cps"] is None else minute["avg_cps"],
                "" if minute["max_cps"] is None else minute["max_cps"],
                minute["warning_count"], minute["error_count"],
            ])
    return output.getvalue()


def render_csv(report: dict) -> str:
    """One row per cue; batch reports add one row per unreadable file."""
    if report.get("mode") == "compare":
        return _render_compare_csv(report)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([
        "source", "format", "cue", "identifier", "settings", "start_ms",
        "end_ms", "duration_ms", "gap_to_next_ms", "line_count",
        "max_chars_per_line", "char_count", "cps", "status", "issue_codes",
        "issues", "text", "file_error", "style", "speaker",
    ])
    files = report.get("files") or [report]
    for item in files:
        if item.get("error"):
            writer.writerow([
                item.get("source", ""), item.get("format", ""), "", "", "",
                "", "", "", "", "", "", "", "", "unreadable", "", "", "",
                item["error"], "", "",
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
                cue.get("style", ""),
                cue.get("speaker", ""),
            ])
    return output.getvalue()



def _rhythm_html(rhythm: dict) -> str:
    if not rhythm or not rhythm.get("minutes"):
        return ""
    busiest = rhythm.get("busiest_minute") or {}
    silence = rhythm.get("longest_silence")
    silence_text = (
        f"maior silêncio de {silence['gap_ms']} ms entre as legendas "
        f"{silence['after_cue']} e {silence['before_cue']}"
        if silence else "sem silêncio entre legendas"
    )
    max_chars = max((m["char_count"] for m in rhythm["minutes"]), default=0) or 1
    rows = []
    for minute in rhythm["minutes"]:
        width = round(100 * minute["char_count"] / max_chars)
        avg = f"{minute['avg_cps']:.1f}" if minute["avg_cps"] is not None else "—"
        rows.append(
            "<tr>"
            f"<td>{minute['minute']}</td><td>{minute['cue_count']}</td>"
            f"<td>{minute['char_count']}</td><td>{minute['word_count']}</td>"
            f"<td>{minute['speaking_ms']} ms</td><td>{minute['silence_ms']} ms</td>"
            f"<td>{minute['coverage_ratio'] * 100:.0f}%</td><td>{avg}</td>"
            f"<td><div class=\"bar\" style=\"width:{width}%\"></div></td></tr>"
        )
    return (
        "<h2>Ritmo por minuto</h2>"
        f"<p>{rhythm['cues_per_minute']:.1f} legendas/min · "
        f"{rhythm['chars_per_minute']:.0f} caracteres/min · "
        f"fala em {rhythm['coverage_ratio'] * 100:.0f}% do trecho · "
        f"minuto mais cheio: {busiest.get('minute', '—')} "
        f"({busiest.get('char_count', 0)} caracteres) · {silence_text}.</p>"
        "<table><thead><tr><th>Minuto</th><th>Legendas</th><th>Caracteres</th>"
        "<th>Palavras</th><th>Fala</th><th>Silêncio</th><th>Cobertura</th>"
        "<th>CPS médio</th><th>Volume</th></tr></thead><tbody>"
        + chr(10).join(rows)
        + "</tbody></table>"
    )


def _render_compare_html(report: dict) -> str:
    summary = report["summary"]
    rows = []
    for pair in report["pairs"]:
        issues = "<br>".join(
            f"[{html.escape(i['severity'])}] {html.escape(i['message'])}"
            for i in pair["issues"]
        ) or "—"
        rows.append(
            "<tr>"
            f"<td>{pair['source_index']} ↔ {pair['reference_index']}</td>"
            f"<td>{format_timestamp(pair['source_start_ms'], 'vtt')}</td>"
            f"<td>{format_timestamp(pair['reference_start_ms'], 'vtt')}</td>"
            f"<td>{pair['start_offset_ms']:+d} ms</td>"
            f"<td>{pair['end_offset_ms']:+d} ms</td>"
            f"<td>{pair['text_similarity']:.2f}</td>"
            f"<td class=\"status-{pair['status']}\">{pair['status']}</td>"
            f"<td>{html.escape(pair['source_text'])}</td>"
            f"<td>{html.escape(pair['reference_text'])}</td>"
            f"<td>{issues}</td></tr>"
        )
    unmatched = []
    for side, key in (("só na origem", "only_in_source"),
                      ("só na referência", "only_in_reference")):
        for cue in report[key]:
            unmatched.append(
                f"<li>#{cue['index']} ({side}, "
                f"{format_timestamp(cue['start_ms'], 'vtt')}): "
                f"{html.escape(cue['text'])}</li>"
            )
    unmatched_html = (
        "<h2>Sem correspondente</h2><ul>" + chr(10).join(unmatched) + "</ul>"
        if unmatched else ""
    )
    shift_note = (
        f"Deslocamento sistemático de {summary['median_start_offset_ms']:+d} ms: "
        f"mover todas as legendas em {summary['suggested_shift_ms']:+d} ms "
        "alinha a origem com a referência."
        if summary["systematic_shift"] else
        "Sem deslocamento sistemático acima da tolerância."
    )
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>CaptionQC — comparação de sincronia</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 2rem; color: #1a1a1a; }}
table {{ border-collapse: collapse; width: 100%; font-size: 0.9rem; margin-bottom: 2rem; }}
th, td {{ border: 1px solid #ccc; padding: 0.4rem 0.6rem; text-align: left; vertical-align: top; }}
th {{ background: #f0f0f0; }}
.status-ok {{ color: #137333; font-weight: 600; }}
.status-warning {{ color: #b06000; font-weight: 600; }}
.status-error {{ color: #b3261e; font-weight: 600; }}
.bar {{ background: #2563eb; height: 0.8rem; min-width: 2px; }}
</style>
</head>
<body>
<h1>CaptionQC — comparação de sincronia</h1>
<p>Origem: <strong>{html.escape(report['source'])}</strong> ({html.escape(report['format'])}) ·
Referência: <strong>{html.escape(report['reference'])}</strong> ({html.escape(report['reference_format'])}) ·
Pares: {summary['matched_pairs']} ·
ok: {summary['counts']['ok']} · alertas: {summary['counts']['warning']} ·
erros: {summary['counts']['error']} ·
só na origem: {summary['only_in_source']} ·
só na referência: {summary['only_in_reference']}</p>
<p>Deslocamento mediano do início: {summary['median_start_offset_ms']:+d} ms ·
p95 do deslocamento absoluto: {summary['p95_abs_start_offset_ms']} ms ·
deriva: {summary['drift_ms_per_minute']:+.1f} ms/min. {shift_note}</p>
<table>
<thead><tr><th>Par</th><th>Início origem</th><th>Início referência</th>
<th>Desloc. início</th><th>Desloc. fim</th><th>Texto parecido</th><th>Status</th>
<th>Texto origem</th><th>Texto referência</th><th>Problemas</th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody>
</table>
{unmatched_html}
<h2>Ritmo da origem</h2>
{_rhythm_html(report['rhythm']['source'])}
<h2>Ritmo da referência</h2>
{_rhythm_html(report['rhythm']['reference'])}
</body>
</html>
"""


def render_html(report: dict) -> str:
    if report.get("mode") == "compare":
        return _render_compare_html(report)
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
        meta = " · ".join(
            part for part in (cue.get("style", ""), cue.get("speaker", "")) if part
        )
        if meta:
            text = f"<small>{html.escape(meta)}</small><br>{text}"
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
.bar {{ background: #2563eb; height: 0.8rem; min-width: 2px; }}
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
{_rhythm_html(summary.get('rhythm', {}))}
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
.bar {{ background: #2563eb; height: 0.8rem; min-width: 2px; }}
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
            cue.identifier, cue.settings, cue.style, cue.speaker,
            cue.ass_format, cue.ass_fields),
        Cue(cue.index, second_start, cue.end_ms, right_lines,
            second_identifier, cue.settings, cue.style, cue.speaker,
            cue.ass_format, cue.ass_fields),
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
    fixed = [
        Cue(c.index, c.start_ms, c.end_ms, normalize_spacing(c.lines),
            c.identifier, c.settings, c.style, c.speaker,
            c.ass_format, c.ass_fields)
        for c in cues
    ]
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


_ASS_DEFAULT_FORMAT = (
    "Layer", "Start", "End", "Style", "Name",
    "MarginL", "MarginR", "MarginV", "Effect", "Text",
)
_SSA_DEFAULT_FORMAT = (
    "Marked", "Start", "End", "Style", "Name",
    "MarginL", "MarginR", "MarginV", "Effect", "Text",
)


def _render_ass(cues: list[Cue], fmt: str) -> str:
    fields = next(
        (cue.ass_format for cue in cues if cue.ass_format),
        _SSA_DEFAULT_FORMAT if fmt == "ssa" else _ASS_DEFAULT_FORMAT,
    )
    styles = sorted({cue.style for cue in cues if cue.style} | {"Default"})
    if fmt == "ssa":
        header = [
            "[Script Info]",
            "Title: CaptionQC",
            "ScriptType: v4.00",
            "",
            "[V4 Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "TertiaryColour, BackColour, Bold, Italic, BorderStyle, Outline, "
            "Shadow, Alignment, MarginL, MarginR, MarginV, AlphaLevel, Encoding",
        ]
        header += [
            f"Style: {name},Arial,20,16777215,65535,16777215,0,0,0,1,2,0,2,10,10,10,0,1"
            for name in styles
        ]
    else:
        header = [
            "[Script Info]",
            "Title: CaptionQC",
            "ScriptType: v4.00+",
            "PlayResX: 640",
            "PlayResY: 360",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding",
        ]
        header += [
            f"Style: {name},Arial,20,&H00FFFFFF,&H0000FFFF,&H00000000,"
            "&H64000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1"
            for name in styles
        ]
    lines = [*header, "", "[Events]", f"Format: {', '.join(fields)}"]
    for cue in cues:
        original = {
            name.casefold(): value
            for name, value in zip(cue.ass_format, cue.ass_fields)
        }
        values = []
        for name in fields:
            key = name.casefold()
            if key == "start":
                values.append(format_timestamp(cue.start_ms, fmt))
            elif key == "end":
                values.append(format_timestamp(cue.end_ms, fmt))
            elif key == "text":
                values.append("\\N".join(cue.lines))
            elif key == "style":
                values.append(cue.style or "Default")
            elif key in ("name", "actor"):
                values.append(cue.speaker)
            elif key in original:
                values.append(original[key].strip())
            elif key in ("layer", "marked", "marginl", "marginr", "marginv"):
                values.append("0")
            else:
                values.append("")
        lines.append("Dialogue: " + ",".join(values))
    return "\n".join(lines) + "\n"


def render_captions(cues: list[Cue], fmt: str) -> str:
    if fmt in ("ass", "ssa"):
        return _render_ass(cues, fmt)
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
