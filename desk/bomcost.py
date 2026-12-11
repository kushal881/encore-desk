"""v6 N9 part 3 (desk #299, Kushal 11-Dec-2026): the factory cost of one drawn product from its engine BOM x the rates.

Rules only, no AI. Every amount says how it was counted. Anything the rules have no rate for (or whose rate is not set)
is listed as open (never skipped, never guessed): a costing with anything open cannot be approved (Kushal 1-Dec-2026).
All figures come from the Rates master; none are written here.

- Boards (prelaminated particle board): rate per sq ft pro rata to thickness from the 18 mm rate. Each part is charged
  as a strip of the 2400 x 1800 board with the grain kept (length along the board length): length = 2400 / parts that
  fit in 2400, width = 1800 / parts that fit in 1800; each side then rounded up to the next 0.5 ft. A storage's 18 mm
  carcass is charged in whole boards for the line quantity; boards under 18 mm and drawer boxes with the part-board factor.
- Making per sq ft of board charged; edge band by the metre; metal frame by weight from the pipe lengths (wall 1.2 mm)
  x the all-in rate per kg (the frame's plates, bolts, screws, powder coating and adjustors are inside that rate);
  hardware and screens by count."""
import math, re
from . import rates

BOARD_L, BOARD_W = 2400, 1800
FT = 304.8
WALL = 1.2
STEEL = 7.85e-3                       # kg per mm2 per m
CARCASS = re.compile(r"side panel|back panel|divider|\bdiv\b|bottom|shelf|skirting", re.I)
DRAWER_BOX = re.compile(r"drawer box", re.I)
IN_METAL = re.compile(r"powder coating|insert nut|bolt m6|nut m6|ms sheet|frame to table top|welded into the upright|end cap|u connector", re.I)


def half_ft(mm):
    """mm -> feet, rounded up to the next 0.5 ft (1200 -> 4, 600 -> 2, 1500 -> 5)."""
    return math.ceil(round(mm / FT * 2, 3) - 0.02) / 2 if mm > 0 else 0


def strip(L, W):
    """The board a part is charged for (grain kept): -> (length mm, width mm)."""
    Lc = BOARD_L / math.floor(BOARD_L / L) if 0 < L <= BOARD_L else L
    Wc = BOARD_W / math.floor(BOARD_W / W) if 0 < W <= BOARD_W else W
    return Lc, Wc


def strip_sqft(L, W):
    a, b = strip(L, W)
    return half_ft(a) * half_ft(b)


def pipe_kg_per_m(a, b, t=WALL):
    return (a * b - (a - 2 * t) * (b - 2 * t)) * STEEL


def _num(v, b5="Adjustable"):
    """A BOM quantity: a number, or the engine's =IF($B$5="Adjustable",n,0) for shelf pins and fixed-shelf fittings."""
    if isinstance(v, (int, float)):
        return float(v)
    m = re.match(r'=IF\(\$B\$5="(\w+)",([\d.]+),0\)', str(v or ""))
    if m:
        return float(m.group(2)) if m.group(1).lower() == str(b5 or "").lower() else 0.0
    return None


