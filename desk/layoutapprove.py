"""Layout tool (issues #102 / #103), step 5 (first part): the checklist, the designer's approval, then Kushal's, and the
layout as PDF / DXF / .dwg. An approval is of the layout as it is: any later change (a size, a brief line, an item moved)
voids it, and both approve again. Sending to the client on the portal and products from the layout come in the next PR.
Routes are kept here, apart from app.py; app.py includes this router at its end."""
import hashlib, json, os
from fastapi import APIRouter, Form, HTTPException
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy import select
from . import db, engines, layoutfurn as LF, layoutout, layoutrooms as LR, plan as planmod
from .app import User, load
from .layout import current, _may

router = APIRouter()


def fingerprint(lay, rows):
    """What an approval is of: each room's size and brief, every item's size and place, the unverified-sizes tick."""
    its = [(i.room_id, i.line, i.n, i.std_key, i.L, i.D, i.H, round(i.x), round(i.y), i.rot, i.placed) for i in LF.items(lay)]
    return hashlib.sha256(json.dumps([LF.snapshot(rows), its, bool(lay.unverified_ok)], sort_keys=True, default=str).encode()).hexdigest()[:40]


def state(lay, rows):
    """-> dict(checks=[(ok, text)], ready, designer, kushal, approved, fp). designer / kushal: the approval if it still holds."""
    v = LF.view(lay, rows)
    unver = [r for r in rows if not r.verified]
    checks = [(bool(lay.plan_ok), "Floor plan confirmed"),
              (all(LR.size(r) for r in rows) and bool(rows), "Every room has a size"),
              (not unver or bool(lay.unverified_ok), "All rooms site-verified" if not unver else
               "%d room%s not site-verified%s" % (len(unver), "" if len(unver) == 1 else "s", ": the client's sizes are used (ticked)" if lay.unverified_ok else "")),
              (LR.reached(lay) >= 4, "Furniture confirmed"),
              (not v["asks"] and not v["unplaced"] and bool(v["n"]), "Every brief line is placed"),
              (v["ready"], "No red flags" if v["ready"] else "Red flags on the furniture step")]
    fp = fingerprint(lay, rows)
    designer = lay.designer_ok if lay.designer_ok and lay.designer_fp == fp else ""
    kushal = lay.kushal_ok if lay.kushal_ok and lay.kushal_fp == fp and designer else ""
    return dict(checks=checks, ready=all(ok for ok, _ in checks), designer=designer, kushal=kushal, approved=bool(designer and kushal), fp=fp,
                voided=bool(lay.designer_ok and not designer), unver=unver)


def _step5(ref, user):
    o, lay = LR._editable(ref, user)
    if LR.reached(lay) < 4:
        raise HTTPException(400, "Confirm the furniture first (step 4)")
    return o, lay


@router.post("/orders/{ref}/layout/unverified")
def unverified(ref: str, ok: str = Form(""), user=User):
    """"Sizes not site-verified: the client's sizes are used" (the checklist then lets the layout through, marked so)."""
    o, lay = _step5(ref, user)
    with db.Session() as s:
        x = s.get(db.Layout, lay.id); x.unverified_ok = bool(ok)
        s.add(db.Message(order_id=o.id, who="desk", text="Layout: %s by %s." % (
            "rooms not site-verified, the client's sizes are used" if ok else "site verification required again", user.name)))
        s.commit()
    return LR._go(ref, "approval")


@router.post("/orders/{ref}/layout/approve/{who}")
def approve(ref: str, who: str, user=User):
    """The designer approves first, then Kushal. Each approval is of the layout as it is now."""
    if who not in ("designer", "kushal"):
        raise HTTPException(404)
    o, lay = _step5(ref, user)
    rows = LR.rooms(lay)
    st = state(lay, rows)
    if not st["ready"]:
        raise HTTPException(400, "The checklist is not complete: %s" % next(t for ok, t in st["checks"] if not ok))
    if who == "kushal":
        if user.role != "admin":
            raise HTTPException(403, "Only Kushal approves the layout after the designer")
        if not st["designer"]:
            raise HTTPException(400, "The designer approves first")
    with db.Session() as s:
        x = s.get(db.Layout, lay.id)
        if who == "designer":
            x.designer_ok, x.designer_at, x.designer_fp = user.name, db.now(), st["fp"]
            x.kushal_ok, x.kushal_fp = "", ""                             # a new designer approval needs Kushal's again
        else:
            x.kushal_ok, x.kushal_at, x.kushal_fp = user.name, db.now(), st["fp"]
        s.add(db.Message(order_id=o.id, who="desk", text="Layout Rev %s approved by %s (%s)." % (lay.rev, user.name, "designer" if who == "designer" else "Kushal")))
        s.commit()
    return LR._go(ref, "approval")


