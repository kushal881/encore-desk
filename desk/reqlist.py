"""v6 N5 (desk #261): the Requirement List of an enquiry.

Lines are read from the client's files (N2-N4). The salesperson decides how each one is supplied (tag), picks the Encore
model or the bought-out product from Products, answers the line's checks, splits, adds or removes lines, and accepts or
excepts the client's terms. "Confirm list" needs every line decided; it keeps the list as Rev 1, 2... (ReqListRev), and
the next client change starts from it. Rules only, no AI here.
Tags: encore (Encore model) · custom · bought (bought-out) · trading · scope (not our scope) · to_confirm."""
import datetime, re
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from . import db
from .app import T, User, ctx

router = APIRouter()

TAGS = (("encore", "Encore model"), ("custom", "Custom"), ("bought", "Bought-out"), ("trading", "Trading"),
        ("scope", "Not our scope"), ("to_confirm", "To confirm"))
TAG_NAMES = dict(TAGS)
NOT_OURS = re.compile(r"\b(wall\s*panel\w*|panelling|paneling|stone|granite|marble\s+top\s+only|plumbing|sanitary|appliance\w*|"
                      r"television|\btv\b|lcd|printer|glazing|false\s+ceiling|flooring|curtain\w*|blinds?|sculpture|plant(s|er)?\s+only)\b", re.I)
SEATING = re.compile(r"\b(chair\w*|sofa\w*|seating|stool\w*|lounge)\b", re.I)


def auto_tag(text, kind="item"):
    """First guess for a freshly read line; the salesperson always decides. Seating is bought out (Encore doesn't draw it);
    wall panels, stone, plumbing and appliances are not Encore's scope."""
    if kind == "term":
        return "to_confirm"
    if NOT_OURS.search(text or ""):
        return "scope"
    if SEATING.search(text or ""):
        return "bought"
    return "to_confirm"


def open_points(line):
    """Why a line still blocks the list (plain words), or [] when it is decided."""
    out = []
    if line.removed_at:
        return out
    if line.kind == "term":
        if line.tag not in ("accept", "except"):
            out.append("Accept or except this term")
        elif line.tag == "except" and not (line.note or "").strip():
            out.append("Write the exception")
        return out
    if line.tag == "to_confirm":
        out.append("Choose how it is supplied")
    if line.tag in ("encore", "bought") and not (line.model or "").strip():
        out.append("Pick the %s" % ("Encore model" if line.tag == "encore" else "product"))
    if line.flags and not line.checked:
        out.append("Look at its checks")
    if line.kind == "item" and line.tag not in ("scope",) and not line.qty:
        out.append("Enter the quantity")
    return out


def _enq(s, number):
    e = s.scalar(select(db.Enquiry).where(db.Enquiry.number == number))
    if e is None:
        raise HTTPException(404, "Enquiry %s was not found" % number)
    return e


def _need(user):
    if user.role == "production":
        raise HTTPException(403, "Enquiries are not open to production")


def live_lines(s, enquiry_id):
    return [l for l in s.scalars(select(db.ReqLine).where(db.ReqLine.enquiry_id == enquiry_id).order_by(db.ReqLine.no, db.ReqLine.id))
            if not l.removed_at]


def snapshot(l):
    return dict(id=l.id, area=l.area, serial=l.serial, text=l.text, size=l.size, unit=l.unit, qty=l.qty, kind=l.kind, tag=l.tag,
                model=l.model, note=l.note)


def confirm(number, user):
    """Rev N+1 of the list. Raises HTTPException(400) naming the open lines when any is undecided."""
    with db.Session() as s:
        e = _enq(s, number)
        lines = live_lines(s, e.id)
        if not lines:
            raise HTTPException(400, "The list is empty")
        open_ = [(l.serial or str(l.no)) for l in lines if open_points(l)]
        if open_:
            raise HTTPException(400, "%d line%s still to decide: %s" % (len(open_), "" if len(open_) == 1 else "s", ", ".join(open_[:8])))
        e.list_rev = (e.list_rev or 0) + 1
        for l in lines:
            l.rev = e.list_rev
        s.add(db.ReqListRev(enquiry_id=e.id, rev=e.list_rev, lines=[snapshot(l) for l in lines], by=user.name[:120]))
        e.status = "confirmed"
        s.commit()
        rev, number, kind = e.list_rev, e.number, e.kind
    to_project(number, rev, kind, user)
    return rev


def to_project(number, rev, kind, user):
    """v6 N6 (#262): Rev 1 makes the project (its products from the BOQ); a later revision goes through the quotation change
    matrix like an Odoo quotation change, by drawing stage. Trading and OEM costing jobs have no drawings: no project."""
    from .sources.enquiry import NO_DRAWING  # noqa: F401
    if kind in ("trading", "oem"):
        return None
    from .app import load
    from . import quotes
    with db.Session() as s:
        o = s.scalar(select(db.Order).where(db.Order.source_ref == number))
    if o is None:
        o = load(number)
        with db.Session() as s:
            od = s.get(db.Order, o.id)
            od.needs_layout = kind == "office"
            od.brief = "From enquiry %s, BOQ Rev %d." % (number, rev)
            s.add(db.Message(order_id=o.id, who="desk", text="Project made from enquiry %s, BOQ Rev %d, confirmed by %s." % (number, rev, user.name)))
            s.commit()
        return o
    quotes.check(number, why="BOQ Rev %d" % rev)
    return o


