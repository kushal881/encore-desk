"""Kushal's layout rules of 06-Dec-2026, answered one by one, and layout and quotation kept in step at any stage.
Covers: a seat shut in a pocket (no 900 route to a door), a dead-end passage over 6 m, two ways out over 50 people, power
points (none on the plan / too far / near), mid-height storage in front of a window (low storage may sit under one), the
ceiling (not given / too low / fine), delivery (only a warning), the wheelchair route only when the client asks; quotation
products into the brief, layout products into the drawings, "Make product drawings" at any stage, and the Send page only
warning. Old data: a layout made before (no site facts, no power points on its plan). Needs no engines."""
import os, sys, tempfile
from types import SimpleNamespace as NS
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD", "ANTHROPIC_API_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, layout, layoutrooms as LR, layoutfurn as LF, layoutcheck as LC, layoutsync as LS, furniture as F
from tests import planfixture

R = "Q-2026-10-444"
A = "/orders/" + R
c = TestClient(app)
TMP = tempfile.mkdtemp()


def room(w, l, doors, power=None, windows=None):
    plan = dict(rooms=[dict(id=1, name="HALL", poly=[[0, 0], [w, 0], [w, l], [0, l]])], doors=[dict(at=d) for d in doors], columns=[],
                power=power or [], windows=windows or [])
    return plan, NS(id=1, room=1, name="HALL", site_w=None, site_l=None)


def it(i, kind, x, y, L, D, rot=0, H=750, key="ws_linear", name="Linear workstation"):
    return NS(id=i, kind=kind, x=x, y=y, L=L, D=D, H=H, rot=rot, placed=True, std_key=key, name=name, room_id=1)


def fv(items):
    return dict(stale=False, asks=[], unplaced=[], flags=[], blocked=[], clash={}, by_room={1: items})


def by_rule(rows, words):
    return next(r for r in rows if words in r["rule"])


