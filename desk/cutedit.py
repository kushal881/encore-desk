"""v5 N27 (mockup v5): the cutting layout editor of a production set.

The engines nest the boards; production can then move pieces by hand: drag a piece on its board, move it to another board,
lock the pieces that are right, and either Save (the engine makes the cutting diagrams and labels from this exact layout) or
Re-nest the rest (the engine keeps the locked pieces and nests every other piece around them). The engine checks every board
(inside the board, saw cut between pieces, grain, through cuts); a board with a problem is nested again by the engine and the
reason is shown. The desk never draws the diagrams itself: it only passes the layout to the approved engines.
"""
import json, os, datetime
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from . import db, engines, bridge
from .app import T, User, ctx, load

router = APIRouter()


def _batch(o, bid):
    with db.Session() as s:
        b = s.get(db.ProdBatch, bid)
    if b is None or b.order_id != o.id:
        raise HTTPException(404)
    return b


def plan_of(b):
    """-> dict(plan, pieces, kerf) or None when this set has no plan kept (older set, or engines without the editor)."""
    p = (b.files or {}).get("plan")
    if not p or not os.path.exists(p):
        return None
    try:
        return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return None


@router.get("/orders/{ref}/production/sets/{bid}/cutting", response_class=HTMLResponse)
def editor(request: Request, ref: str, bid: int, m: int = 0, msg: str = "", user=User):
    o = load(ref)
    b = _batch(o, bid)
    data = plan_of(b)
    mats = list((data or {}).get("plan", {}))
    m = m if 0 <= m < len(mats) else 0
    return T.TemplateResponse(request, "cutedit.html", ctx(user, o=o, tab="production", b=b, data=data, mats=mats, m=m,
                                                           mat=(data["plan"][mats[m]] if data and mats else None), msg=msg,
                                                           warnings=(b.files or {}).get("plan_warnings", []),
                                                           can=engines.has_plan_edit() and user.role != "sales"))


@router.post("/orders/{ref}/production/sets/{bid}/cutting")
def save(ref: str, bid: int, mat: str = Form(""), sheets: str = Form(""), do: str = Form("save"), m: int = Form(0), user=User):
    """do = save (this exact layout for this material) | fill (keep the locked pieces, re-nest the rest). sheets = JSON
    [[[id, x, y, l, w, turned, locked], ...], ...] for the material `mat`; the other materials keep their plan."""
    if user.role == "sales":
        raise HTTPException(403, "The cutting layout is changed by production, designers and the administrators")
    o = load(ref)
    b = _batch(o, bid)
    data = plan_of(b)
    if data is None or mat not in data.get("plan", {}):
        raise HTTPException(400, "This set has no cutting layout to change: make the set again")
    try:
        got = json.loads(sheets or "[]")
        new = [[[str(p[0]), float(p[1]), float(p[2]), float(p[3]), float(p[4]), bool(p[5])] + ([bool(p[6])] if len(p) > 6 else [False]) for p in sh] for sh in got]
    except (ValueError, TypeError, IndexError):
        raise HTTPException(400, "The layout could not be read")
    if not any(new):
        raise HTTPException(400, "No piece on the boards")
    plan = json.loads(json.dumps(data["plan"]))
    fill = do == "fill"
    if fill:                                                             # only the locked pieces; every other material as it is now
        plan[mat]["sheets"] = [[p[:6] for p in sh if p[6]] for sh in new]
        plan[mat]["sheets"] = [sh for sh in plan[mat]["sheets"] if sh] or [[]]
    else:
        plan[mat]["sheets"] = [[p[:6] for p in sh] for sh in new if sh]
    lines = {l.no: l for l in o.lines}
    revs = {}
    for no, rid in (b.revs or {}).items():
        l = lines.get(int(no))
        r = next((x for x in (l.revisions if l else []) if x.id == rid), None)
        if r is not None and not (r.engine_version == bridge.BRIDGE and not bridge.info(r).get("ai")):
            revs[r.number] = r.spec
    stamp = "%d/sets/S%d-cut-%s" % (o.id, b.no, datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    try:
        res = engines.cutting(revs, stamp, client=o.client.name, plan=plan, fill=fill)
    except RuntimeError as e:
        return RedirectResponse("/orders/%s/production/sets/%d/cutting?m=%d&msg=%s" % (ref, bid, m, str(e)[:200]), status_code=303)
    with db.Session() as s:
        bb = s.get(db.ProdBatch, bid)
        f = dict(bb.files or {})
        f.update(cutting=res["diagrams"], labels=res["labels"], labels_count=res.get("labels_count", 0), plan=res.get("plan") or f.get("plan"),
                 plan_warnings=res.get("warnings", []), plan_by=user.name)
        bb.files = f
        s.add(db.Message(order_id=o.id, who="desk", text="Cutting layout of S%d %s by %s (%s)%s" % (
            bb.no, "re-nested around the locked pieces" if fill else "changed by hand", user.name, mat,
            (": " + "; ".join(res["warnings"][:3])) if res.get("warnings") else ".")))
        s.commit()
    return RedirectResponse("/orders/%s/production/sets/%d/cutting?m=%d" % (ref, bid, m), status_code=303)
