"""Office documents: Excel spreadsheets, PDFs, and Word docs.

Six tools, all scoped to the sandbox workspace like the sandbox file tools:
- excel_read / excel_write  (.xlsx, .xlsm, .xls)
- pdf_read / pdf_write      (.pdf)
- word_read / word_write    (.docx)

pdf_write and word_write share one block schema so the same document can be
emitted as either format. Optional deps (openpyxl, xlrd, pypdf, reportlab,
python-docx) are imported lazily inside the tools, so a missing package only
disables its own tool instead of the whole server.
"""

import datetime as _dt
import pathlib

from skills.sandbox import _safe_path, _truncate

_BLOCK_TYPES = ("heading", "paragraph", "bullet", "table", "pagebreak")


# ---------------------------------------------------------------- excel ----

def _fmt_cell(v) -> str:
    """Render one cell value for display."""
    if v is None:
        return ""
    if isinstance(v, _dt.datetime):
        if v.hour == v.minute == v.second == 0 and v.microsecond == 0:
            return v.date().isoformat()
        return v.isoformat(sep=" ")
    if isinstance(v, _dt.date):
        return v.isoformat()
    if isinstance(v, _dt.time):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _xlsx_sheets(p: pathlib.Path):
    """Return ([(name, dims)], get_rows) for an xlsx/xlsm workbook."""
    from openpyxl import load_workbook

    wb = load_workbook(p, read_only=True, data_only=False)
    wbv = load_workbook(p, read_only=True, data_only=True)

    def dims(ws) -> str:
        r, c = ws.max_row, ws.max_column
        if r and c:
            return f"{r} rows x {c} cols"
        return "unknown size"

    names = [(ws.title, dims(ws)) for ws in wb.worksheets]

    def get_rows(idx: int) -> list:
        rows = []
        # data_only=False gives formulas; data_only=True gives Excel's cached
        # computed values. Prefer the cached value, fall back to the formula.
        for row, rowv in zip(wb.worksheets[idx].iter_rows(values_only=True),
                             wbv.worksheets[idx].iter_rows(values_only=True)):
            out = []
            for j, v in enumerate(row):
                if isinstance(v, str) and v.startswith("="):
                    cv = rowv[j] if j < len(rowv) else None
                    out.append(v if cv is None else cv)
                else:
                    out.append(v)
            rows.append(out)
        return rows

    return names, get_rows


def _xls_sheets(p: pathlib.Path):
    """Return ([(name, dims)], get_rows) for a legacy .xls workbook."""
    import xlrd

    book = xlrd.open_workbook(str(p))
    names = []
    for i in range(book.nsheets):
        sh = book.sheet_by_index(i)
        names.append((sh.name, f"{sh.nrows} rows x {sh.ncols} cols"))

    def get_rows(idx: int) -> list:
        sh = book.sheet_by_index(idx)
        rows = []
        for r in range(sh.nrows):
            row = []
            for c in range(sh.ncols):
                cell = sh.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    row.append(xlrd.xldate_as_datetime(cell.value, book.datemode))
                elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                    row.append(bool(cell.value))
                elif cell.ctype == xlrd.XL_CELL_ERROR:
                    row.append(f"#ERR:{cell.value}")
                else:
                    row.append(cell.value)
            rows.append(row)
        return rows

    return names, get_rows


