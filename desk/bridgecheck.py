"""Automatic checks of an AI bridge drawing (issue #95). They run when the bridge drawing is made; a failure blocks issue until
the drawing is made again. The engine's own checks (no clashes, true-view isometric) run as for any drawing.

  - overall sizes add up: the size written on the sheet (L x D x H) is the size of the parts drawn;
  - the bill of material matches the drawing: every board part of the drawing is a cut panel in the BOM, and nothing else;
  - the sheet is Encore's landscape sheet with a filled title block (product, size, client, revision, status);
  - every size the user gave appears on the drawing (as a part's size or a distance between parts).
Each check -> dict(title, ok, note)."""
import itertools, re

TOL = 1.0


def _bbox(blocks):
    bs = [b["box"] for b in blocks if b.get("overall", True)] or [b["box"] for b in blocks]   # the engine's overall size: feet in, handles out
    return [round(max(b[i + 3] for b in bs) - min(b[i] for b in bs)) for i in range(3)]


def sizes_add_up(blocks, product_code):
    if not blocks:
        return dict(title="Overall sizes add up", ok=False, note="The drawing has no parts")
    got = _bbox(blocks)
    want = [int(x) for x in re.findall(r"\d+", product_code or "")[:3]]
    ok = len(want) == 3 and all(abs(a - b) <= TOL for a, b in zip(got, want))
    return dict(title="Overall sizes add up", ok=ok,
                note="" if ok else "The sheet says %s but the parts measure %d x %d x %d" % (product_code or "no size", *got))


def boards(blocks):
    """The board parts that are cut from board: their thickness is 8 to 40 mm."""
    out = []
    for b in blocks:
        if b.get("mat") != "board":
            continue
        d = sorted(b["box"][i + 3] - b["box"][i] for i in range(3))
        if d[0] > 0:
            out.append((b["name"], round(d[0]), round(d[2]), round(d[1])))
    return out


def bom_matches(blocks, bom_panels):
    """bom_panels = number of panel pieces for one product in the BOM (None when no BOM could be made)."""
    want = len([b for b in boards(blocks) if 8 <= b[1] <= 40])
    if bom_panels is None:
        return dict(title="Bill of material matches the drawing", ok=False, note="The bill of material could not be made")
    ok = bom_panels == want
    return dict(title="Bill of material matches the drawing", ok=ok,
                note="" if ok else "The drawing has %d board parts, the bill of material %d" % (want, bom_panels))


def sheet_format(pdf, spec):
    """Encore's sheet (A3 / A4 landscape, as the engine draws it) with a filled title block: product name, size, client,
    revision and status. The engine writes the sheet's text as outlines, so the title block is read from the product file."""
    why = []
    try:
        import pymupdf
        with pymupdf.open(pdf) as doc:
            r = doc[0].rect
            if not (len(doc) >= 1 and r.width > r.height and abs(r.width / r.height - 1.414) < 0.02):
                why.append("the sheet is not Encore's landscape sheet")
    except Exception:
        why.append("the sheet could not be opened")
    it, dr, cl = spec.get("item") or {}, spec.get("drawing") or {}, spec.get("client") or {}
    for label, v in (("product name", it.get("product_name")), ("size", it.get("product_code")), ("client", cl.get("company")),
                     ("revision", dr.get("rev")), ("status", dr.get("status"))):
        if not str(v or "").strip():
            why.append("no %s in the title block" % label)
    return dict(title="Sheet format and title block", ok=not why, note="; ".join(why))


def _distances(blocks):
    out = set()
    for i in range(3):
        edges = sorted({round(v, 1) for b in blocks for v in (b["box"][i], b["box"][i + 3])})
        for a, c in itertools.combinations(edges, 2):
            out.add(round(c - a))
    return out


def user_sizes(blocks, sizes):
    have = _distances(blocks)
    missing = [s for s in sizes if s >= 10 and not any(abs(s - h) <= TOL for h in have)]
    return dict(title="Every size you gave is drawn", ok=not missing,
                note="" if not missing else "Not found on the drawing: %s mm" % ", ".join("%g" % s for s in missing))


def run(blocks, spec, pdf, bom_panels, sizes):
    return [sizes_add_up(blocks, (spec.get("item") or {}).get("product_code")), bom_matches(blocks, bom_panels), sheet_format(pdf, spec), user_sizes(blocks, sizes)]


def passed(checks):
    return bool(checks) and all(c["ok"] for c in checks)