def read(path, sheet_prefix=None):
    """The product sheet of an engine BOM workbook. -> dict(name, qty, shelves, cut=[...], buy=[...])."""
    from openpyxl import load_workbook
    wb = load_workbook(path)
    sheets = [w for w in wb.worksheets if w.title not in ("Start Here", "Summary", "Buying Rules") and not w.title.startswith("Kit")]
    if sheet_prefix:
        sheets = [w for w in sheets if w.title.startswith(sheet_prefix)] or sheets
    if not sheets:
        raise ValueError("The bill of material has no product sheet")
    ws = sheets[0]
    out, sec = dict(name=ws.title, qty=1, shelves="Adjustable", cut=[], buy=[]), ""
    for row in ws.iter_rows(values_only=True):
        a = row[0] if row else None
        if isinstance(a, str) and a.startswith("Quantity of this product"):
            out["qty"] = row[1] if isinstance(row[1], (int, float)) else 1
        elif isinstance(a, str) and a.startswith("Shelves are"):
            out["shelves"] = row[1] or "Adjustable"
        elif isinstance(a, str) and a.startswith("1. CUT LIST"):
            sec = "cut"
        elif isinstance(a, str) and a.startswith("2. WHAT TO BUY"):
            sec = "buy"
        elif not a or a in ("Part", "Item") or len(row) < 5 or str(a).startswith("Yellow ="):
            continue
        elif sec == "cut" and isinstance(row[4], (int, float)):
            g = lambda v: float(v) if isinstance(v, (int, float)) else 0.0
            out["cut"].append(dict(part=a, made=str(row[1] or ""), L=g(row[2]), W=g(row[3]), n=float(row[4]),
                                   b2=g(row[6]) if len(row) > 6 else 0.0, b08=g(row[7]) if len(row) > 7 else 0.0))
        elif sec == "buy":
            out["buy"].append(dict(item=str(a), sold=str(row[1] or ""), need=row[2], unit=str(row[3] or "")))
    return out


def _hardware(item, n, r):
    """-> (rate key, amount, how) or (None, 0, reason) when there is no rate."""
    t = item.lower()
    if IN_METAL.search(t):
        return "metal_kg", 0.0, "in the metal frame rate per kg"
    if t.startswith("screw"):
        return "screw_pc", n * r["screw_pc"], "%g x Rs %g" % (n, r["screw_pc"])
    if "hinge" in t:
        return "hinge_pair", n * r["hinge_pair"], "%g pair x Rs %g" % (n, r["hinge_pair"])
    if "drawer channel" in t:
        return "channel_pair", n * r["channel_pair"], "%g pair x Rs %g" % (n, r["channel_pair"])
    if "lock" in t:
        return "lock_pc", n * r["lock_pc"], "%g x Rs %g" % (n, r["lock_pc"])
    if "handle" in t and ("edge pull" in t or "handle," in t):
        return "handle_pc", n * r["handle_pc"], "%g x Rs %g" % (n, r["handle_pc"])
    if "levell" in t:
        return "leveller_pc", n * r["leveller_pc"], "%g x Rs %g" % (n, r["leveller_pc"])
    if "minifix" in t:
        return "minifix_pc", n * r["minifix_pc"], "%g x Rs %g" % (n, r["minifix_pc"])
    if "dowel" in t:
        return "dowel_pc", n * r["dowel_pc"], "%g x Rs %g" % (n, r["dowel_pc"])
    if "l patti" in t:
        return "lpatti_pc", n * r["lpatti_pc"], "%g x Rs %g" % (n, r["lpatti_pc"])
    if "grommet" in t:
        return "grommet", n * r["grommet"], "%g x Rs %g" % (n, r["grommet"])
    if "screen bracket" in t:
        return "bracket_set", n * r["bracket_set"] / 2, "%g brackets = %g set x Rs %g" % (n, n / 2, r["bracket_set"])
    if t.startswith("raceway"):
        m = re.search(r"(\d+)\s*x", t)
        if not m:
            return None, 0.0, "Raceway length not given"
        runs = math.ceil(float(m.group(1)) / 300 - 1e-9)
        return "raceway_300", n * runs * r["raceway_300"], "%g x %s mm = %d x 300 mm x Rs %g" % (n, m.group(1), runs, r["raceway_300"])
    if "screen" in t:
        m = re.search(r"(\d+)\s*x\s*(\d+)", t)
        key = "screen_magglass_sqft" if "magnetic glass" in t else "screen_glass_sqft" if "glass" in t else \
              "screen_al_sqft" if re.search(r"\bal\b|alumin", t) else "screen_pinup_sqft" if "pin-up" in t or "pinup" in t else None
        if not m or not key:
            return None, 0.0, "Screen type or size not clear"
        up = lambda mm: half_ft(math.ceil(float(mm) / 150 - 1e-9) * 150)
        sq = up(m.group(1)) * up(m.group(2))
        return key, n * sq * r[key], "%g x %g sq ft x Rs %g" % (n, sq, r[key])
    if "shoe buffer" in t:
        return "shoe_buffer_pc", n * r["shoe_buffer_pc"], "%g x Rs %g" % (n, r["shoe_buffer_pc"])
    if "shelf pin" in t:
        return "shelf_pin_pc", n * r["shelf_pin_pc"], "%g x Rs %g" % (n, r["shelf_pin_pc"])
    return None, 0.0, "No rate for: %s" % item


