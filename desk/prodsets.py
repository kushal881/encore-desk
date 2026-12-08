"""v5 N23 (mockup v5): the quotation's Production tab and production sets.

Production picks approved drawings and makes a production set under the quotation (S1, S2 ...). Each set has tabs:
Complete BOM (every product in the set, panel-saw rules), Product BOM (one per product), Cutting lists (board cutting diagrams),
Labels (60 x 40 panel labels and board labels), Production drawings and Department drawings (the products' own production
sets, with the copy for each department). Everything is made by the approved engines, each product on the engine version its
issued revision was drawn on; nothing here edits a drawing. When a product in a set gets a newer revision the set is flagged
"Make it again" (redo). A product drawn by the AI as a picture (old bridge drawings) is left out of the BOM and cutting with a note.
The Production section (/production) lists the sets by quotation.
"""
import datetime, os
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse
from sqlalchemy import select
from . import db, engines, bridge, storage
from .app import T, User, ctx, load

router = APIRouter()
TABS = (("bom", "Complete BOM"), ("pbom", "Product BOM"), ("cutting", "Cutting lists"), ("labels", "Labels"),
        ("drawings", "Production drawings"), ("dept", "Department drawings"))


def _approved_revs(o):
    """{revision id} the client approved (portal or recorded), plus every issued drawing when the whole order is approved."""
    with db.Session() as s:
        ids = set(s.scalars(select(db.Approval.revision_id).where(db.Approval.order_id == o.id, db.Approval.outcome == "approved")))
    return ids


def choices(o):
    """The products production can pick: [dict(no, name, rev, rid, approved, engine, why)] for every issued, not cancelled product."""
    ok_ids = _approved_revs(o)
    whole = (getattr(o, "stage", "") in ("approved", "production", "completed")) and not getattr(o, "approval_pending", False)
    out = []
    for l in o.lines:
        r = l.last_rev
        if r is None or getattr(l, "cancelled_at", None):
            continue
        pic = r.engine_version == bridge.BRIDGE and not bridge.info(r).get("ai")
        out.append(dict(no=l.no, name=(l.name or "").split("(")[0].strip(), rev=r.rev, number=r.number, rid=r.id,
                        approved=r.id in ok_ids or whole, engine=not pic))
    return out


def batches(o):
    with db.Session() as s:
        return s.scalars(select(db.ProdBatch).where(db.ProdBatch.order_id == o.id).order_by(db.ProdBatch.no.desc())).all()


def redo(o, b):
    """Products of set b whose drawing changed since (a newer revision, or cancelled): [text]. Empty = the set is current."""
    now = {l.no: (l.last_rev.id if l.last_rev else 0, getattr(l, "cancelled_at", None)) for l in o.lines}
    out = []
    for no, rid in (b.revs or {}).items():
        cur = now.get(int(no))
        if cur is None or cur[1]:
            out.append("Product %s is cancelled" % no)
        elif cur[0] != rid:
            out.append("Product %s has a newer revision" % no)
    return out


