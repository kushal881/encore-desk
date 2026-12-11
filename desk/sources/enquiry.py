"""v6 N6 (desk #262): a confirmed BOQ as the project's order. The desk's other parts (products, questions, the no-drawing
list, the quotation change matrix) read it exactly like a quotation from Odoo.

- ref = the enquiry number (ENQ-2026-0001); it reads the latest confirmed BOQ revision, never unconfirmed edits.
- Encore model and Custom lines are products to draw; Bought-out and Trading lines are listed with no drawing; Not our
  scope lines are left out. Each line keeps its BOQ line id (boq-<id>) so a later revision is compared line by line."""
import re
from sqlalchemy import select
from .base import SourceOrder, SourceLine
from .. import db

REF = re.compile(r"^ENQ-\d{4}-\d{4}$")
NO_DRAWING = {"bought": "Bought-out item", "trading": "Trading item"}


def _fmt(q):
    return ("%g" % q) if q is not None else ""


def lines_from(rev_lines):
    out, no = [], 0
    for d in rev_lines:
        if d.get("kind") != "item" or d.get("tag") == "scope":
            continue
        why = NO_DRAWING.get(d.get("tag"), "")
        name = (d.get("model") or d.get("text") or "").strip()
        desc = "; ".join(x for x in (d.get("text") if d.get("model") else "", ("Size %s" % d["size"]) if d.get("size") else "",
                                     ("Area: %s" % d["area"]) if d.get("area") else "", d.get("note") or "") if x)
        if not why:
            no += 1
        out.append(SourceLine(no=0 if why else no, name=name, description=desc, qty=float(d.get("qty") or 0), unit=d.get("unit") or "",
                              no_drawing=why, line_ref="boq-%s" % d.get("id", "%s-%s" % (d.get("serial"), d.get("area")))))
    return out


class EnquirySource:
    def get_order(self, ref):
        if not REF.match(ref or ""):
            raise KeyError(ref)
        with db.Session() as s:
            e = s.scalar(select(db.Enquiry).where(db.Enquiry.number == ref))
            if e is None:
                raise KeyError(ref)
            rev = s.scalars(select(db.ReqListRev).where(db.ReqListRev.enquiry_id == e.id).order_by(db.ReqListRev.rev.desc())).first()
            if rev is None:
                raise KeyError(ref)                                       # no confirmed BOQ yet: nothing to draw from
            emails = [dict(email=e.email, name=e.contact or e.client_name)] if e.email else []
            return SourceOrder(source="enquiry", ref=e.number, client_name=e.client_name, client_contact=e.contact,
                               delivery=[e.site] if e.site else [], salesperson=e.by, lines=lines_from(rev.lines), client_emails=emails)
