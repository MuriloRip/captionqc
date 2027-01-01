"""Regenerate the README images from the real demo data.

Run from the project root: python3 scripts/generate_readme_assets.py
Requires Pillow (only for the images; the tool itself is stdlib-only).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs" / "assets"
SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
SANS_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"

BG = (244, 247, 250)
INK = (15, 23, 42)
MUTED = (71, 85, 105)
BORDER = (100, 116, 139)
DARK = (15, 23, 42)
GREEN_BG = (236, 253, 245)
GREEN_BORDER = (52, 211, 153)
BLUE = (37, 99, 235)
RED = (185, 28, 28)
AMBER = (180, 83, 9)
GREEN = (21, 128, 61)


def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def box(draw, xy, fill, outline, radius=18, width=2):
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)


def arrow(draw, start, end):
    draw.line([start, end], fill=MUTED, width=4)
    x, y = end
    draw.polygon([(x, y), (x - 16, y - 8), (x - 16, y + 8)], fill=MUTED)


def fluxo() -> None:
    img = Image.new("RGB", (1560, 560), BG)
    d = ImageDraw.Draw(img)
    d.text((60, 48), "Como o CaptionQC trabalha", font=font(SANS_BOLD, 44), fill=INK)
    d.text((60, 112), "Um arquivo ou uma pasta entra. A auditoria aponta o problema e só corrige o que é seguro.",
           font=font(SANS, 26), fill=MUTED)
    box(d, (60, 210, 400, 430), (255, 255, 255), BORDER)
    d.text((92, 242), "Legenda", font=font(SANS_BOLD, 34), fill=INK)
    d.text((92, 308), "SRT · VTT · ASS · SSA", font=font(SANS, 25), fill=MUTED)
    d.text((92, 348), "TTML · DFXP · SBV", font=font(SANS, 25), fill=MUTED)
    d.text((92, 388), "arquivo único ou pasta", font=font(SANS, 25), fill=MUTED)
    box(d, (500, 210, 900, 430), DARK, DARK)
    d.text((536, 242), "CaptionQC", font=font(SANS_BOLD, 34), fill=(255, 255, 255))
    d.text((536, 308), "CPS · duração · linhas", font=font(SANS, 25), fill=(203, 213, 225))
    d.text((536, 348), "sobreposição · intervalo", font=font(SANS, 25), fill=(203, 213, 225))
    d.text((536, 388), "ritmo · sincronia · deriva", font=font(SANS, 25), fill=(203, 213, 225))
    box(d, (1000, 180, 1500, 330), (255, 255, 255), BORDER)
    d.text((1036, 208), "Relatórios", font=font(SANS_BOLD, 32), fill=INK)
    d.text((1036, 262), "terminal · JSON · HTML", font=font(SANS, 25), fill=MUTED)
    d.text((1036, 298), "CSV · SARIF · ritmo/min", font=font(SANS, 25), fill=MUTED)
    box(d, (1000, 360, 1500, 510), GREEN_BG, GREEN_BORDER)
    d.text((1036, 386), "Correção segura (opcional)", font=font(SANS_BOLD, 30), fill=INK)
    d.text((1036, 438), "ordenar · espaçamento · sobreposição", font=font(SANS, 24), fill=MUTED)
    d.text((1036, 472), "dividir longa · escalar deriva", font=font(SANS, 24), fill=MUTED)
    arrow(d, (408, 320), (492, 320))
    arrow(d, (908, 290), (992, 262))
    arrow(d, (908, 360), (992, 428))
    img.save(ASSETS / "fluxo.png")


def terminal() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "captionqc", "examples/demo.srt",
         "--json", "demo/report.json", "--html", "demo/report.html",
         "--csv", "demo/report.csv", "--fix", "demo/demo.fixed.srt"],
        cwd=ROOT, capture_output=True, text=True,
        env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"},
    )
    lines = [
        ("$ captionqc examples/demo.srt --json demo/report.json --html demo/report.html --csv demo/report.csv", (147, 197, 253)),
        ("--fix demo/demo.fixed.srt", (226, 232, 240)),
    ]
    for line in result.stdout.splitlines():
        while len(line) > 108:
            cut = line.rfind(" · ", 0, 108)
            if cut < 40:
                break
            lines.append((line[:cut] + " ·", (226, 232, 240)))
            line = "    " + line[cut + 3:]
        if "[error]" in line:
            color = (252, 165, 165)
        elif "[warning]" in line:
            color = (253, 224, 71)
        elif line.startswith(("relatório", "cópia")):
            color = (110, 231, 183)
        else:
            color = (226, 232, 240)
        lines.append((line, color))
    width, line_h = 1560, 34
    height = 110 + line_h * len(lines) + 30
    img = Image.new("RGB", (width, height), (2, 6, 23))
    d = ImageDraw.Draw(img)
    box(d, (18, 18, width - 18, height - 18), (15, 23, 42), (51, 65, 85), radius=22)
    for i, color in enumerate([(248, 113, 113), (250, 204, 21), (52, 211, 153)]):
        d.ellipse((52 + i * 42, 48, 76 + i * 42, 72), fill=color)
    d.text((196, 46), "terminal — captionqc", font=font(SANS, 25), fill=(203, 213, 225))
    y = 112
    for text, color in lines:
        d.text((52, y), text, font=font(MONO, 23), fill=color)
        y += line_h
    img.save(ASSETS / "terminal.png")


def relatorio() -> None:
    report = json.loads((ROOT / "demo" / "report.json").read_text(encoding="utf-8"))
    summary = report["summary"]
    rhythm = summary["rhythm"]
    img = Image.new("RGB", (1560, 980), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.text((56, 44), "CaptionQC — relatório de qualidade de legendas",
           font=font(SANS_BOLD, 36), fill=INK)
    d.text((56, 102),
           f"Arquivo: demo.srt (srt) · Legendas: {summary['total_cues']} · "
           f"ok: {summary['counts']['ok']} · alertas: {summary['counts']['warning']} · "
           f"erros: {summary['counts']['error']} · Resultado geral: {summary['status']}",
           font=font(SANS, 24), fill=MUTED)
    # Rhythm block
    y = 156
    d.text((56, y), "Ritmo por minuto", font=font(SANS_BOLD, 28), fill=INK)
    silence = rhythm["longest_silence"]
    d.text((56, y + 42),
           f"{rhythm['cues_per_minute']:.1f} legendas/min · "
           f"{rhythm['chars_per_minute']:.0f} caracteres/min · "
           f"fala em {rhythm['coverage_ratio'] * 100:.0f}% do trecho · "
           f"minuto mais cheio: {rhythm['busiest_minute']['minute']} · "
           f"maior silêncio de {silence['gap_ms']} ms",
           font=font(SANS, 23), fill=MUTED)
    minute = rhythm["minutes"][0]
    d.rectangle((56, y + 92, 1456, y + 92 + 54), outline=(203, 213, 225), width=2)
    d.rectangle((58, y + 94, 1454, y + 144), fill=(219, 234, 254))
    d.text((76, y + 104),
           f"minuto 0 · {minute['cue_count']} legendas · {minute['char_count']} caracteres · "
           f"fala {minute['speaking_ms']} ms · silêncio {minute['silence_ms']} ms · "
           f"CPS médio {minute['avg_cps']:.1f}",
           font=font(SANS, 23), fill=INK)
    # Cue table
    cols = [56, 110, 440, 580, 700, 820, 900, 1010, 1240, 1456]
    headers = ["#", "Tempo", "Duração", "Intervalo", "Caract./s", "Linhas", "Status", "Texto", "Problemas"]
    y = 360
    d.rectangle((56, y, 1456, y + 52), fill=(241, 245, 249), outline=(203, 213, 225), width=2)
    for x, header in zip(cols, headers):
        d.text((x + 12, y + 12), header, font=font(SANS_BOLD, 21), fill=INK)
    y += 52
    status_color = {"ok": GREEN, "warning": AMBER, "error": RED}
    for cue in report["cues"]:
        row_h = 78
        d.rectangle((56, y, 1456, y + row_h), outline=(226, 232, 240), width=2)
        start = cue["start_ms"] / 1000
        end = cue["end_ms"] / 1000
        values = [
            str(cue["index"]),
            f"00:{int(start // 60):02d}:{start % 60:05.2f} → 00:{int(end // 60):02d}:{end % 60:05.2f}",
            f"{cue['duration_ms']} ms",
            "—" if cue["gap_to_next_ms"] is None else str(cue["gap_to_next_ms"]),
            f"{cue['cps']:.1f}",
            str(cue["line_count"]),
            cue["status"],
            cue["lines"][0][:17] + ("…" if len(cue["lines"][0]) > 17 else ""),
            cue["issues"][0]["code"] if cue["issues"] else "—",
        ]
        for x, value in zip(cols, values):
            color = status_color[cue["status"]] if value == cue["status"] else INK
            d.text((x + 12, y + 24), value, font=font(SANS, 21), fill=color)
        y += row_h
    img.save(ASSETS / "relatorio-html.png")


def comparacao() -> None:
    report = json.loads((ROOT / "demo" / "v4-compare.json").read_text(encoding="utf-8"))
    summary = report["summary"]
    img = Image.new("RGB", (1560, 860), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.text((56, 44), "CaptionQC — comparação de sincronia",
           font=font(SANS_BOLD, 36), fill=INK)
    d.text((56, 102),
           "Origem: dessincronizada.srt · Referência: referencia.srt · "
           f"Pares: {summary['matched_pairs']} · alertas: {summary['counts']['warning']} · "
           f"erros: {summary['counts']['error']} · só na origem: {summary['only_in_source']}",
           font=font(SANS, 24), fill=MUTED)
    d.text((56, 142),
           f"Deslocamento mediano: {summary['median_start_offset_ms']:+d} ms · "
           f"deriva: {summary['drift_ms_per_minute']:+.1f} ms/min · "
           f"mover a origem em {summary['suggested_shift_ms']:+d} ms alinha com a referência",
           font=font(SANS, 24), fill=MUTED)
    # Offset chart: one bar per pair, tolerance/error lines.
    chart = (120, 230, 1456, 620)
    max_offset = 1800
    def y_for(offset: int) -> float:
        return chart[3] - (offset / max_offset) * (chart[3] - chart[1])
    for offset, label, color in [(250, "ok ≤ 250 ms", GREEN), (1000, "erro > 1000 ms", RED)]:
        y = y_for(offset)
        d.line([(chart[0], y), (chart[2], y)], fill=color, width=2)
        label_x = chart[2] - 190 if offset == 250 else chart[0] + 8
        d.text((label_x, y - 30), label, font=font(SANS, 20), fill=color)
    d.line([(chart[0], chart[3]), (chart[2], chart[3])], fill=BORDER, width=3)
    pairs = report["pairs"]
    slot = (chart[2] - chart[0]) / len(pairs)
    colors = {"ok": GREEN, "warning": (217, 119, 6), "error": RED}
    for i, pair in enumerate(pairs):
        x = chart[0] + i * slot + slot * 0.22
        w = slot * 0.56
        y = y_for(pair["start_offset_ms"])
        d.rectangle((x, y, x + w, chart[3]), fill=colors[pair["status"]])
        d.text((x, y - 34), f"+{pair['start_offset_ms']}", font=font(SANS_BOLD, 20), fill=INK)
        d.text((x + w / 2 - 12, chart[3] + 14), f"#{pair['source_index']}",
               font=font(SANS, 20), fill=MUTED)
    d.text((56, 700),
           "O atraso cresce de 400 ms para 1600 ms: é deriva, não só deslocamento. "
           "A fala #9 só existe na origem.",
           font=font(SANS, 24), fill=INK)
    d.text((56, 744),
           "captionqc dessincronizada.srt --compare referencia.srt --fix alinhada.srt --fix-drift",
           font=font(MONO, 23), fill=MUTED)
    img.save(ASSETS / "comparacao.png")


def comparacao_lote() -> None:
    report = json.loads(
        (ROOT / "demo" / "v5-compare-batch.json").read_text(encoding="utf-8")
    )
    summary = report["summary"]
    img = Image.new("RGB", (1560, 760), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.text((56, 44), "CaptionQC — comparação em lote (pasta contra pasta)",
           font=font(SANS_BOLD, 36), fill=INK)
    d.text((56, 102),
           f"Arquivos: {summary['files']} · pares: {summary['matched_pairs']} · "
           f"alertas: {summary['counts']['warning']} · erros: {summary['counts']['error']} · "
           f"sem correspondente: {summary['file_counts']['missing']}",
           font=font(SANS, 24), fill=MUTED)
    colors = {"ok": GREEN, "warning": AMBER, "error": RED,
              "missing": RED, "unreadable": RED}
    y = 180
    for entry in report["entries"]:
        compare = entry.get("compare")
        if compare:
            item = compare["summary"]
            detail = (
                f"{item['matched_pairs']} pares · mediana "
                f"{item['median_start_offset_ms']:+d} ms · deriva "
                f"{item['drift_ms_per_minute']:+.1f} ms/min"
            )
        else:
            detail = f"sem correspondente na {entry.get('missing', '')}"
        box(d, (56, y, 1504, y + 92), (255, 255, 255), BORDER, radius=14)
        d.ellipse((84, y + 30, 116, y + 62), fill=colors[entry["status"]])
        d.text((140, y + 16), entry["relative_path"],
               font=font(SANS_BOLD, 27), fill=INK)
        d.text((140, y + 52),
               f"{entry['status']} · {detail}",
               font=font(SANS, 23), fill=MUTED)
        y += 112
    d.text((56, y + 18),
           "captionqc origem/ --compare-dir referencia/ --fix-dir alinhadas/ --fix-drift",
           font=font(MONO, 23), fill=MUTED)
    img.save(ASSETS / "comparacao-lote.png")


def deriva_segmentada() -> None:
    report = json.loads(
        (ROOT / "demo" / "v6-segmented-compare.json").read_text(encoding="utf-8")
    )
    model = report["summary"]["segmented_drift_model"]
    img = Image.new("RGB", (1560, 820), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.text((56, 44), "CaptionQC — corte removido no meio do vídeo",
           font=font(SANS_BOLD, 36), fill=INK)
    d.text((56, 102),
           "Origem: corte-removido.srt · Referência: referencia-corte.srt · "
           f"{len(model['segments'])} trechos · salto de {model['jumps_ms'][0]:+d} ms",
           font=font(SANS, 24), fill=MUTED)
    d.text((56, 142),
           "Antes do corte a origem atrasa 400 ms; depois, adianta 4600 ms. "
           "Um modelo só não explica os dois lados.",
           font=font(SANS, 24), fill=MUTED)
    chart = (120, 250, 1456, 620)
    zero_y = 360
    def y_for(offset: int) -> float:
        return zero_y - offset / 18.0
    d.line([(chart[0], zero_y), (chart[2], zero_y)], fill=BORDER, width=3)
    d.text((chart[0] - 58, zero_y - 12), "0 ms", font=font(SANS, 20), fill=MUTED)
    pairs = report["pairs"]
    slot = (chart[2] - chart[0]) / len(pairs)
    colors = {"ok": GREEN, "warning": (217, 119, 6), "error": RED}
    for i, pair in enumerate(pairs):
        x = chart[0] + i * slot + slot * 0.22
        w = slot * 0.56
        y = y_for(pair["start_offset_ms"])
        top, bottom = min(y, zero_y), max(y, zero_y)
        d.rectangle((x, top, x + w, bottom), fill=colors[pair["status"]])
        label = f"{pair['start_offset_ms']:+d}"
        if pair["start_offset_ms"] > 0:
            d.text((x - 8, top - 34), label,
                   font=font(SANS_BOLD, 19), fill=INK)
        else:
            d.text((x - 2, bottom - 32), label,
                   font=font(SANS_BOLD, 19), fill=(255, 255, 255))
        d.text((x + w / 2 - 14, chart[3] + 16), f"#{pair['source_index']}",
               font=font(SANS, 20), fill=MUTED)
    cut_x = chart[0] + 6 * slot
    d.line([(cut_x, 230), (cut_x, chart[3])], fill=BLUE, width=4)
    d.text((cut_x - 70, 196), "corte", font=font(SANS_BOLD, 24), fill=BLUE)
    d.text((56, 700),
           "captionqc corte-removido.srt --compare referencia-corte.srt "
           "--fix alinhada.srt --fix-segmented-drift",
           font=font(MONO, 23), fill=MUTED)
    d.text((56, 744),
           f"resíduo p95 do modelo segmentado: {model['residual_p95_ms']} ms · "
           f"modelo global: {model['global_residual_p95_ms']} ms",
           font=font(SANS, 23), fill=INK)
    img.save(ASSETS / "deriva-segmentada.png")


if __name__ == "__main__":
    ASSETS.mkdir(parents=True, exist_ok=True)
    fluxo()
    terminal()
    relatorio()
    comparacao()
    comparacao_lote()
    deriva_segmentada()
    print("imagens geradas em", ASSETS)
