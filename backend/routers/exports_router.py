import io
from datetime import date
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

import deps
from deps import current_station
from helpers import MONTHS_TR, get_active_personnel_list, get_holidays, personnel_card_data
from scheduler import (
    SLOTS_ORDER,
    build_assignments_from_days,
    contrast_text_color,
    normalize_hex_color,
)

router = APIRouter(prefix="/api", tags=["exports"])
ROOT_DIR = Path(__file__).parent.parent

EXPORT_HEADERS = [
    "Tarih",
    "Gün",
    "Paramedik",
    "ATT",
    "Gündüz Sürücü (09:00-21:00)",
    "Gece Sürücü (21:00-09:00)",
    "24 Saat Sürücü (09:00-09:00)",
]


def _register_pdf_font() -> str:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    fonts_dir = ROOT_DIR / "fonts"
    try:
        if "LiberationSans" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("LiberationSans", str(fonts_dir / "LiberationSans-Regular.ttf")))
            pdfmetrics.registerFont(TTFont("LiberationSans-Bold", str(fonts_dir / "LiberationSans-Bold.ttf")))
        return "LiberationSans"
    except Exception:
        return "Helvetica"


def _card_elements(p: dict, yil: int, ay: int, items: list, toplam: int) -> list:
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

    font = _register_pdf_font()
    bold = f"{font}-Bold" if font != "Helvetica" else "Helvetica-Bold"
    styles = getSampleStyleSheet()
    title = ParagraphStyle("t", parent=styles["Title"], fontName=bold)
    body = ParagraphStyle("b", parent=styles["Normal"], fontName=font, fontSize=11)
    elements = [
        Paragraph(f"112 Nöbet Kartı — {MONTHS_TR[ay - 1]} {yil}", title),
        Paragraph(f"<b>{p['ad_soyad']}</b> · {len(items)} nöbet · {toplam} saat", body),
        Spacer(1, 12),
    ]
    data = [["Tarih", "Gün", "Görev", "Saat", "Not"]]
    for i in items:
        data.append([
            i["tarih"],
            i["gun"],
            i["gorev"],
            i["saat_araligi"],
            i["tatil"] or ("Hafta sonu" if i["hafta_sonu"] else ""),
        ])
    t = Table(data, repeatRows=1, colWidths=[75, 40, 155, 75, 160])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0B2A4A")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
        ("FONTNAME", (0, 0), (-1, 0), bold),
        ("FONTNAME", (0, 1), (-1, -1), font),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.whitesmoke, colors.white]),
    ]))
    elements.append(t)
    return elements


def _build_pdf(elements: list) -> io.BytesIO:
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36).build(elements)
    buf.seek(0)
    return buf


@router.get("/schedule/{yil}/{ay}/personnel/{pid}/export/pdf")
async def personnel_card_pdf(yil: int, ay: int, pid: str, istasyon_id: str = Depends(current_station)):
    p, items, toplam = await personnel_card_data(yil, ay, pid, istasyon_id)
    buf = _build_pdf(_card_elements(p, yil, ay, items, toplam))
    fname = quote(f"nobet_karti_{p['ad_soyad'].replace(' ', '_')}_{yil}_{ay:02d}.pdf")
    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
    )


