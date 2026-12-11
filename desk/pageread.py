"""v6 N4 (desk #260): an enquiry's PDF pages, photos, sketches and marked sheets read into Requirement List lines.

Rules first, AI only where the rules cannot read:
- A PDF page with a text layer is read for tables (PyMuPDF find_tables) and each table goes through the BOQ reader's rules,
  exactly like an Excel sheet (header row, sections, terms, sizes, checks).
- A page with no table read by the rules, a scanned page, and a photo or sketch is read by the AI, one call per page, only
  when ANTHROPIC_API_KEY is set. Every line keeps its picture: the part of the page it came from (or the whole page).
- Nothing is guessed: what the AI could not read stays empty and becomes a question on the line (a check the salesperson
  answers on the Requirement List, N5).
- Without the AI key a page the rules cannot read becomes one line with the page picture and the check
  "Type the items on this page by hand", so no page is ever lost.

read(path, name, kind) -> [dict(kind, area, serial, text, size, unit, qty, where, picture_data, flags)] like boqread."""
import base64, io, os
from . import assistant, boqread
from .boqread import NotReadable

MAX_PAGES = 40                       # one enquiry file; more pages are listed as not read, never dropped silently
AI_PX = 1568                         # longest side sent to the AI
PIC_PX = 900                         # longest side kept for a line's picture


def _png(im, px=PIC_PX):
    im = im.copy(); im.thumbnail((px, px))
    buf = io.BytesIO(); im.convert("RGB").save(buf, "PNG", optimize=True)
    return buf.getvalue()


def _for_ai(im):
    im = im.convert("RGB"); im.thumbnail((AI_PX, AI_PX))
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=85)
    return "image/jpeg", base64.b64encode(buf.getvalue()).decode()


def _crop(im, box):
    """The part of the page a line came from, with a margin; the whole page when the box is missing or tiny."""
    if not box:
        return im
    w, h = im.size
    x0, y0, x1, y1 = box
    m = 0.02
    l, t, r, b = max(0, x0 - m) * w, max(0, y0 - m) * h, min(1, x1 + m) * w, min(1, y1 + m) * h
    if r - l < 40 or b - t < 20:
        return im
    return im.crop((int(l), int(t), int(r), int(b)))


def _by_ai(im, where, flags_extra=()):
    """One page or photo read by the AI. -> lines; [] plus a by-hand line when the AI is off or fails."""
    if not assistant.configured():
        return [_by_hand(im, where, "The AI is not switched on (no API key), so this page was not read")]
    try:
        got = assistant.page_read(_for_ai(im), where)
    except RuntimeError as x:
        return [_by_hand(im, where, "The AI could not read this page (%s)" % x)]
    out = []
    for d in got["lines"]:
        flags = list(flags_extra) + ["Read by the AI from the picture: check it"] + ["Not readable: %s" % u for u in d["unclear"]]
        if d["kind"] == "item" and d["qty"] is None and not any("quantit" in u.lower() or "qty" in u.lower() for u in d["unclear"]):
            flags.append("No quantity on the page")
        out.append(dict(kind=d["kind"], area=d["area"], serial=d["serial"], text=d["text"], size=d["size"] or boqread.size_from(d["text"]),
                        unit=d["unit"], qty=d["qty"], where=where, picture_data=(_png(_crop(im, d["box"])), "png"), flags=flags))
    if not out:
        out.append(_by_hand(im, where, "Nothing to supply was found on this page"))
    boqread._cross_checks(out)
    return out


def _by_hand(im, where, why):
    return dict(kind="item", area="", serial="", text="%s: type the items on this page by hand" % where, size="", unit="", qty=None,
                where=where, picture_data=(_png(im), "png"), flags=[why, "Type the items on this page by hand"])


def _pdf(path, name):
    import pymupdf
    from PIL import Image
    try:
        doc = pymupdf.open(path)
    except Exception:                                                     # noqa: BLE001
        raise NotReadable("“%s” could not be opened as a PDF" % name)
    if doc.needs_pass:
        raise NotReadable("“%s” is locked with a password. Ask the client for an open copy." % name)
    out, n = [], doc.page_count
    for i, page in enumerate(doc):
        where = "%s, page %d" % (name, i + 1)
        if i >= MAX_PAGES:
            out.append(dict(kind="item", area="", serial="", text="%s: pages %d to %d were not read" % (name, MAX_PAGES + 1, n), size="", unit="",
                            qty=None, where="%s, pages %d-%d" % (name, MAX_PAGES + 1, n), picture_data=None,
                            flags=["Only the first %d pages are read: split the file or type these by hand" % MAX_PAGES]))
            break
        pix = page.get_pixmap(dpi=110)
        im = Image.open(io.BytesIO(pix.tobytes("png")))
        lines = []
        if page.get_text("text").strip():                                  # a text layer: the rules first
            try:
                tables = page.find_tables().tables
            except Exception:                                             # noqa: BLE001
                tables = []
            for t in tables:
                rows = [[c if c is None else " ".join(str(c).split()) for c in r] for r in (t.extract() or [])]
                got = boqread._lines(where, rows)
                for d in got:
                    d["where"] = d["where"].replace(", row", ", table row")
                    d["picture_data"] = d.get("picture_data") or (_png(_crop(im, _bbox(t.bbox, page))), "png")
                lines += got
        out += lines if lines else _by_ai(im, where)
    return out


def _bbox(b, page):
    w, h = page.rect.width, page.rect.height
    return [b[0] / w, b[1] / h, b[2] / w, b[3] / h]


def _picture(path, name):
    from PIL import Image, ImageOps
    try:
        im = ImageOps.exif_transpose(Image.open(path))
    except Exception:                                                     # noqa: BLE001
        raise NotReadable("“%s” could not be opened as a picture. Save it as JPG or PNG and add it again." % name)
    return _by_ai(im, name)


def read(path, name, kind):
    """kind pdf | image | photo (as references.kind_of gives). Raises NotReadable with the reason in plain words."""
    name = name or os.path.basename(path)
    if kind == "pdf":
        return _pdf(path, name)
    if kind in ("image", "photo"):
        return _picture(path, name)
    raise NotReadable("“%s” is not a PDF or a picture" % name)
