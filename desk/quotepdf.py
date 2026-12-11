"""v6 N10 (desk #266): the client quotation PDF in Encore's standard format (sample Q-2026-11-508 Sudeva NGO), ported from
"Encore quotation - make_quotation.py" (Kushal 30-Nov-2026): header, QUOTATION bar, company / GSTIN block, client,
invoice and shipping addresses, item table with pictures, GST (CGST + SGST inside Haryana, else IGST), standard terms,
bank details. Added for the desk: "Not in our scope" lines and the client's terms we except.
Banner, icons and fonts are copies of the template assets (Encore Drawings\\templates)."""
import os
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Table, TableStyle, Spacer, Image, KeepTogether, ListFlowable, ListItem
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib import colors
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "quotation")
A = lambda f: os.path.join(HERE, f)
LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "encore-logo.png")
_fonts = False


def _register():
    global _fonts
    if _fonts:
        return
    pdfmetrics.registerFont(TTFont("Lato-Regular", A("Lato-Regular.ttf")))
    pdfmetrics.registerFont(TTFont("Lato-Bold", A("Lato-Bold.ttf")))
    pdfmetrics.registerFontFamily("Lato", normal="Lato-Regular", bold="Lato-Bold")
    if os.path.exists(A("DejaVuSans.ttf")):
        pdfmetrics.registerFont(TTFont("DejaVu", A("DejaVuSans.ttf")))          # the rupee sign (not in Lato)
    _fonts = True


COMPANY = [("Company", "Encore Modular Furniture Pvt Ltd"), ("Address", "Plot 82, Sector 6, IMT Manesar, Gurgaon - 122051"),
           ("Email", "info@encoreprimefurniture.com"), ("Phone", "+91 124 4367343-45"), ("GSTIN", "06AAACE7450M1ZH")]
TERMS = [("General", ["This quotation is valid for two week only",
                      "Above rates are applicable for standard laminate / fabric/ leatherette only.",
                      "Warranty 1 year against manufacturing defects only and under standard usage conditions specified by Encore.",
                      "There may be variation in colors/Texture of laminates, powder coating, fabrics &amp; leatherette.",
                      "Electrical &amp; civil work not in our scope.",
                      "Order once placed cannot be cancelled. No refund or exchange of any products is applicable."]),
         ("Pricing", ["Prices are subjected to the specifications as mentioned above.",
                      "The above rates are EX - factory, IMT Manesar, Gurgaon, if delivery charges are not specified."]),
         ("Delivery and Dispatch", ["Delivery timelines as per terms agreed.",
                                    "The time of delivery shall start only after receiving the Purchase Order, payment as per payment terms and approved drawings.",
                                    "Inspection of goods at our premises (Encore) prior to dispatch.",
                                    "Unloading, shifting and storing of material to site of execution is in clients scope."]),
         ("Payments", ["100% advance along with Purchase Order, if the value is less than or equal to Rs. 5 Lacs.",
                       "50% Payment advance along with purchase order, 50% Payment on inspection of material at our Factory.",
                       "A 24% annual interest will be imposed on any delayed payments, if applicable in any situation.",
                       "100% advance payment for all electronic products.",
                       "Transportation charges as per actual."])]
BANK = ["Bank - ICICI Bank", "Account Number - 661805601297", "IFSC Code - ICIC0006618",
        "Name - Encore Modular Furniture Pvt Ltd, Gurgaon", "GST Number - 06AAACE7450M1ZH"]
WEBSITE = "https://encoreprimefurniture.com/"
INK, GRID, YEL = colors.HexColor("#111827"), colors.HexColor("#DDDDDD"), colors.HexColor("#FFC72C")