async def _all_cards(yil: int, ay: int, istasyon_id: str):
    """N+1 sorgu yapmadan tüm personellerin kart verisini tek seferde hazırlar."""
    doc = await deps.db.schedules.find_one({"yil": yil, "ay": ay, "istasyon_id": istasyon_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Liste yok")
    all_people = await get_active_personnel_list(istasyon_id)
    pmap = {p["id"]: p for p in all_people}
    holidays_map = {h["tarih"]: h["ad"] for h in await get_holidays(yil, istasyon_id=istasyon_id)}
    assignments = build_assignments_from_days(doc.get("gunler", []))
    assigned = {a.personel_id for a in assignments}
    personnel = sorted([p for p in all_people if p["id"] in assigned], key=lambda p: p["ad_soyad"])
    out = []
    for p in personnel:
        _, items, toplam = await personnel_card_data(
            yil, ay, p["id"], istasyon_id,
            schedule_doc=doc,
            personnel_map=pmap,
            holidays_map=holidays_map,
        )
        out.append((p, items, toplam))
    return out


@router.get("/schedule/{yil}/{ay}/personnel-cards/export/pdf")
async def all_cards_pdf(yil: int, ay: int, istasyon_id: str = Depends(current_station)):
    from reportlab.platypus import PageBreak

    cards = await _all_cards(yil, ay, istasyon_id)
    elements = []
    for idx, (p, items, toplam) in enumerate(cards):
        if idx:
            elements.append(PageBreak())
        elements += _card_elements(p, yil, ay, items, toplam)
    return StreamingResponse(
        _build_pdf(elements),
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=nobet_kartlari_{yil}_{ay:02d}.pdf"},
    )


@router.get("/schedule/{yil}/{ay}/personnel-cards/export/zip")
async def all_cards_zip(yil: int, ay: int, istasyon_id: str = Depends(current_station)):
    import zipfile

    cards = await _all_cards(yil, ay, istasyon_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p, items, toplam in cards:
            pdf = _build_pdf(_card_elements(p, yil, ay, items, toplam))
            zf.writestr(f"nobet_karti_{p['ad_soyad'].replace(' ', '_')}_{yil}_{ay:02d}.pdf", pdf.getvalue())
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename=nobet_kartlari_{yil}_{ay:02d}.zip"},
    )


@router.get("/schedule/{yil}/{ay}/export/excel")
async def export_excel(yil: int, ay: int, istasyon_id: str = Depends(current_station)):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    doc = await deps.db.schedules.find_one({"yil": yil, "ay": ay, "istasyon_id": istasyon_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Liste yok")
    personnel = await get_active_personnel_list(istasyon_id)
    pmap = {p["id"]: p for p in personnel}

    wb = Workbook()
    ws = wb.active
    ws.title = f"{yil}-{ay:02d}"
    ws.append(EXPORT_HEADERS)

    thin = Side(border_style="thin", color="CBD5E1")
    cell_border = Border(left=thin, right=thin, top=thin, bottom=thin)

    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0B2A4A")
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = cell_border

    gunler_tr = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cts", "Paz"]
    for row_idx, day in enumerate(doc.get("gunler", []), start=2):
        d = date.fromisoformat(day["tarih"])
        row_pids = [day.get(sl) for sl in SLOTS_ORDER]
        row_values = [day["tarih"], gunler_tr[d.weekday()]] + [
            (pmap[pid]["ad_soyad"] if pid and pid in pmap else "") for pid in row_pids
        ]
        ws.append(row_values)

        # Tarih ve Gün hücreleri
        for col_i in (1, 2):
            cell = ws.cell(row=row_idx, column=col_i)
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = cell_border
            if d.weekday() >= 5:
                cell.fill = PatternFill("solid", fgColor="F1F5F9")
                cell.font = Font(bold=True, color="1E293B")

        # Personel hücreleri: her personelin kendi kalıcı rengi ve kontrastlı yazı rengi
        for offset, pid in enumerate(row_pids):
            cell = ws.cell(row=row_idx, column=3 + offset)
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = cell_border
            if pid and pid in pmap:
                bg_hex = normalize_hex_color(pmap[pid].get("renk"))
                if bg_hex:
                    txt_hex = contrast_text_color(bg_hex)
                    cell.fill = PatternFill("solid", fgColor=bg_hex[1:])
                    cell.font = Font(bold=True, color=txt_hex[1:])

    for col in ws.columns:
        max_len = max(len(str(c.value or "")) for c in col)
        ws.column_dimensions[col[0].column_letter].width = max(14, max_len + 4)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=nobet_{yil}_{ay:02d}.xlsx"},
    )


@router.get("/schedule/{yil}/{ay}/export/pdf")
async def export_pdf(yil: int, ay: int, istasyon_id: str = Depends(current_station)):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    doc_db = await deps.db.schedules.find_one({"yil": yil, "ay": ay, "istasyon_id": istasyon_id}, {"_id": 0})
    if not doc_db:
        raise HTTPException(404, "Liste yok")
    personnel = await get_active_personnel_list(istasyon_id)
    pmap = {p["id"]: p for p in personnel}

    font = _register_pdf_font()
    bold = f"{font}-Bold" if font != "Helvetica" else "Helvetica-Bold"
    buf = io.BytesIO()
    pdf = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=20, rightMargin=20, topMargin=20, bottomMargin=20)
    styles = getSampleStyleSheet()
    styles["Title"].fontName = bold
    elements = [Paragraph(f"<b>112 Nöbet Listesi — {MONTHS_TR[ay - 1]} {yil}</b>", styles["Title"]), Spacer(1, 10)]

    gunler_tr = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cts", "Paz"]
    data = [EXPORT_HEADERS]
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0B2A4A")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
        ("FONTNAME", (0, 0), (-1, 0), bold),
        ("FONTNAME", (0, 1), (-1, -1), font),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.whitesmoke, colors.white]),
    ]

    for row_idx, day in enumerate(doc_db.get("gunler", []), start=1):
        d = date.fromisoformat(day["tarih"])
        row_pids = [day.get(sl) for sl in SLOTS_ORDER]
        data.append(
            [day["tarih"], gunler_tr[d.weekday()]]
            + [(pmap[pid]["ad_soyad"] if pid and pid in pmap else "") for pid in row_pids]
        )
        if d.weekday() >= 5:
            style_cmds.append(("BACKGROUND", (0, row_idx), (1, row_idx), colors.HexColor("#E2E8F0")))
        for offset, pid in enumerate(row_pids):
            if pid and pid in pmap:
                bg_hex = normalize_hex_color(pmap[pid].get("renk"))
                if bg_hex:
                    txt_hex = contrast_text_color(bg_hex)
                    col_idx = 2 + offset
                    style_cmds.append(("BACKGROUND", (col_idx, row_idx), (col_idx, row_idx), colors.HexColor(bg_hex)))
                    style_cmds.append(("TEXTCOLOR", (col_idx, row_idx), (col_idx, row_idx), colors.HexColor(txt_hex)))
                    style_cmds.append(("FONTNAME", (col_idx, row_idx), (col_idx, row_idx), bold))

    t = Table(data, repeatRows=1, colWidths=[68, 34, 130, 130, 145, 145, 145])
    t.setStyle(TableStyle(style_cmds))
    elements.append(t)
    pdf.build(elements)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=nobet_{yil}_{ay:02d}.pdf"},
    )
