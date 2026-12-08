"""v6 N3 (desk #259): reads a client's BOQ (Excel or CSV) into Requirement List lines. Rules only, no AI.

- The header row is the first row (of the first 40) that has a description column and a quantity column. Serial, unit,
  size, area and picture columns are used when present.
- A row with text but no quantity and no serial is a section heading: it becomes the area of the rows under it, unless
  it reads like a condition (warranty, fabric, glass, freight...), when it is a term line.
- Sizes are read from the text when there is no size column: 1500x650, 1500 X 650 X 750, Ø900 / dia 900, L1200 D600 H750.
- Pictures embedded in a sheet are kept per row.
- Checks, in plain words on the line: a serial used twice, the same description on two different rows, no picture where
  the sheet has pictures, a missing or unreadable quantity.
Old .xls files are not read: they must be saved as .xlsx first."""
import csv, io, os, re
import openpyxl

HEAD_DESC = re.compile(r"\b(description|item|particular|specification|details?|product)s?\b", re.I)
HEAD_QTY = re.compile(r"\b(qty|quantity|quantities|nos?\.?|no\.? of|numbers?)\b", re.I)
HEAD_SERIAL = re.compile(r"^\s*(s\.?\s*no\.?|sr\.?\s*no\.?|sl\.?\s*no\.?|serial|item\s*no\.?|#|no\.?)\s*$", re.I)
HEAD_UNIT = re.compile(r"^\s*(unit|uom|units)\s*$", re.I)
HEAD_SIZE = re.compile(r"\b(size|dimension|dimensions|dims?)\b", re.I)
HEAD_AREA = re.compile(r"\b(area|location|room|floor|zone|space)\b", re.I)
HEAD_PIC = re.compile(r"\b(image|picture|photo|reference|ref\.?\s*image|visual)\b", re.I)
TERM = re.compile(r"\b(warrant\w*|guarantee|fabric|fire\s*retard\w*|toughened|tempered|glass\s+(shall|should|must)|freight|transport\w*|"
                  r"loading|unloading|scrap|debris|payment|advance|delivery\s+(period|time|schedule)|test\w*\s+cert\w*|certif\w*|"
                  r"inclusive\s+of|rates?\s+(shall|should|are|to\s+be)|taxes|gst\s+extra|penalt\w*|liquidated|approved\s+make|"
                  r"shall\s+be|should\s+be\s+provided|contractor|vendor\s+shall)\b", re.I)
SIZE_PATTERNS = (re.compile(r"\bL\s*(\d{2,5})\s*[xX*,]?\s*D\s*(\d{2,5})(?:\s*[xX*,]?\s*H\s*(\d{2,5}))?", re.I),
                 re.compile(r"(?<![\d.])(\d{2,5})\s*(?:mm)?\s*[xX×*]\s*(\d{2,5})(?:\s*(?:mm)?\s*[xX×*]\s*(\d{2,5}))?\s*(?:mm)?", re.I),
                 re.compile(r"(?:Ø|ø|dia\.?|diameter)\s*(\d{2,5})", re.I))


class NotReadable(Exception):
    """A file this reader cannot read, with the reason in plain words."""


def size_from(text):
    t = text or ""
    m = SIZE_PATTERNS[0].search(t)
    if m:
        return " x ".join(x for x in m.groups() if x)
    m = SIZE_PATTERNS[1].search(t)
    if m:
        return " x ".join(x for x in m.groups() if x)
    m = SIZE_PATTERNS[2].search(t)
    if m:
        return "Ø" + m.group(1)
    return ""