def excel_read(path: str, sheet: str | None = None, max_rows: int = 500) -> str:
    """Read/parse an Excel spreadsheet (.xlsx, .xlsm, .xls) from the sandbox workspace.

    With no `sheet`, lists the workbook's sheets and their dimensions. With a
    sheet name (or 1-based index as a string, e.g. "2"), returns that sheet's
    rows as a pipe-separated table. Formula cells show Excel's cached computed
    value when one exists, otherwise the formula text itself.
    """
    try:
        p = _safe_path(path)
    except ValueError as e:
        return f"error: {e}"
    if not p.is_file():
        return f"error: no such file: {path}"

    suffix = p.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        names, get_rows = _xlsx_sheets(p)
    elif suffix == ".xls":
        names, get_rows = _xls_sheets(p)
    else:
        return f"error: unsupported format '{suffix or p.name}' -- expected .xlsx, .xlsm, or .xls"

    if sheet is None:
        lines = [f"{p.name}: {len(names)} sheet(s)"]
        lines += [f"  {i + 1}. {n} ({d})" for i, (n, d) in enumerate(names)]
        lines.append("call again with sheet=<name or number> to read one")
        return "\n".join(lines)

    idx = None
    if sheet.isdigit():
        idx = int(sheet) - 1
    else:
        for i, (n, _) in enumerate(names):
            if n == sheet:
                idx = i
                break
    if idx is None or idx < 0 or idx >= len(names):
        avail = ", ".join(n for n, _ in names)
        return f"error: sheet not found: {sheet!r} -- available: {avail}"

    rows = get_rows(idx)
    total = len(rows)
    width = max((len(r) for r in rows), default=0)
    shown = rows[:max_rows] if max_rows > 0 else rows
    header = f"Sheet '{names[idx][0]}' -- {total} rows x {width} cols"
    body = "\n".join(" | ".join(_fmt_cell(v) for v in r) for r in shown)
    note = f"\n(truncated at {max_rows} rows)" if total > len(shown) else ""
    return _truncate(f"{header}\n{body}{note}")


def excel_write(path: str, rows: list[list], sheet: str = "Sheet1",
                start_cell: str = "A1") -> str:
    """Write a 2-D block of values into an Excel file in the sandbox workspace.

    `rows` is a list of rows, each a list of cell values (string, number,
    boolean, date, None=empty; strings starting with "=" become formulas).
    If the file exists, the target sheet is replaced in place and any other
    sheets are kept; otherwise a new workbook is created. `start_cell`
    positions the block (default "A1"). Only .xlsx/.xlsm can be written.
    """
    from openpyxl import Workbook, load_workbook
    from openpyxl.utils import get_column_letter
    from openpyxl.utils.cell import coordinate_from_string, column_index_from_string

    try:
        p = _safe_path(path)
    except ValueError as e:
        return f"error: {e}"

    suffix = p.suffix.lower()
    if suffix not in (".xlsx", ".xlsm"):
        return f"error: excel_write supports .xlsx/.xlsm, got '{suffix or p.name}'"

    try:
        col_letter, row_num = coordinate_from_string(start_cell.upper())
        start = (row_num, column_index_from_string(col_letter))
    except Exception as e:
        return f"error: bad start_cell {start_cell!r}: {e}"

    # Normalize: accept a flat list of scalars as a single row, tuples as rows.
    if not rows or not isinstance(rows, list):
        return "error: rows must be a non-empty list of rows"
    if not isinstance(rows[0], (list, tuple)):
        rows = [rows]
    n_rows = len(rows)
    n_cols = max((len(r) for r in rows), default=0)
    if n_cols == 0:
        return "error: rows contain no cells"

    if p.is_file():
        wb = load_workbook(p, keep_vba=(suffix == ".xlsm"))
        if sheet in wb.sheetnames:
            ws = wb[sheet]
            ws.delete_rows(1, ws.max_row)  # replace the target sheet in place
        else:
            ws = wb.create_sheet(sheet)
    else:
        wb = Workbook()
        ws = wb.active
        try:
            ws.title = sheet
        except Exception:
            pass  # invalid title -- keep the default sheet name

    r0, c0 = start
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            if v is not None:
                ws.cell(row=r0 + i, column=c0 + j, value=v)

    wb.save(p)
    end = f"{get_column_letter(c0 + n_cols - 1)}{r0 + n_rows - 1}"
    return _truncate(f"wrote {n_rows} rows x {n_cols} cols at {start_cell.upper()}:{end} "
                     f"of sheet '{ws.title}' in {p.name} ({p.stat().st_size} bytes)")


# ------------------------------------------------------------------ pdf ----