BOARD = re.compile(r"^(PLPB|HDHMR|MDF|PLY)\s+([\d.]+)\s*mm(?:\s*-\s*(.*))?$", re.I)
PIPE = re.compile(r"^MS pipe\s+([\d.]+)\s*x\s*([\d.]+)\s*mm", re.I)


def cost(bom, qty=None, r=None):
    """Factory cost of ONE piece of the product, for a line of qty pieces (whole boards are shared over the line).
    bom = read(path). -> dict(each, lines=[dict(group, item, how, amount)], opens=[...], estimates=[...], sqft)."""
    r = r or rates.table()
    qty = max(1, int(qty or bom.get("qty") or 1))
    est = {k for g, k, n, u, e in rates.KUSHAL if e}
    lines, opens, used = [], [], set()
    unset = {k for k in rates.NAMES if not r.get(k)}
    boards = {}                                   # (material, t, finish) -> parts
    pipes = {}                                    # (a, b) -> mm per piece
    b2 = b08 = 0.0
    for c in bom["cut"]:
        b2 += c["b2"] * c["n"]
        b08 += c["b08"] * c["n"]
        m, p = BOARD.match(c["made"].strip()), PIPE.match(c["made"].strip())
        if p:
            a_, b_ = float(p.group(1)), float(p.group(2))
            if max(a_, b_) > 100:
                opens.append("%s: %s is not a pipe size the rules know" % (c["part"], c["made"]))
                continue
            pipes[(a_, b_)] = pipes.get((a_, b_), 0) + c["L"] * c["n"]
        elif m:
            boards.setdefault((m.group(1).upper(), float(m.group(2)), (m.group(3) or "").strip()), []).append(c)
        else:
            opens.append("%s: no rate for %s" % (c["part"], c["made"] or "its material"))
    storage = any(CARCASS.search(c["part"]) for c in bom["cut"])
    sqft_total = 0.0
    for (mat, t, finish), parts in boards.items():
        name = "%s %g mm%s" % (mat, t, " - " + finish if finish else "")
        f = finish.upper()
        why = ("no rate for %s yet" % mat) if mat != "PLPB" else \
              "built-up shape, no rate" if t <= 0 or t > 100 else \
              "choose veneer or laminate" if "VENEER" in f and "LAMINATE" in f else \
              "no veneer rate yet" if "VENEER" in f else \
              "no rate for %s" % finish.lower() if re.search(r"STONE|FABRIC|LEATHER", f) else ""
        if why:
            opens.append("%s (%s): %s" % (name, ", ".join(sorted({p["part"] for p in parts}))[:80], why))
            continue
        rate = rates.board_rate(t, r)
        whole = [p for p in parts if t == 18 and storage and not DRAWER_BOX.search(p["part"]) and CARCASS.search(p["part"])]
        rest = [p for p in parts if p not in whole]
        if whole:
            sq = sum(strip_sqft(p["L"], p["W"]) * p["n"] for p in whole)
            per = r["storage_board_sqft"] or sq * qty or 1          # not set: charged as the parts (and listed as open)
            boards_n = math.ceil(sq * qty / per - 1e-9)
            charged = boards_n * per / qty
            lines.append(dict(group="Boards", item=name + ", storage carcass",
                              how="%g sq ft of parts; %d whole board%s of %g sq ft for %d piece%s = %g sq ft each x Rs %.2f"
                                  % (sq, boards_n, "s" if boards_n > 1 else "", per, qty, "s" if qty > 1 else "", round(charged, 2), rate),
                              amount=charged * rate, sqft=charged))
            sqft_total += charged
        if rest:
            part = [p for p in rest if t < 18 or DRAWER_BOX.search(p["part"])]
            plain = [p for p in rest if p not in part]
            pf = r["part_board_factor"] or 1
            for grp, fac, label in ((plain, 1, ""), (part, pf, " (from part boards x %g)" % pf)):
                if not grp:
                    continue
                sq = sum(strip_sqft(p["L"], p["W"]) * p["n"] for p in grp) * fac
                lines.append(dict(group="Boards", item=name + label,
                                  how="; ".join("%s %gx%g -> %gx%g ft x %g" % (p["part"], p["L"], p["W"], *[half_ft(v) for v in strip(p["L"], p["W"])], p["n"]) for p in grp[:6])
                                      + ("; ..." if len(grp) > 6 else "") + " = %g sq ft x Rs %.2f" % (round(sq, 2), rate),
                                  amount=sq * rate, sqft=sq))
                sqft_total += sq
    if sqft_total:
        lines.append(dict(group="Making", item="Manufacturing, panel line", how="%g sq ft x Rs %g" % (round(sqft_total, 2), r["making_sqft"]),
                          amount=sqft_total * r["making_sqft"]))
    if b2:
        lines.append(dict(group="Edge band", item="Edge band 2 mm", how="%.2f m x Rs %g" % (b2 / 1000, r["eb2_m"]), amount=b2 / 1000 * r["eb2_m"]))
    if b08:
        lines.append(dict(group="Edge band", item="Edge band 0.8 mm", how="%.2f m x Rs %g" % (b08 / 1000, r["eb08_m"]), amount=b08 / 1000 * r["eb08_m"]))
    if pipes:
        kg = sum(mm / 1000 * pipe_kg_per_m(a, b) for (a, b), mm in pipes.items())
        lines.append(dict(group="Metal", item="Metal frame, all in",
                          how="; ".join("%gx%g pipe %.2f m" % (a, b, mm / 1000) for (a, b), mm in pipes.items()) + " = %.2f kg x Rs %g" % (kg, r["metal_kg"]),
                          amount=kg * r["metal_kg"]))
    for b in bom["buy"]:
        t = b["item"]
        if BOARD.match(t.split(" - ")[0].strip() + " ") or BOARD.match(t) or PIPE.match(t) or t.lower().startswith("pvc edge band"):
            continue                                                  # counted from the cut list
        if IN_METAL.search(t):
            continue                                                  # inside the metal frame rate per kg
        n = _num(b["need"], bom.get("shelves"))
        if n is None:
            opens.append("%s: quantity not readable" % t)
            continue
        if n == 0:
            continue
        key, amt, how = _hardware(t, n, r)
        if key is None:
            opens.append(how)
            continue
        if key == "metal_kg":
            continue
        used.add(key)
        lines.append(dict(group="Screens" if key.startswith(("screen", "bracket")) else "Hardware", item=t, how=how, amount=amt))
    need = set(used)
    if any(x["group"] == "Boards" for x in lines):
        need |= {"board_sqft", "making_sqft"}
    if any(x["group"] == "Boards" and "storage carcass" in x["item"] for x in lines):
        need.add("storage_board_sqft")
    if any(x["group"] == "Boards" and "part boards" in x["item"] for x in lines):
        need.add("part_board_factor")
    if b2:
        need.add("eb2_m")
    if b08:
        need.add("eb08_m")
    if pipes:
        need.add("metal_kg")
    for k in sorted(need & unset):
        opens.append("Rate not set: %s" % rates.NAMES[k])
    each = sum(x["amount"] for x in lines)
    for x in lines:
        x["amount"] = round(x["amount"], 2)
    return dict(each=round(each), lines=lines, opens=opens, estimates=sorted(k for k in used if k in est), sqft=round(sqft_total, 2), qty=qty)
