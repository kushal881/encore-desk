"""v5 N28 (Kushal 5-Dec-2026, mockup v5 "Product library"): every product Encore sells, with photo and specifications, in one
place. Layouts are made only with these products.

- Products, codes, categories and photos are read from Odoo (product.template, saleable). Read only: Odoo is never written.
- Standard sizes and the space a product needs come from Standards (desk/standards.py), matched by the product's name with the
  same rules the layout tool uses (desk/furniture.match). Nothing is typed twice.
- A standard item with no Odoo product yet is still listed ("Not in Odoo yet"), so the library is never empty without Odoo.
- Seating is shown by photo only: it is never drawn.
Routes are kept here, apart from app.py; app.py includes this router at its end."""
import os
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from . import db, engines, furniture, standards
from .app import T, User, ctx, ODOO

router = APIRouter()

# standard key -> (library category, where it goes)
CAT = {
    "ws_linear": ("Workstations", "Open office"), "ws_l": ("Workstations", "Open office"), "training_table": ("Workstations", "Training room"),
    "reception": ("Workstations", "Reception"),
    "manager_table": ("Cabin tables", "Cabin"), "director_table": ("Cabin tables", "Director cabin"), "side_unit": ("Cabin tables", "Cabin"),
    "conference": ("Meeting", "Conference room"), "meeting_round": ("Meeting", "Meeting room"), "centre_table": ("Meeting", "Lounge / cabin"),
    "side_table": ("Meeting", "Lounge / cabin"),
    "cafe_table": ("Cafeteria", "Cafeteria"), "high_table": ("Cafeteria", "Cafeteria"), "pantry_counter": ("Cafeteria", "Pantry"),
    "sofa_l": ("Seating", "Lounge / reception"), "sofa_3": ("Seating", "Lounge / reception"), "sofa_2": ("Seating", "Lounge / reception"),
    "sofa_1": ("Seating", "Lounge / reception"), "lounge_chair": ("Seating", "Lounge / reception"), "visitor_chair": ("Seating", "Cabin"),
    "bench": ("Seating", "Waiting area"), "podium": ("Meeting", "Training room"), "ws_screen": ("Workstations", "Open office"),
    "pedestal": ("Storage", "Open office"), "overhead": ("Storage", "Open office"), "kitchen_base": ("Kitchen", "Pantry / kitchen"),
    "kitchen_wall": ("Kitchen", "Pantry / kitchen"),
}
SEATING = {"sofa_l", "sofa_3", "sofa_2", "sofa_1", "lounge_chair", "visitor_chair", "bench"}
ORDER = ["Workstations", "Cabin tables", "Meeting", "Storage", "Cafeteria", "Kitchen", "Seating", "Other"]


def _cat(key, odoo_cat=""):
    if key in CAT:
        return CAT[key]
    if furniture.KIND.get(key) == "storage":
        return ("Storage", "Any room")
    last = (odoo_cat or "").split("/")[-1].strip()
    return (last or "Other", "—")


def _val(key):
    try:
        return standards.value(key)
    except KeyError:
        return None


def space(key):
    """The space a product needs around it, in words, from the clearances on the Standards page."""
    kind = furniture.KIND.get(key, "")
    if key in SEATING:
        p = _val("seating_path")
        return ("%s walking path round the group" % p if p else "") + (" · " if p else "") + "photo only (seating is never drawn)"
    if key == "centre_table":
        v = _val("sofa_centre_table")
        return "%s from the sofa" % v if v else ""
    if kind == "desk":
        v, b = _val("chair_zone"), _val("back_to_back")
        return "%s behind the user to a wall, %s back to back" % (v, b) if v and b else ""
    if kind in ("conference", "round"):
        v = _val("conference_wall")
        return "%s from the table edge to the wall" % v if v else ""
    if kind in ("storage", "under"):
        v = _val("storage_front")
        return "%s clear in front" % v if v else ""
    return ""


def sizes(key):
    """Standard sizes as 'L x D x H' text from Standards, '' when the product has no standard row."""
    if not key:
        return ""
    with db.Session() as s:
        standards.seed(s); s.commit()
        x = s.scalar(select(db.Standard).where(db.Standard.key == key))
        if x is None:
            return ""
        parts = [p for p in (x.l, x.d, x.h) if p]
        return " x ".join(parts) + ((" · " + x.note) if x.note else "")