def brief_lines(number):
    """BOQ lines per area, as layout brief lines ("12 ZEE linear 1200 x 600"): {area (lower case): [text]}."""
    with db.Session() as s:
        e = s.scalar(select(db.Enquiry).where(db.Enquiry.number == number))
        if e is None:
            return {}
        rev = s.scalars(select(db.ReqListRev).where(db.ReqListRev.enquiry_id == e.id).order_by(db.ReqListRev.rev.desc())).first()
    out = {}
    for d in (rev.lines if rev else []):
        if d.get("kind") != "item" or d.get("tag") in ("scope", "trading") or not d.get("qty"):
            continue
        what = (d.get("model") or d.get("text") or "").strip()
        size = d.get("size") or ""
        txt = "%g %s%s" % (d["qty"], what, (" " + size) if size and size not in what else "")
        out.setdefault((d.get("area") or "").strip().lower(), []).append(txt)
    return out


def compare(old, new):
    """Rev-to-rev changes. Lines match on serial + area, else on the item text. -> list of (change, before, after)."""
    key = lambda d: (d.get("serial") or "", d.get("area") or "") if d.get("serial") else ("", (d.get("text") or "").lower())
    o = {key(d): d for d in old}
    n = {key(d): d for d in new}
    out = []
    for k, d in n.items():
        if k not in o:
            out.append(("Added", None, d))
        else:
            b = o[k]
            diffs = [f for f in ("qty", "size", "tag", "model", "text") if (b.get(f) or "") != (d.get(f) or "")]
            if diffs:
                out.append(("Changed: " + ", ".join({"qty": "quantity", "tag": "supply", "text": "item"}.get(f, f) for f in diffs), b, d))
    for k, d in o.items():
        if k not in n:
            out.append(("Removed", d, None))
    return out


def products(tag):
    """Products to pick from: seating for bought-out, the rest for Encore models."""
    with db.Session() as s:
        rows = list(s.scalars(select(db.LibraryProduct).where(db.LibraryProduct.active == True).order_by(db.LibraryProduct.name)))  # noqa: E712
    seat = lambda p: bool(SEATING.search(p.name + " " + (p.category or "")))
    return [p.name for p in rows if (seat(p) if tag == "bought" else not seat(p))]


# ---- pages ---------------------------------------------------------------------------------------------------------

@router.get("/enquiries/{number}/list", response_class=HTMLResponse)
def list_page(request: Request, number: str, line: int = 0, show: str = "all", error: str = "", done: str = "", user=User):
    _need(user)
    with db.Session() as s:
        e = _enq(s, number)
        lines = live_lines(s, e.id)
        revs = [r.rev for r in s.scalars(select(db.ReqListRev).where(db.ReqListRev.enquiry_id == e.id).order_by(db.ReqListRev.rev))]
        s.expunge_all()
    items = [l for l in lines if l.kind == "item"]
    terms = [l for l in lines if l.kind == "term"]
    opens = {l.id: open_points(l) for l in lines}
    shown = [l for l in items if show == "all" or (show == "open" and opens[l.id]) or l.tag == show]
    sel = next((l for l in items if l.id == line), shown[0] if shown else (items[0] if items else None))
    counts = {k: sum(1 for l in items if l.tag == k) for k, _ in TAGS}
    return T.TemplateResponse(request, "reqlist.html", ctx(user, e=e, items=items, terms=terms, shown=shown, sel=sel, opens=opens, show=show,
                                                            counts=counts, tags=TAGS, tag_names=TAG_NAMES, revs=revs, error=error, done=done,
                                                            n_open=sum(1 for v in opens.values() if v),
                                                            choices=products(sel.tag) if sel and sel.tag in ("encore", "bought") else [], nav="new"))


def _edited(s, enquiry_id):
    """A change after the BOQ was confirmed: it must be confirmed again (a new revision) before costing or drawings use it."""
    e = s.get(db.Enquiry, enquiry_id)
    if e.status not in ("new", "list"):
        e.status = "changed"


def _line(s, lid):
    l = s.get(db.ReqLine, lid)
    if l is None or l.removed_at:
        raise HTTPException(404, "This line is not there any more")
    return l