def _out(o, lay, kind):
    folder = os.path.join(engines.FILES, str(o.id), "layout")
    os.makedirs(folder, exist_ok=True)
    rows = LR.rooms(lay)
    base = os.path.join(folder, "Layout-%s-Rev%s" % (o.source_ref.replace("/", "-"), lay.rev))
    if kind == "pdf":
        return layoutout.pdf(o, lay, rows, base + ".pdf", approved=state(lay, rows)["approved"])
    path = layoutout.dxf(lay, rows, base + ".dxf")
    if kind == "dwg":
        if not planmod.dwg_out_ready():
            raise HTTPException(400, "The .dwg can't be made here yet: send the DXF.")
        try:
            return planmod.dxf_to_dwg(path, folder)
        except RuntimeError as e:
            raise HTTPException(400, str(e))
    return path


@router.get("/orders/{ref}/layout/out.{kind}")
def download(ref: str, kind: str, user=User):
    """The layout as PDF, DXF or .dwg (a draft until both approvals hold)."""
    if kind not in ("pdf", "dxf", "dwg"):
        raise HTTPException(404)
    o = load(ref)
    lay = current(o.id)
    if lay is None or LR.reached(lay) < 4:
        raise HTTPException(404, "The layout has no confirmed furniture yet")
    path = _out(o, lay, kind)
    media = {"pdf": "application/pdf", "dxf": "image/vnd.dxf", "dwg": "image/vnd.dwg"}[kind]
    return FileResponse(path, media_type=media, filename=os.path.basename(path))


@router.get("/orders/{ref}/layout/odoo.csv")
def odoo_csv(ref: str, user=User):
    """The furniture of the layout as lines for the Odoo quotation (#102 option A): sales adds them in Odoo; the desk then
    sees them as quotation changes, as for any other line."""
    import csv, io
    if not _may(user):
        raise HTTPException(403)
    o = load(ref)
    lay = current(o.id)
    if lay is None or LR.reached(lay) < 4:
        raise HTTPException(404, "The layout has no confirmed furniture yet")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Product", "Size (L x D x H mm)", "Quantity", "Standard / custom", "Rooms"])
    for x in layoutout.odoo_list(lay, LR.rooms(lay)):
        w.writerow([x["item"], x["size"], x["qty"], x["std"], "; ".join(x["rooms"])])
    name = "Layout-%s-Rev%s-for-Odoo.csv" % (o.source_ref.replace("/", "-"), lay.rev)
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="%s"' % name})


def needs(user):
    """For the dashboard and Approvals: layouts that need someone. -> [dict(ref, client, text, url)]"""
    if not _may(user):
        return []
    out = []
    with db.Session() as s:
        lays = list(s.scalars(select(db.Layout).order_by(db.Layout.id.desc())))
        seen = set()
        for lay in lays:
            if lay.order_id in seen:
                continue
            seen.add(lay.order_id)
            o = s.get(db.Order, lay.order_id)
            if o is None or o.archived_at:
                continue
            if lay.status == "changes":
                out.append(dict(ref=o.source_ref, client=o.client.name, text="Layout changes asked by the client", url="/orders/%s/layout?step=approval" % o.source_ref))
            if lay.status in LR.LOCKED:
                continue
            ref, client = o.source_ref, o.client.name
            s.expunge(lay)
            rows = LR.rooms(lay) if lay.plan_ok else []
            far = LR.reached(lay)
            url = "/orders/%s/layout?step=" % ref
            if far >= 4:
                st = state(lay, rows)
                if st["ready"] and not st["designer"]:
                    out.append(dict(ref=ref, client=client, text="Layout to approve (designer)", url=url + "approval"))
                elif st["designer"] and not st["kushal"] and user.role == "admin":
                    out.append(dict(ref=ref, client=client, text="Layout to approve (Kushal)", url=url + "approval"))
            unver = [r for r in rows if not r.verified]
            if far >= 1 and unver and not lay.unverified_ok:
                out.append(dict(ref=ref, client=client, text="Site sizes missing: %d room%s" % (len(unver), "" if len(unver) == 1 else "s"), url=url + "rooms"))
    return out