def _txt(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return " ".join(str(v).split())


def _qty(v):
    """-> (number or None, problem or '')."""
    if v is None or _txt(v) == "":
        return None, "No quantity"
    if isinstance(v, (int, float)):
        return float(v), ""
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*[a-zA-Z. ]*$", str(v).replace(",", ""))
    if m:
        return float(m.group(1)), ""
    return None, "Quantity “%s” is not a number" % _txt(v)


def _header(rows):
    """-> (row index, {field: column}) or (None, {})."""
    for i, row in enumerate(rows[:40]):
        cols = {}
        for j, v in enumerate(row):
            t = _txt(v)
            if not t or len(t) > 40:
                continue
            if "serial" not in cols and HEAD_SERIAL.match(t):
                cols["serial"] = j
            elif "qty" not in cols and HEAD_QTY.search(t) and not HEAD_DESC.search(t):
                cols["qty"] = j
            elif "unit" not in cols and HEAD_UNIT.match(t):
                cols["unit"] = j
            elif "pic" not in cols and HEAD_PIC.search(t):
                cols["pic"] = j
            elif "size" not in cols and HEAD_SIZE.search(t):
                cols["size"] = j
            elif "area" not in cols and HEAD_AREA.search(t) and not HEAD_DESC.search(t):
                cols["area"] = j
            elif "desc" not in cols and HEAD_DESC.search(t):
                cols["desc"] = j
        if "desc" in cols and "qty" in cols:
            return i, cols
    return None, {}


def _lines(name, rows, pictures=None):
    """rows: lists of cell values (1st list = sheet row 1). pictures: {row number: (bytes, ext)}.
    -> list of dicts (kind, area, serial, text, size, unit, qty, where, picture_data, flags)."""
    h, cols = _header(rows)
    if h is None:
        return []
    pictures = pictures or {}
    has_pics = bool(pictures) or "pic" in cols
    out, area = [], ""
    for i in range(h + 1, len(rows)):
        row = list(rows[i]) + [None] * 30
        g = lambda k: row[cols[k]] if k in cols else None
        text = _txt(g("desc"))
        serial = _txt(g("serial"))
        raw_qty = g("qty")
        rowno = i + 1
        if not text and not serial:
            continue
        if not text:
            text = serial
        if _txt(raw_qty) == "" and not serial:
            if TERM.search(text) or len(text) > 90:
                out.append(dict(kind="term", area=area, serial="", text=text, size="", unit="", qty=None,
                                where="%s, row %d" % (name, rowno), picture_data=None, flags=[]))
            else:
                area = text                                                    # a section heading
            continue
        qty, problem = _qty(raw_qty)
        size = _txt(g("size")) or size_from(text)
        line_area = _txt(g("area")) or area
        flags = [problem] if problem else []
        pic = pictures.get(rowno)
        if has_pics and pic is None:
            flags.append("No picture")
        out.append(dict(kind="item", area=line_area, serial=serial, text=text, size=size, unit=_txt(g("unit")), qty=qty,
                        where="%s, row %d" % (name, rowno), picture_data=pic, flags=flags))
    _cross_checks(out)
    return out


def _cross_checks(lines):
    items = [l for l in lines if l["kind"] == "item"]
    seen = {}
    for l in items:
        if l["serial"]:
            seen.setdefault(l["serial"], []).append(l)
    for serial, ls in seen.items():
        if len(ls) > 1:
            for l in ls:
                l["flags"].append("Serial %s is used %d times" % (serial, len(ls)))
    by_text = {}
    for l in items:
        if len(l["text"]) >= 25:
            by_text.setdefault(l["text"].lower(), []).append(l)
    for ls in by_text.values():
        if len(ls) > 1 and len({(x["serial"], x["size"]) for x in ls}) > 1:
            for l in ls:
                others = ", ".join(x["serial"] or x["where"] for x in ls if x is not l)
                l["flags"].append("Same description as %s: check it was not pasted by mistake" % others)


def _sheet_pictures(ws):
    pics = {}
    for im in getattr(ws, "_images", []):
        try:
            row = im.anchor._from.row + 1
            data = im._data()
            ext = (getattr(im, "format", "") or "png").lower()
            pics.setdefault(row, (data, ext))
        except Exception:                                                     # noqa: BLE001 -- a picture never stops the read
            continue
    return pics


def read(path, name=None):
    """-> list of line dicts for every sheet of the file. Raises NotReadable with the reason in plain words."""
    name = name or os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()
    if ext == ".xls":
        raise NotReadable("“%s” is an old Excel file (.xls). Open it in Excel, save it as .xlsx and add it again." % name)
    if ext == ".csv":
        with open(path, "rb") as f:
            raw = f.read()
        text = raw.decode("utf-8-sig", errors="replace")
        rows = list(csv.reader(io.StringIO(text)))
        return _lines("Sheet 1", rows)
    if ext != ".xlsx":
        raise NotReadable("“%s” is not an Excel sheet" % name)
    try:
        wb = openpyxl.load_workbook(path, data_only=True)
    except Exception:                                                         # noqa: BLE001
        raise NotReadable("“%s” could not be opened as an Excel file" % name)
    out = []
    for ws in wb.worksheets:
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        out += _lines("Sheet %s" % ws.title, rows, _sheet_pictures(ws))
    return out