@router.post("/enquiries/lines/{lid}/save")
def save_line(lid: int, tag: str = Form(""), model: str = Form(""), qty: str = Form(""), size: str = Form(""), area: str = Form(""),
              text: str = Form(""), note: str = Form(""), checked: str = Form(""), show: str = Form("all"), user=User):
    _need(user)
    with db.Session() as s:
        l = _line(s, lid)
        number = s.get(db.Enquiry, l.enquiry_id).number
        if l.kind == "term":
            if tag in ("accept", "except"):
                l.tag = tag
            l.note = (note or "").strip()[:2000]
        else:
            if tag in TAG_NAMES:
                l.tag = tag
            l.model = " ".join((model or "").split())[:300] if l.tag in ("encore", "bought") else ""
            if qty.strip():
                try:
                    l.qty = float(qty)
                except ValueError:
                    return RedirectResponse("/enquiries/%s/list?line=%d&error=%s" % (number, lid, "Quantity must be a number"), status_code=303)
            l.size = " ".join((size or l.size).split())[:120]
            l.area = " ".join((area or l.area).split())[:200]
            l.text = (text or l.text).strip()
            l.note = (note or "").strip()[:2000]
            l.checked = bool(checked) or l.checked
        l.by = user.name[:120]
        _edited(s, l.enquiry_id)
        s.commit()
    nxt = "&line=%d" % lid
    return RedirectResponse("/enquiries/%s/list?show=%s%s&done=Saved" % (number, show, nxt), status_code=303)


@router.post("/enquiries/lines/{lid}/split")
def split_line(lid: int, qty: str = Form(""), area: str = Form(""), user=User):
    _need(user)
    with db.Session() as s:
        l = _line(s, lid)
        number = s.get(db.Enquiry, l.enquiry_id).number
        try:
            q = float(qty)
        except ValueError:
            q = 0
        if not l.qty or q <= 0 or q >= l.qty:
            return RedirectResponse("/enquiries/%s/list?line=%d&error=%s" % (number, lid, "Split needs a quantity smaller than %g" % (l.qty or 0)), status_code=303)
        l.qty -= q
        n = db.ReqLine(enquiry_id=l.enquiry_id, rev=l.rev, no=l.no, kind=l.kind, area=(area or l.area)[:200], serial=l.serial, text=l.text,
                       size=l.size, unit=l.unit, qty=q, file_id=l.file_id, where=l.where, picture=l.picture, flags=l.flags, tag=l.tag,
                       model=l.model, checked=l.checked, by=user.name[:120])
        s.add(n); _edited(s, l.enquiry_id); s.commit()
        nid = n.id
    return RedirectResponse("/enquiries/%s/list?line=%d&done=Split" % (number, nid), status_code=303)


@router.post("/enquiries/lines/{lid}/remove")
def remove_line(lid: int, user=User):
    _need(user)
    with db.Session() as s:
        l = _line(s, lid)
        number = s.get(db.Enquiry, l.enquiry_id).number
        l.removed_at, l.by = db.now(), user.name[:120]
        _edited(s, l.enquiry_id)
        s.commit()
    return RedirectResponse("/enquiries/%s/list?done=Line removed" % number, status_code=303)


@router.post("/enquiries/{number}/lines/add")
def add_line(number: str, area: str = Form(""), text: str = Form(""), qty: str = Form(""), size: str = Form(""), user=User):
    _need(user)
    if not text.strip():
        return RedirectResponse("/enquiries/%s/list?error=%s" % (number, "Enter the item"), status_code=303)
    with db.Session() as s:
        e = _enq(s, number)
        last = s.scalar(select(db.ReqLine.no).where(db.ReqLine.enquiry_id == e.id).order_by(db.ReqLine.no.desc()).limit(1)) or 0
        try:
            q = float(qty) if qty.strip() else None
        except ValueError:
            q = None
        l = db.ReqLine(enquiry_id=e.id, rev=e.list_rev, no=last + 1, kind="item", area=area.strip()[:200], text=text.strip(), size=size.strip()[:120],
                       qty=q, tag=auto_tag(text), where="Added by %s" % user.name, by=user.name[:120])
        s.add(l); _edited(s, e.id); s.commit()
        lid = l.id
    return RedirectResponse("/enquiries/%s/list?line=%d&done=Line added" % (number, lid), status_code=303)


@router.post("/enquiries/{number}/confirm")
def confirm_post(number: str, user=User):
    _need(user)
    from urllib.parse import quote
    try:
        rev = confirm(number, user)
    except HTTPException as x:
        return RedirectResponse("/enquiries/%s/list?show=open&error=%s" % (number, quote(x.detail)), status_code=303)
    return RedirectResponse("/enquiries/%s/list?done=%s" % (number, quote("List confirmed as Rev %d" % rev)), status_code=303)


@router.get("/enquiries/{number}/compare", response_class=HTMLResponse)
def compare_page(request: Request, number: str, a: int = 0, b: int = 0, user=User):
    _need(user)
    with db.Session() as s:
        e = _enq(s, number)
        revs = {r.rev: r.lines for r in s.scalars(select(db.ReqListRev).where(db.ReqListRev.enquiry_id == e.id))}
        now = [snapshot(l) for l in live_lines(s, e.id)]
        s.expunge_all()
    top = max(revs) if revs else 0
    b = b or top
    a = a or (b - 1 if b > 1 else 0)
    old = revs.get(a, []) if a else []
    new = revs.get(b, now) if b else now
    return T.TemplateResponse(request, "reqcompare.html", ctx(user, e=e, a=a, b=b, revs=sorted(revs), changes=compare(old, new), nav="new"))