async def pdf_read(path: str, max_pages: int | None = None) -> str:
    """Extract text from a PDF, page by page. `path` is a workspace path or an http(s) URL.

    Output is prefixed with [page N] markers. `max_pages` (default: all)
    limits how many pages are read from the start. Scanned/image-only PDFs
    have no text layer and will come back empty.
    """
    import io

    from pypdf import PdfReader

    if path.startswith(("http://", "https://")):
        import httpx

        from skills.config import HTTP_TIMEOUT, random_headers
        try:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT * 2, follow_redirects=True) as client:
                resp = await client.get(path, headers=random_headers())
                resp.raise_for_status()
        except Exception as e:
            return f"error: could not fetch {path}: {e}"
        data = resp.content
    else:
        try:
            p = _safe_path(path)
        except ValueError as e:
            return f"error: {e}"
        if not p.is_file():
            return f"error: no such file: {path}"
        data = p.read_bytes()

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                return f"error: {path} is encrypted (empty password failed)"
    except Exception as e:
        return f"error: cannot open pdf: {e}"

    total = len(reader.pages)
    limit = total if max_pages is None else min(max(0, max_pages), total)
    parts = []
    for i in range(limit):
        try:
            text = (reader.pages[i].extract_text() or "").strip()
        except Exception as e:
            text = f"(extraction failed: {e})"
        parts.append(f"[page {i + 1}]\n{text}")
    if not parts:
        return "(empty pdf)"
    note = f"\n\n({limit} of {total} pages)" if limit < total else ""
    return _truncate("\n\n".join(parts) + note)


def _check_blocks(blocks) -> tuple[list | None, str | None]:
    """Validate a block list; returns (blocks, None) or (None, error)."""
    if not isinstance(blocks, list) or not blocks:
        return None, "error: blocks must be a non-empty list of block objects"
    for i, b in enumerate(blocks):
        if not isinstance(b, dict):
            return None, f"error: block {i} is not an object"
        if b.get("type") not in _BLOCK_TYPES:
            return None, (f"error: block {i} has unknown type {b.get('type')!r} -- "
                          f"expected one of: {', '.join(_BLOCK_TYPES)}")
    return blocks, None


def _block_text(b) -> str:
    return str(b.get("text", ""))


def pdf_write(path: str, blocks: list[dict]) -> str:
    """Create a PDF in the sandbox workspace from an ordered list of blocks.

    Block types:
      {"type": "heading", "text": "...", "level": 1}   (level 1-3, default 1)
      {"type": "paragraph", "text": "..."}
      {"type": "bullet", "text": "..."}
      {"type": "table", "rows": [["h1", "h2"], ["a", "b"]]}  (first row = bold header)
      {"type": "pagebreak"}
    Text is plain (HTML-escaped). word_write accepts the same schema.
    """
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import (PageBreak, Paragraph, SimpleDocTemplate,
                                    Spacer, Table, TableStyle)

    blocks, err = _check_blocks(blocks)
    if err:
        return err
    try:
        p = _safe_path(path)
    except ValueError as e:
        return f"error: {e}"

    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    bullet_style = ParagraphStyle("bullet", parent=body, leftIndent=18, spaceAfter=4)

    story = []
    for b in blocks:
        t = b["type"]
        if t == "heading":
            level = max(1, min(3, int(b.get("level", 1))))
            story.append(Paragraph(escape(_block_text(b)), styles[f"Heading{level}"]))
        elif t == "paragraph":
            story.append(Paragraph(escape(_block_text(b)), body))
            story.append(Spacer(1, 6))
        elif t == "bullet":
            story.append(Paragraph("\u2022  " + escape(_block_text(b)), bullet_style))
        elif t == "table":
            rows = b.get("rows") or []
            if not rows:
                continue
            width = max(len(r) for r in rows)
            data = [[str(c) for c in r] + [""] * (width - len(r)) for r in rows]
            tbl = Table(data, hAlign="LEFT", repeatRows=1)
            tbl.setStyle(TableStyle([
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]))
            story.append(tbl)
            story.append(Spacer(1, 8))
        elif t == "pagebreak":
            story.append(PageBreak())

    try:
        doc = SimpleDocTemplate(str(p), pagesize=letter, title=p.stem,
                                leftMargin=inch, rightMargin=inch,
                                topMargin=inch, bottomMargin=inch)
        doc.build(story)
    except Exception as e:
        return f"error: pdf build failed: {e}"
    return _truncate(f"wrote {len(blocks)} blocks to {p.name} ({p.stat().st_size} bytes)")