def entries():
    """Every library entry: Odoo products, then standard items no Odoo product covers. -> [dict]"""
    out, covered = [], set()
    with db.Session() as s:
        for p in s.scalars(select(db.LibraryProduct).where(db.LibraryProduct.active.is_(True)).order_by(db.LibraryProduct.name)):
            cat, area = _cat(p.std_key, p.category)
            covered.add(p.std_key)
            out.append(dict(id="p%d" % p.id, name=p.name, code=p.code, cat=cat, area=area, key=p.std_key, odoo=True,
                            photo="/library/p%d/photo" % p.id, has_photo=p.photo != "none", description=p.description))
    for key, item in standards.items("size"):
        if key in covered:
            continue
        cat, area = _cat(key)
        out.append(dict(id="s" + key, name=item, code="", cat=cat, area=area, key=key, odoo=False, photo="", has_photo=False, description=""))
    for e in out:
        e["sizes"] = sizes(e["key"])
    return out


def sync():
    """Reads the saleable products from Odoo into the library. -> number read. Products gone from Odoo are hidden, never deleted."""
    rows = ODOO.library()
    seen = set()
    with db.Session() as s:
        have = {p.odoo_id: p for p in s.scalars(select(db.LibraryProduct))}
        for r in rows:
            p = have.get(r["id"]) or db.LibraryProduct(odoo_id=r["id"])
            p.name, p.code, p.category, p.description = r["name"], r["code"], r["category"], r["description"]
            p.std_key = furniture.match(r["name"]) or furniture.match(r["category"].split("/")[-1])
            p.active, p.synced_at = True, db.now()
            if p.id is None:
                s.add(p)
            seen.add(r["id"])
        for oid, p in have.items():
            if oid not in seen:
                p.active = False
        s.commit()
    return len(rows)


@router.get("/library", response_class=HTMLResponse)
def library(request: Request, q: str = "", c: str = "All", user=User):
    if ODOO.configured:
        with db.Session() as s:
            empty = s.scalar(select(db.LibraryProduct.id).limit(1)) is None
        if empty:
            try:
                sync()
            except Exception:
                pass                                                         # Odoo down: the standard items still show
    allx = entries()
    cats = [x for x in ORDER if any(e["cat"] == x for e in allx)] + sorted({e["cat"] for e in allx} - set(ORDER))
    counts = {x: sum(1 for e in allx if e["cat"] == x) for x in cats}
    w = q.strip().lower()
    rows = [e for e in allx if (c == "All" or e["cat"] == c) and (not w or w in (e["name"] + " " + e["code"] + " " + e["area"] + " " + e["cat"]).lower())]
    return T.TemplateResponse(request, "library.html", ctx(user, nav="library", rows=rows, cats=cats, counts=counts, total=len(allx), q=q, c=c,
                                                           odoo_on=ODOO.configured))


@router.post("/library/sync")
def library_sync(user=User):
    if not ODOO.configured:
        return RedirectResponse("/library", status_code=303)
    try:
        n = sync()
    except Exception:
        return RedirectResponse("/library?msg=odoo", status_code=303)
    return RedirectResponse("/library?msg=%d" % n, status_code=303)


@router.get("/library/{eid}", response_class=HTMLResponse)
def library_item(request: Request, eid: str, user=User):
    e = next((x for x in entries() if x["id"] == eid), None)
    if e is None:
        raise HTTPException(404)
    e["space"] = space(e["key"])
    return T.TemplateResponse(request, "library_item.html", ctx(user, nav="library", e=e, seating=e["key"] in SEATING))


@router.get("/library/p{pid}/photo")
def library_photo(pid: int, user=User):
    """The product's photo from Odoo, kept on the desk after the first look."""
    with db.Session() as s:
        p = s.get(db.LibraryProduct, pid)
        if p is None:
            raise HTTPException(404)
        if p.photo and p.photo != "none" and os.path.exists(p.photo):
            return FileResponse(p.photo)
        if p.photo == "none" or not ODOO.configured:
            raise HTTPException(404)
        try:
            data = ODOO.library_image(p.odoo_id)
        except Exception:
            raise HTTPException(404)
        if not data:
            p.photo = "none"; s.commit()
            raise HTTPException(404)
        d = os.path.join(engines.FILES, "library"); os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "%d.jpg" % p.id)
        with open(path, "wb") as f:
            f.write(data)
        p.photo = path; s.commit()
        return FileResponse(path)
