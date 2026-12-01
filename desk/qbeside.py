"""Issue #130: each question is shown beside the product it is about.

On Specify and the Products tab a product's line text and its picture sit on one side and its open questions (with their answer
buttons) on the other; on a narrow screen the questions come directly under the picture. The Client conversation keeps the full
list, with the product line and a small picture above each question. This module only picks the picture for each product and the
place an answer returns to; what is asked is not changed here.

The picture, best first: the drawing (the issued revision when the preview is the issued one, else the preview), then the
product's own sketch (a reference uploaded for that product, image or PDF), then the Odoo photograph. None of them: no picture."""
from . import references


def _drawing(l):
    d = getattr(l, "drawing", None)
    if getattr(l, "issued_current", False) and getattr(l, "last_rev", None) is not None:
        return dict(src="/revisions/%d/png" % l.last_rev.id, kind="drawing", text="Issued drawing, Rev %s" % l.last_rev.rev)
    if d is not None and d.status == "preview" and getattr(d, "id", None):
        v = int(d.made_at.timestamp()) if getattr(d, "made_at", None) else 0       # old data: a drawing without a made time
        return dict(src="/drawings/%d/png?v=%d" % (d.id, v), kind="drawing", text="Preview drawing")
    if d is None and getattr(l, "last_rev", None) is not None:                   # old data: an issued revision with no preview kept
        return dict(src="/revisions/%d/png" % l.last_rev.id, kind="drawing", text="Issued drawing, Rev %s" % l.last_rev.rev)
    return None


def picture(l, sketches=()):
    """-> dict(src, kind: drawing | sketch | photo, text) or None."""
    p = _drawing(l)
    if p:
        return p
    for r in sketches:
        return dict(src="/references/%d/thumb" % r.id, kind="sketch", text="Sketch: %s" % (r.name or "reference"))
    if getattr(l, "photo", None):
        return dict(src="/photos/%s?v=%s" % (l.photo, getattr(l, "photo_v", "") or ""), kind="photo", text="Photograph from Odoo")
    return None


def attach(o, user):
    """Sets l.pic on every product of the order (production staff see only references ticked for production)."""
    try:
        refs = references.listed(o.id, production=getattr(user, "role", "") == "production")
    except Exception:                                                     # noqa: BLE001 -- no references table in very old data
        refs = []
    for l in o.lines:
        own = [r for r in refs if r.line_no == l.no and r.thumb and r.kind in ("image", "pdf")]
        l.pic = picture(l, own)
    return o


BACKS = ("specify", "products", "work")


def back_to(ref, back, no, qid):
    """Where an answer returns to: the same product on the page it was given on."""
    if back == "specify":
        return "/orders/%s/specify/%d#product-%d" % (ref, no, no)
    if back == "products":
        return "/orders/%s/products#product-%d" % (ref, no)
    return "/orders/%s/work#q%d" % (ref, qid)