def make(o, nos, user, started_early=False):
    """Makes production set S(n+1) for products nos. -> the ProdBatch. Raises HTTPException for a choice that is not allowed."""
    from .app import line_sets, _folder
    from . import storage
    picks = {c["no"]: c for c in choices(o)}
    nos = sorted({int(n) for n in nos if str(n).strip().isdigit()})
    if not nos:
        raise HTTPException(400, "Tick at least one drawing")
    bad = [n for n in nos if n not in picks]
    if bad:
        raise HTTPException(400, "Product %s is not issued (or cancelled)" % ", ".join(map(str, bad)))
    waiting = [n for n in nos if not picks[n]["approved"]]
    if waiting and not started_early:
        raise HTTPException(400, "Product %s is not approved by the client yet" % ", ".join(map(str, waiting)))
    if getattr(o, "quote_open", False):
        from .quotes import lock_reason
        raise HTTPException(400, lock_reason(o.id))
    lines = {l.no: l for l in o.lines}
    revs = {lines[n].last_rev.number: lines[n].last_rev.spec for n in nos if picks[n]["engine"]}
    with db.Session() as s:
        last = s.scalars(select(db.ProdBatch.no).where(db.ProdBatch.order_id == o.id).order_by(db.ProdBatch.no.desc())).first() or 0
    b = db.ProdBatch(order_id=o.id, no=last + 1, revs={str(n): picks[n]["rid"] for n in nos}, files={}, errors={}, made_by=user.name)
    pic = [n for n in nos if not picks[n]["engine"]]
    if pic:
        b.note = "Not in the BOM and cutting (drawn as a picture, its BOM came with it): " + ", ".join("Product %d" % n for n in pic)
    stamp = "%d/sets/S%d-%s" % (o.id, b.no, datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    client = o.client.name
    # production drawings first (the department copies come from them)
    try:
        made, failed = line_sets(o, "PRODUCTION", user=user, only=set(nos))
        if failed:
            b.errors["drawings"] = "; ".join(failed)
    except HTTPException as e:
        b.errors["drawings"] = e.detail
    if revs:
        try:
            b.files["complete_bom"] = engines.bom(revs, stamp + "/complete-bom.xlsx", panel_saw=True, client=client)
        except RuntimeError as e:
            b.errors["bom"] = str(e)
        pb = {}
        for n in nos:
            if not picks[n]["engine"]:
                continue
            r = lines[n].last_rev
            try:
                pb[str(n)] = engines.bom({r.number: r.spec}, stamp + "/product-%d-bom.xlsx" % n, panel_saw=True, client=client)
            except RuntimeError as e:
                b.errors["pbom%d" % n] = str(e)
        b.files["product_bom"] = pb
        if engines.has_cutting():
            try:
                got = engines.cutting(revs, stamp + "/cutting", client=client)
                b.files["cutting"], b.files["labels"] = got["diagrams"], got["labels"]
                if got.get("plan"):
                    b.files["plan"] = got["plan"]                            # v5 N27: the cutting layout, for the editor
                b.files["labels_count"] = got.get("labels_count", 0)
            except RuntimeError as e:
                b.errors["cutting"] = str(e)
        else:
            b.errors["cutting"] = "The approved engines (%s) make no cutting diagrams" % engines.version_label()
        if engines.has_board_labels():
            ps_ = next((x for l in o.lines for x in l.sets if x.kind == "PRODUCTION"), None)
            try:
                got = engines.board_labels(revs, stamp + "/boardlabels", client=client, job=(ps_.details.get("job_order") if ps_ else "") or o.job_order or "",
                                           deadline=(ps_.details.get("deadline") if ps_ else "") or o.delivery_date or "")
                b.files["boardlabels"], b.files["boards"] = got["pdf"], got["boards"]
            except RuntimeError as e:
                b.errors["boardlabels"] = str(e)
    with db.Session() as s:
        s.add(b)
        s.add(db.Message(order_id=o.id, who="desk", text="Production set S%d made by %s: %s.%s" % (
            b.no, user.name, ", ".join("Product %d" % n for n in nos), (" Not made: " + "; ".join(b.errors.values())) if b.errors else "")))
        s.commit()
        s.refresh(b)
        folder = _folder(s, o.client_id)
    if folder:                                                           # kept in the storage bucket
        for k, name in (("complete_bom", "Complete BOM.xlsx"), ("cutting", "Cutting diagrams.pdf"), ("labels", "Panel labels.pdf"), ("boardlabels", "Board labels.pdf")):
            if b.files.get(k):
                storage.keep(b.files[k], "%s/Bill of Material/S%d-%s" % (folder, b.no, name))
    return b


@router.get("/orders/{ref}/production", response_class=HTMLResponse)
def page(request: Request, ref: str, s: int = 0, t: str = "bom", msg: str = "", user=User):
    from .quotepage import locks, early, _stage_page
    from .production import current_set, DEPTS
    o = load(ref)
    if "production" in locks(o):
        return _stage_page(request, ref, "production", user)
    bs = batches(o)
    cur = next((b for b in bs if b.no == s), bs[0] if bs else None)
    lines = {l.no: l for l in o.lines}
    sets = {}
    if cur is not None:
        for no in cur.revs:
            l = lines.get(int(no))
            if l is not None:
                sets[int(no)] = current_set(l)
    return T.TemplateResponse(request, "prodsets.html", ctx(user, o=o, tab="production", picks=choices(o), bs=bs, cur=cur, t=t if t in dict(TABS) else "bom",
                                                            TABS=TABS, redo=redo(o, cur) if cur else [], lines=lines, sets=sets, depts=DEPTS, msg=msg,
                                                            started=early(o).get("production"), redo_of={b.id: bool(redo(o, b)) for b in bs}))


@router.post("/orders/{ref}/production/sets")
async def make_set(request: Request, ref: str, user=User):
    from .quotepage import locks, early
    if user.role == "sales":
        raise HTTPException(403, "Production sets are made by production, designers and the administrators")
    o = load(ref)
    if "production" in locks(o):
        raise HTTPException(400, "Production is not open yet")
    form = await request.form()
    nos = form.getlist("no")
    if form.get("again"):                                                # Make it again: the same products as that set
        with db.Session() as s:
            old = s.get(db.ProdBatch, int(form.get("again")))
        if old is None or old.order_id != o.id:
            raise HTTPException(404)
        nos = list(old.revs)
    b = make(o, nos, user, started_early="production" in early(o))
    return RedirectResponse("/orders/%s/production?s=%d" % (ref, b.no), status_code=303)


@router.get("/orders/{ref}/production/sets/{bid}/file/{what}")
def set_file(ref: str, bid: int, what: str, no: int = 0, user=User):
    o = load(ref)
    with db.Session() as s:
        b = s.get(db.ProdBatch, bid)
    if b is None or b.order_id != o.id:
        raise HTTPException(404)
    path = (b.files.get("product_bom") or {}).get(str(no)) if what == "product_bom" else b.files.get(what) if what in ("complete_bom", "cutting", "labels", "boardlabels") else None
    if not path or not os.path.exists(path):
        raise HTTPException(404, "This file was not made")
    names = dict(complete_bom="S%d Complete BOM.xlsx", product_bom="S%%d Product %d BOM.xlsx" % no, cutting="S%d Cutting diagrams.pdf",
                 labels="S%d Panel labels.pdf", boardlabels="S%d Board labels.pdf")
    return FileResponse(path, filename="%s-%s" % (o.source_ref, names[what] % b.no))


def by_quotation():
    """The Production section: every quotation with production sets, newest first: [dict(ref, client, sets=[(no, products, redo)])]."""
    out = []
    with db.Session() as s:
        oids = list(dict.fromkeys(s.scalars(select(db.ProdBatch.order_id).order_by(db.ProdBatch.id.desc()))))
    for oid in oids:
        with db.Session() as s:
            ref = s.get(db.Order, oid).source_ref
        o = load(ref)
        if getattr(o, "archived_at", None):
            continue
        out.append(dict(ref=ref, client=o.client.name, sets=[dict(no=b.no, products=", ".join(sorted(b.revs, key=int)), redo=bool(redo(o, b)), at=b.made_at)
                                                            for b in batches(o)]))
    return out


@router.get("/orders/{ref}/production/sets/{bid}/all.zip")
def set_all(ref: str, bid: int, user=User):
    """Kushal 8-Dec-2026 (fewer steps): everything in one production set in one download - complete BOM, each product's BOM,
    cutting diagrams, panel and board labels, each product's production drawings. Files not made are left out."""
    import io, zipfile
    from fastapi.responses import Response
    from .production import current_set
    o = load(ref)
    with db.Session() as s:
        b = s.get(db.ProdBatch, bid)
    if b is None or b.order_id != o.id:
        raise HTTPException(404)
    pre = "%s-S%d" % (o.source_ref, b.no)
    files = []
    for key, name in (("complete_bom", "Complete BOM.xlsx"), ("cutting", "Cutting diagrams.pdf"), ("labels", "Panel labels.pdf"), ("boardlabels", "Board labels.pdf")):
        if b.files.get(key):
            files.append((b.files[key], "%s %s" % (pre, name)))
    for no, path in sorted(((int(k), v) for k, v in (b.files.get("product_bom") or {}).items()), key=lambda x: x[0]):
        files.append((path, "%s Product %d BOM.xlsx" % (pre, no)))
    lines = {l.no: l for l in o.lines}
    for no in sorted(int(x) for x in b.revs):
        ps = current_set(lines[no]) if no in lines else None
        for f in (ps.files if ps else []):
            if f.get("pdf"):
                files.append((storage.local(f["pdf"]) or f["pdf"], "%s Product %d %s.pdf" % (pre, no, storage.safe(f.get("title") or "drawing"))))
    buf = io.BytesIO()
    n = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path, name in files:
            if path and os.path.exists(path):
                z.write(path, name); n += 1
    if not n:
        raise HTTPException(404, "Nothing was made in this set yet")
    return Response(buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="%s all files.zip"' % pre})