def _esc(t):
    return str(t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def totals(data):
    lines = [dict(qty=i["qty"], rate=i["rate"]) for i in data["items"]]
    for k in ("installation", "delivery"):
        if data.get(k):
            lines.append(dict(qty=1, rate=data[k]))
    untaxed = sum(x["qty"] * x["rate"] for x in lines)
    g = data.get("gst_rate", 0.18)
    return dict(untaxed=round(untaxed, 2), gst=round(untaxed * g, 2), total=round(untaxed * (1 + g), 2))


def build(data, out_pdf):
    """data as in make_quotation.py, plus optional "exclusions" (list of text) and "term_exceptions" (list of
    (client term, our wording)). -> totals."""
    _register()
    N = ParagraphStyle("n", fontName="Lato-Regular", fontSize=8.6, leading=12, textColor=INK)
    NB = ParagraphStyle("nb", parent=N, fontName="Lato-Bold")
    R = ParagraphStyle("r", parent=N, alignment=2)
    H = ParagraphStyle("h", parent=NB, fontSize=8.6, spaceBefore=8, spaceAfter=4)
    rupee = '<font name="DejaVu">₹</font> ' if os.path.exists(A("DejaVuSans.ttf")) else "Rs "
    money = lambda v, r=True: (rupee if r else "") + f"{v:,.2f}"
    W = 595 - 2 * 30
    if os.path.exists(A("header.png")):
        story = [Image(A("header.png"), 534, 534 * 137 / 1920), Spacer(1, 8)]
    else:
        story = [Image(LOGO, 48, 48, kind="proportional"), Spacer(1, 6)] if os.path.exists(LOGO) else []
    title = Table([["", Paragraph('<font name="Lato-Regular" size="19">QUOTATION</font>', ParagraphStyle("t", alignment=1, leading=22)), ""]],
                  colWidths=[200, 135, 200], rowHeights=[24])
    title.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), YEL), ("BACKGROUND", (2, 0), (2, 0), YEL), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    story += [title, Spacer(1, 10)]
    left = [Paragraph(f"<b>{k}</b> - {v}", N) for k, v in COMPANY]
    right = [Paragraph(f"<b>Date</b> - {_esc(data['date'])}", N), Paragraph(f"<b>Quotation #</b> - {_esc(data['number'])}", N),
             Paragraph(f"<b>Sales Person</b> - {_esc(data.get('sales_person'))}", N)]
    grid = lambda rows: TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)])
    t = Table([[left, right]], colWidths=[320, W - 320]); t.setStyle(grid(1))
    story += [t, Spacer(1, 14)]

    icon = lambda n: f'<img src="{A(n + ".png")}" width="7" height="7" valign="-1"/>&nbsp;&nbsp;' if os.path.exists(A(n + ".png")) else ""

    def block(title_, who, lines, phone=None, email=None, gstin=None):
        out = [Paragraph(f"<u><b>{title_}</b></u>", NB), Spacer(1, 2)]
        if who:
            out.append(Paragraph(_esc(who), N))
        if lines:
            out.append(Paragraph(icon("pin") + "<br/>&nbsp;&nbsp;&nbsp;&nbsp;".join(_esc(x) for x in lines), N))
        if phone:
            out.append(Paragraph(icon("phone") + _esc(phone), N))
        if email:
            out.append(Paragraph(icon("mail") + _esc(email), N))
        if gstin:
            out.append(Paragraph("<b>GSTIN</b> - " + _esc(gstin), N))
        return out

    c = data["client"]
    t = Table([[block("Quotation For :", c["name"], c.get("lines"), c.get("phone"), c.get("email"), c.get("gstin")),
                [Paragraph(f"<b>Reference No.</b> - {_esc(data.get('reference') or '')}", N)]]], colWidths=[320, W - 320])
    t.setStyle(grid(1)); story += [t, Spacer(1, 12)]
    iv, sp = data.get("invoice") or c, data.get("shipping") or c
    t = Table([[block("Invoice Address", iv["name"], iv.get("lines")), block("Shipping Address", sp["name"], sp.get("lines"))]], colWidths=[320, W - 320])
    t.setStyle(grid(1)); story += [t, Spacer(1, 14)]
    rows = [[Paragraph(x, N) for x in ("Sr. No.", "Name", "Image", "Quantity", "Unit Price", "Sub Total")]]
    items = [dict(it) for it in data["items"]]
    for k, nm, unit in (("installation", "Installation", "Nos"), ("delivery", "Delivery", "Units")):
        if data.get(k):
            items.append(dict(name=nm, details=[], image=A(k + ".png"), qty=1, unit=unit, rate=data[k]))
    for i, it in enumerate(items, 1):
        img = it.get("image")
        cell = Image(img, 78, 72, kind="proportional") if img and os.path.exists(img) else ""
        rows.append([Paragraph(str(i), N), Paragraph("<br/>".join(_esc(x) for x in [it["name"]] + list(it.get("details") or [])), N), cell,
                     Paragraph(f"{float(it['qty']):.3f} {_esc(it.get('unit') or 'Nos')}", R), Paragraph(money(it["rate"], False), R),
                     Paragraph(money(float(it["qty"]) * it["rate"]), R)])
    tb = Table(rows, colWidths=[38, 205, 88, 66, 62, W - 459], repeatRows=1)
    tb.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (2, 1), (2, -1), "CENTER"),
                            ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 1), (-1, -1), 10), ("BOTTOMPADDING", (0, 0), (-1, 0), 6)]))
    story += [tb, Spacer(1, 10)]
    t_ = totals(data)
    g = data.get("gst_rate", 0.18)
    tot = [[Paragraph("<b>Untaxed Amount</b>", N), Paragraph(money(t_["untaxed"]), R)]]
    if data.get("intra_state"):
        for nm in ("CGST", "SGST"):
            tot.append([Paragraph(f"{nm} {g * 50:g} % on {money(t_['untaxed'])}", N), Paragraph(money(t_["untaxed"] * g / 2), R)])
    else:
        tot.append([Paragraph(f"IGST {g * 100:g} % on {money(t_['untaxed'])}", N), Paragraph(money(t_["gst"]), R)])
    tot.append([Paragraph("<b>Total</b>", N), Paragraph(money(t_["total"]), R)])
    tt = Table(tot, colWidths=[155, 76], hAlign="RIGHT")
    tt.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    story += [KeepTogether([tt]), Spacer(1, 4)]
    bullets = lambda xs: ListFlowable([ListItem(Paragraph(x, N), leftIndent=12, value="•") for x in xs], bulletType="bullet", start="•",
                                      bulletFontName="Lato-Bold", bulletFontSize=7, leftIndent=12)
    if data.get("exclusions"):
        story += [KeepTogether([Paragraph("<b>Not in our scope</b>", H), bullets([_esc(x) for x in data["exclusions"]])])]
    if data.get("term_exceptions"):
        story += [KeepTogether([Paragraph("<b>Your terms: our exceptions</b>", H),
                                bullets(["%s: <b>%s</b>" % (_esc(a).rstrip(". "), _esc(b)) for a, b in data["term_exceptions"]])])]
    for head, xs in TERMS:
        story += [KeepTogether([Paragraph(f"<b>{head}</b>", H), bullets(xs)])]
    story += [KeepTogether([Paragraph("<b>Bank Details</b>", H), bullets(BANK), Spacer(1, 6),
                            Paragraph(f'<b>Website</b> - <font color="#0000EE"><link href="{WEBSITE}">{WEBSITE}</link></font>', N)])]
    SimpleDocTemplate(out_pdf, pagesize=A4, leftMargin=30, rightMargin=30, topMargin=24, bottomMargin=30,
                      title=f"Encore Quotation - {data['number']} {c['name']}", author="Encore Modular Furniture Pvt Ltd").build(story)
    try:                                                                 # Kushal: always make PDFs smaller before keeping them
        import fitz
        d = fitz.open(out_pdf); tmp = out_pdf + ".tmp"; d.save(tmp, garbage=4, deflate=True); d.close(); os.replace(tmp, out_pdf)
    except Exception:                                                    # noqa: BLE001 -- the uncompressed PDF is still good
        pass
    return t_