def test_movement_rules():
    c.post("/login/dev/1")
    clear = F.clearances()
    assert clear["chair_zone"] == 1000 and clear["back_to_back"] == 1500 and clear["storage_front"] == 600
    # a seat shut in a pocket: desk at the wall, storage on two sides
    plan, r = room(6000, 4000, [[3000, 0]])
    pocket = [it(1, "desk", 0, 0, 1200, 600), it(2, "storage", 1200, 0, 400, 1600, key="storage_mid"), it(3, "storage", 0, 1600, 1600, 400, key="storage_mid")]
    m = LC.movement(plan, r, pocket, clear)
    assert m["unreached"] == [1]
    assert LC.movement(plan, r, [it(1, "desk", 0, 3400, 1200, 600, rot=180)], clear)["unreached"] == []
    # a dead end: a 1000 wide corridor 9 m long with its door at one end; 4 m is fine
    plan9, r9 = room(1000, 9000, [[500, 0]])
    assert LC.movement(plan9, r9, [it(1, "desk", 0, 8400, 1000, 600, rot=180)], clear)["dead_end"] > 6000
    plan4, r4 = room(1000, 4000, [[500, 0]])
    assert LC.movement(plan4, r4, [it(1, "desk", 0, 3400, 1000, 600, rot=180)], clear)["dead_end"] <= 6000
    # two ways out over 50 people
    big, rb = room(30000, 20000, [[15000, 0]])
    desks = [it(i, "desk", 2000 + (i % 15) * 1200, 1500 + (i // 15) * 3000, 1200, 600) for i in range(60)]
    lay = NS(plan=big, site={})
    rows = LC.rows(lay, [rb], fv(desks))
    assert by_rule(rows, "Two ways out")["st"] == "bad"
    big["doors"].append(dict(at=[15000, 20000]))
    assert by_rule(LC.rows(lay, [rb], fv(desks)), "Two ways out")["st"] == "ok"


def test_site_rules():
    clear = F.clearances()
    plan, r = room(8000, 6000, [[4000, 0]], windows=[dict(a=[0, 3000], b=[0, 5000])])
    desk = it(1, "desk", 3000, 2000, 1200, 600)
    full = it(2, "storage", 7600, 1000, 1200, 400, rot=90, H=2400, key="storage_full", name="Full height storage")
    mid = it(3, "storage", 0, 3200, 1200, 400, rot=90, H=1200, key="storage_mid", name="Mid height storage")
    low = it(4, "storage", 0, 3200, 1200, 400, rot=90, H=750, key="storage_low", name="Low storage")
    lay = NS(plan=plan, site={})                                          # old layout: no site facts, no power points
    rows = LC.rows(lay, [r], fv([desk, full, mid]))
    assert by_rule(rows, "floor power")["st"] == "ask" and "no power points" in by_rule(rows, "floor power")["fix"]
    assert by_rule(rows, "not in front of a window")["st"] == "bad"
    assert by_rule(rows, "Full-height storage")["st"] == "ask"
    assert by_rule(rows, "Biggest part")["st"] == "ask"
    assert not any("Wheelchair" in x["rule"] for x in rows)                # only when the client asks
    assert by_rule(LC.rows(lay, [r], fv([desk, low])), "not in front of a window")["st"] == "ok"      # low storage under a window
    plan["power"] = [[8000, 6000]]
    assert by_rule(LC.rows(lay, [r], fv([desk])), "floor power")["st"] == "ask"                       # too far: confirm
    plan["power"] = [[3600, 1500]]
    assert by_rule(LC.rows(lay, [r], fv([desk])), "floor power")["st"] == "ok"
    lay.site = dict(ceiling=2450, lift_w=900, lift_d=900, lift_h=2000, door_w=500, wheelchair=True)
    rows = LC.rows(lay, [r], fv([desk, full]))
    assert by_rule(rows, "Full-height storage")["st"] == "bad"                                       # 2400 + 100 > 2450
    assert by_rule(rows, "Biggest part")["st"] == "ask"                                              # a warning, never a stop
    assert by_rule(rows, "Wheelchair")["st"] in ("ok", "bad")
    lay.site = dict(ceiling=2600, lift_w=1400, lift_d=2000, lift_h=2200, door_w=900)
    rows = LC.rows(lay, [r], fv([desk, full]))
    assert by_rule(rows, "Full-height storage")["st"] == "ok" and by_rule(rows, "Biggest part")["st"] == "ok"


def lay():
    with db.Session() as s:
        return layout.current(s.query(db.Order).filter_by(source_ref=R).one().id)


def post(path, **data):
    return c.post(A + "/layout" + path, data=data, follow_redirects=False)


def test_layout_and_quotation_in_step():
    c.post("/logout"); c.post("/login/dev/1"); c.get(A)
    p = os.path.join(TMP, "plan.dxf"); planfixture.make(p)
    c.post(A + "/layout/plan", files={"file": ("plan.dxf", open(p, "rb").read(), "application/octet-stream")})
    post("/plan-ok"); post("/rooms-ok")
    rs = {r.name: r for r in LR.rooms(lay())}
    from desk.app import load
    o = load(R)
    cmp0 = LS.compare(o, lay())
    assert {l.no for l, _ in cmp0["q_missing"]} == {1, 3}                    # the workstation and the pedestal; storage is asked, not guessed
    h = c.get(A + "/layout?step=brief").text
    assert 'id="lsync"' in h and "2 quotation products not on the layout" in h and "Make product drawings" in h
    assert post("/from-quote", room=str(rs["WORK HALL"].id)).status_code == 303
    hall = {r.name: r for r in LR.rooms(lay())}["WORK HALL"]
    assert any(b.get("std") == "ws_linear" for b in hall.brief) and any(b.get("std") == "pedestal" for b in hall.brief)
    assert LS.compare(load(R), lay())["q_missing"] == []
    # a layout product that is not in the quotation goes to the drawings, marked as not in the quotation
    post("/room/%d/brief" % rs["MD CABIN"].id, text="1 director table")
    post("/brief-ok"); post("/suggest")
    g = LS.compare(load(R), lay())["l_missing"]
    assert [x["key"] for x in g] == ["director_table"]
    n0 = len(load(R).lines)
    assert post("/to-products").headers["location"] == A + "/products"
    o = load(R)
    new = [l for l in o.lines if l.name.startswith("Director table")]
    assert len(o.lines) == n0 + 1 and new and new[0].qty == 1 and "MD CABIN" in new[0].description
    with db.Session() as s:
        assert s.query(db.AddedLine).filter_by(no=new[0].no).count() == 1
    assert LS.compare(load(R), lay())["l_missing"] == [] and "In step" in c.get(A + "/layout").text
    # the Send page only warns
    s = c.get(A + "/issue").text
    assert "You can still send." in s


def test_the_14_rules():
    """Kushal 06-Dec-2026 (2): Claude's 14 suggestions, taken as proposed."""
    c.post("/logout"); c.post("/login/dev/1")
    clear = F.clearances()
    plan, r = room(9000, 6000, [[4500, 0]], windows=[dict(a=[2000, 6000], b=[5000, 6000])])
    desk = it(1, "desk", 2000, 3000, 1200, 600, rot=180)                      # chairs south, user faces north: window in front
    side = it(2, "desk", 7800, 2000, 1200, 600, rot=90)                       # user faces west: windows at the side
    plan["bbox"] = [0, 0, 9000, 6000]
    lay = NS(plan=plan, site={})
    rows = LC.rows(lay, [r], fv([desk, side]))
    assert by_rule(rows, "Windows at the users' side")["st"] == "ask" and "1 workstation face" in by_rule(rows, "Windows at the users' side")["fix"]
    assert by_rule(rows, "electrical panels")["st"] == "ask"                    # none on the plan (old layout): confirm
    plan["panels"] = [[2600, 2400]]
    assert by_rule(LC.rows(lay, [r], fv([desk])), "electrical panels")["st"] == "bad"
    plan["panels"] = [[8900, 5900]]
    assert by_rule(LC.rows(lay, [r], fv([desk])), "electrical panels")["st"] == "ok"
    assert by_rule(rows, "Furthest seat")["st"] == "ok" and by_rule(rows, "Room under every workstation")["st"] == "ok"
    assert by_rule(rows, "At most 2 workstation sizes")["st"] == "ok"
    three = [desk, it(3, "desk", 2000, 1000, 1350, 600), it(4, "desk", 5000, 1000, 1500, 750)]
    assert by_rule(LC.rows(lay, [r], fv(three)), "At most 2 workstation sizes")["st"] == "ask"
    # legs on floor boxes
    plan["power"] = [[2050, 3300]]
    assert by_rule(LC.rows(lay, [r], fv([desk])), "legs not on floor boxes")["st"] == "bad"
    plan["power"] = [[2600, 3300]]
    assert by_rule(LC.rows(lay, [r], fv([desk])), "legs not on floor boxes")["st"] == "ok"
    plan["trenches"] = [dict(a=[3200, 2000], b=[3200, 5000])]                  # a floor trench under the desk's right leg
    assert by_rule(LC.rows(lay, [r], fv([desk])), "legs not on floor boxes")["st"] == "bad"
    plan["trenches"] = []
    # tall storage: free-standing / at the wall
    loose = it(5, "storage", 4000, 2000, 1200, 400, H=2400, key="storage_full", name="Full height storage")
    wall = it(6, "storage", 4000, 0, 1200, 400, H=2400, key="storage_full", name="Full height storage")
    assert by_rule(LC.rows(lay, [r], fv([loose])), "Tall storage fixed")["st"] == "bad"
    assert by_rule(LC.rows(lay, [r], fv([wall])), "Tall storage fixed")["st"] == "ok"
    # overhead storage over the floor
    oh = it(7, "storage", 6000, 4000, 1000, 350, H=600, key="overhead", name="Overhead storage")
    assert by_rule(LC.rows(lay, [r], fv([desk, oh])), "Nothing hangs over a passage")["st"] == "bad"
    # cabins: back to the door
    cab = it(8, "desk", 4000, 2000, 1800, 900, rot=180, key="director_table", name="Director table")   # faces north, door south
    assert by_rule(LC.rows(lay, [r], fv([cab])), "Cabins: the manager faces the door")["st"] == "ask"
    cab.rot = 0
    assert by_rule(LC.rows(lay, [r], fv([cab])), "Cabins: the manager faces the door")["st"] == "ok"
    # crowded open office
    small, rs = room(4000, 3000, [[2000, 0]])
    tight = [it(10 + k, "desk", (k % 3) * 1200, (k // 3) * 1500, 1200, 600) for k in range(6)]
    assert by_rule(LC.rows(NS(plan=small, site={}), [rs], fv(tight)), "sq ft per seat")["st"] == "ask"
    # growth only when asked
    assert not any("more seats" in x["rule"] for x in rows)
    lay.site = dict(growth=10)
    g = by_rule(LC.rows(lay, [r], fv([desk, side])), "more seats")
    assert g["st"] == "ok" and "Space for" in g["fix"]
    with db.Session() as s:
        keys = {x.key for x in s.query(db.Standard).filter_by(kind="rule")}
    assert {"rule_travel", "rule_panels", "rule_tall_fixed", "rule_growth", "rule_ws_sizes"} <= keys



def test_exit_distance_future_seats_and_the_sheet():
    """The furthest seat's walk to an outside door across the whole floor (30 m, 45 m with sprinklers); a plan with no outside
    door asks; room for more seats drawn dotted; tall storage marked FIX on the layout sheet."""
    clear = F.clearances()
    # a 52 m long hall, outside door at one end; seats at the far end
    plan, r = room(52000, 4000, [[500, 0]])
    plan["bbox"] = [0, 0, 52000, 4000]; plan["walls"] = []
    far = it(1, "desk", 50000, 3400, 1200, 600, rot=180)
    near = it(2, "desk", 2000, 3400, 1200, 600, rot=180)
    lay = NS(plan=plan, site={})
    row = by_rule(LC.rows(lay, [r], fv([far, near])), "Furthest seat to an outside door")
    assert row["st"] == "bad" and "1 seat farther" in row["fix"]
    lay.site = dict(sprinklers=True)
    row = by_rule(LC.rows(lay, [r], fv([far, near])), "Furthest seat to an outside door")
    assert row["st"] == "bad" and "(sprinklers)" in row["rule"]                 # about 51 m: still over 45
    plan["doors"].append(dict(at=[51500, 0]))
    assert by_rule(LC.rows(lay, [r], fv([far, near])), "Furthest seat to an outside door")["st"] == "ok"
    # a wall across the hall with a doorway: the walk goes through the doorway
    walled, rw = room(20000, 6000, [[500, 0]])
    walled["bbox"] = [0, 0, 20000, 6000]
    walled["walls"] = [dict(a=[10000, 0], b=[10000, 3500], kind="wall"), dict(a=[10000, 4500], b=[10000, 6000], kind="wall")]
    walled["doors"].append(dict(at=[10000, 4000]))                           # an inside doorway, not an outside door
    ft, ids = LC.floor_travel(walled, [it(1, "desk", 18000, 0, 1200, 600)], clear, 30000)
    assert ft and ft > 18 and ids == []                                        # round the wall, through the doorway
    # no outside door: measured to the room's door, asked
    inner, ri = room(8000, 6000, [[4000, 3000]])
    inner["bbox"] = [-5000, -5000, 13000, 11000]
    assert by_rule(LC.rows(NS(plan=inner, site={}), [ri], fv([it(1, "desk", 0, 0, 1200, 600)])), "Furthest seat to an outside door")["st"] == "ask"
    # future seats: dotted outlines counted
    big, rb = room(12000, 8000, [[6000, 0]])
    desks = [it(i, "desk", 1000 + i * 1200, 0, 1200, 600) for i in range(6)]
    for d in desks:
        d.room_id = 1
    fut, need = LC.future_seats(NS(plan=big, site=dict(growth=10)), [rb], desks, clear)
    assert need == 1 and len(fut) == 1
    assert LC.future_seats(NS(plan=big, site={}), [rb], desks, clear) == ([], 0)


def test_layout_sheet_marks_fix_and_future():
    c.post("/logout"); c.post("/login/dev/1")
    from desk import layoutout, layoutapprove as LA
    import pymupdf
    l = lay()
    with db.Session() as s:
        x = s.get(db.Layout, l.id); x.site = dict(growth=10); s.commit()
        rid = s.query(db.LayoutRoom).filter_by(layout_id=l.id).first().id
        s.add(db.LayoutItem(layout_id=l.id, room_id=rid, line=99, n=1, std_key="storage_full", kind="storage", name="Full height storage", L=900, D=400, H=2400,
                            x=100, y=100, rot=0, placed=True)); s.commit()
    from desk.app import load
    path = LA._out(load(R), lay(), "pdf")
    t = pymupdf.open(path)[0].get_text()
    assert "FIX" in t and "fixed to the wall or back to back" in t and "room for 10% more seats" in t
    dx = LA._out(load(R), lay(), "dxf")
    assert "FIX TO WALL" in open(dx, errors="ignore").read()