# ----------------------------------------------------------------- word ----

def word_read(path: str) -> str:
    """Read a Word document (.docx) from the sandbox workspace.

    Returns the document's text in order: paragraphs (headings prefixed with
    #, list items with -) and tables as pipe-separated rows. Formatting
    details beyond structure are not preserved.
    """
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table as DocxTable
    from docx.text.paragraph import Paragraph as DocxParagraph

    try:
        p = _safe_path(path)
    except ValueError as e:
        return f"error: {e}"
    if not p.is_file():
        return f"error: no such file: {path}"

    try:
        doc = Document(str(p))
    except Exception as e:
        return f"error: cannot open docx: {e}"

    lines = []
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            para = DocxParagraph(child, doc)
            text = para.text.strip()
            if not text:
                continue
            style = para.style.name if para.style is not None else ""
            if style.startswith("Heading"):
                digits = "".join(ch for ch in style if ch.isdigit())
                level = int(digits) if digits else 1
                lines.append("#" * min(level, 6) + " " + text)
            elif style.startswith("List Bullet"):
                lines.append("- " + text)
            elif style.startswith("List Number"):
                lines.append("1. " + text)
            else:
                lines.append(text)
        elif child.tag == qn("w:tbl"):
            tbl = DocxTable(child, doc)
            for row in tbl.rows:
                lines.append(" | ".join(cell.text.strip() for cell in row.cells))

    if not lines:
        return "(empty document)"
    return _truncate("\n".join(lines))


def word_write(path: str, blocks: list[dict]) -> str:
    """Create a Word document (.docx) in the sandbox workspace from blocks.

    Same block schema as pdf_write:
      {"type": "heading", "text": "...", "level": 1}   (level 1-9, default 1)
      {"type": "paragraph", "text": "..."}
      {"type": "bullet", "text": "..."}
      {"type": "table", "rows": [["h1", "h2"], ["a", "b"]]}  (first row = bold header)
      {"type": "pagebreak"}
    """
    from docx import Document
    from docx.shared import Pt

    blocks, err = _check_blocks(blocks)
    if err:
        return err
    try:
        p = _safe_path(path)
    except ValueError as e:
        return f"error: {e}"

    doc = Document()
    for b in blocks:
        t = b["type"]
        if t == "heading":
            level = max(1, min(9, int(b.get("level", 1))))
            doc.add_heading(_block_text(b), level=level)
        elif t == "paragraph":
            doc.add_paragraph(_block_text(b))
        elif t == "bullet":
            try:
                doc.add_paragraph(_block_text(b), style="List Bullet")
            except KeyError:
                doc.add_paragraph("\u2022 " + _block_text(b))
        elif t == "table":
            rows = b.get("rows") or []
            if not rows:
                continue
            width = max(len(r) for r in rows)
            tbl = doc.add_table(rows=len(rows), cols=width)
            tbl.style = "Table Grid"
            for i, row in enumerate(rows):
                for j, val in enumerate(row):
                    cell = tbl.cell(i, j)
                    cell.text = str(val)
                    if i == 0:
                        for run in cell.paragraphs[0].runs:
                            run.bold = True
            doc.add_paragraph()
        elif t == "pagebreak":
            doc.add_page_break()

    try:
        doc.save(str(p))
    except Exception as e:
        return f"error: docx save failed: {e}"
    return _truncate(f"wrote {len(blocks)} blocks to {p.name} ({p.stat().st_size} bytes)")


def register(mcp):
    mcp.tool()(excel_read)
    mcp.tool()(excel_write)
    mcp.tool()(pdf_read)
    mcp.tool()(pdf_write)
    mcp.tool()(word_read)
    mcp.tool()(word_write)
