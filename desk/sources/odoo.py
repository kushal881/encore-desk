"""Orders, clients and product photographs read from Odoo. Read-only: this file never writes to Odoo.
Settings (on the server): ODOO_URL, ODOO_DB, ODOO_USER (the login e-mail of the user the key belongs to), ODOO_KEY (an API key).
Uses Odoo's newer JSON-2 interface when the database has it (Odoo 19, Online 18.4 onwards) and the older one otherwise."""
import os, re, base64, time
import httpx
from ..nodrawing import classify
from .base import SourceOrder, SourceLine


class OdooError(RuntimeError):
    pass


_EMAIL = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[A-Za-z]{2,}")


def contact_emails(people):
    """[(name, Odoo email field), ...] -> [dict(email, name)]: every valid address, lower case, each once, in order (issue #131).
    An Odoo email field can hold several addresses, or a name with the address in < >; an empty or False field gives nothing."""
    out, seen = [], set()
    for name, raw in people:
        for e in _EMAIL.findall(str(raw or "")):
            e = e.lower()
            if e not in seen:
                seen.add(e)
                out.append(dict(email=e, name=(name or "")[:200]))
    return out


def _day(v):
    """Odoo's date-time '2026-12-10 05:30:00' -> '10 DEC 2026' (as the sheets write dates); False / empty -> ''."""
    if not v:
        return ""
    import datetime
    try:
        return datetime.datetime.strptime(str(v)[:10], "%Y-%m-%d").strftime("%d %b %Y").upper()
    except ValueError:
        return ""


class OdooSource:
    name = "odoo"

    def __init__(self, url=None, db=None, user=None, key=None, client=None):
        self.url = (url or os.environ.get("ODOO_URL", "")).strip().rstrip("/")
        if self.url and not self.url.startswith("http"):
            self.url = "https://" + self.url
        self.db = db or os.environ.get("ODOO_DB", "")
        self.user = user or os.environ.get("ODOO_USER", "")
        self.key = key or os.environ.get("ODOO_KEY", "")
        self.http = client or httpx.Client(timeout=30)
        self.mode, self.uid, self._status, self._open, self.stage_note = None, None, (0, ""), (0, []), ""
        # decision 3: Job Order No is a field added to the sales order in Odoo; its technical name is set in Railway
        # (ODOO_JOB_ORDER_FIELD, e.g. x_studio_job_order_no). Delivery Date is Odoo's own commitment_date.
        self.job_order_field = os.environ.get("ODOO_JOB_ORDER_FIELD", "").strip()

    @property
    def configured(self):
        return bool(self.url and self.key)

    # ---- transport -------------------------------------------------------------------------------------------------
    def _json2(self, model, method, kw):
        h = {"Authorization": "bearer " + self.key}
        if self.db:
            h["X-Odoo-Database"] = self.db
        return self.http.post("%s/json/2/%s/%s" % (self.url, model, method), headers=h, json=kw)

    def _rpc(self, service, method, args):
        r = self.http.post(self.url + "/jsonrpc", json=dict(jsonrpc="2.0", method="call", id=1, params=dict(service=service, method=method, args=args)))
        r.raise_for_status()
        d = r.json()
        if d.get("error"):
            raise OdooError(str((d["error"].get("data") or {}).get("message") or d["error"].get("message"))[:300])
        return d.get("result")

    def call(self, model, method, **kw):
        if not self.configured:
            raise OdooError("Odoo is not set up on this server")
        try:
            if self.mode in (None, "json2"):
                r = self._json2(model, method, kw)
                if r.status_code == 404 and self.mode is None:
                    self.mode = "rpc"                              # an Odoo without the newer interface
                elif r.status_code in (401, 403):
                    raise OdooError("Odoo refused the key (it may have expired, or the user cannot read this)")
                elif r.status_code >= 400:
                    raise OdooError("Odoo answered %d: %s" % (r.status_code, r.text[:200]))
                else:
                    self.mode = "json2"
                    return r.json()
            if not (self.db and self.user):
                raise OdooError("This Odoo needs ODOO_DB and ODOO_USER as well as the key")
            if not self.uid:
                self.uid = self._rpc("common", "authenticate", [self.db, self.user, self.key, {}])
                if not self.uid:
                    raise OdooError("Odoo refused the user or key")
            kw = dict(kw)
            args = [kw.pop("ids")] if "ids" in kw else []
            return self._rpc("object", "execute_kw", [self.db, self.uid, self.key, model, method, args, kw])
        except httpx.HTTPError as e:
            raise OdooError("Could not reach Odoo: %s" % str(e)[:150])

    # ---- what the desk asks for ------------------------------------------------------------------------------------
    def get_order(self, ref):
        extra = [f for f in (self.job_order_field, "commitment_date") if f]
        try:
            rows = self.call("sale.order", "search_read", domain=[["name", "=", ref.strip()]], limit=1,
                             fields=["name", "partner_id", "partner_shipping_id", "user_id", "date_order", "order_line", "client_order_ref", "partner_invoice_id"] + extra)
        except OdooError:                                              # a job order field this Odoo does not have: read without it
            rows = self.call("sale.order", "search_read", domain=[["name", "=", ref.strip()]], limit=1,
                             fields=["name", "partner_id", "partner_shipping_id", "user_id", "date_order", "order_line", "client_order_ref", "partner_invoice_id", "commitment_date"])
        if not rows:
            raise KeyError(ref)
        o = rows[0]
        partner = self.call("res.partner", "read", ids=[o["partner_id"][0]], fields=["name", "commercial_company_name", "parent_id", "email"])[0]
        company = partner.get("commercial_company_name") or (partner["parent_id"][1] if partner.get("parent_id") else partner["name"])
        contact = partner["name"] if partner["name"] != company else ""
        people = [(partner["name"], partner.get("email"))]                 # issue #131: the contact on the quotation first
        more = [x[0] for x in (partner.get("parent_id"), o.get("partner_invoice_id")) if x and x[0] != partner["id"]]
        if more:
            try:
                got = {p["id"]: p for p in self.call("res.partner", "read", ids=sorted(set(more)), fields=["name", "email"])}
                people += [(got[i]["name"], got[i].get("email")) for i in dict.fromkeys(more) if i in got]   # the company, then the invoice contact
            except OdooError:
                pass                                                       # the contact's own email is still used
        delivery = []
        if o.get("partner_shipping_id"):
            a = self.call("res.partner", "read", ids=[o["partner_shipping_id"][0]], fields=["street", "street2", "city", "zip", "state_id"])[0]
            first = ", ".join(x for x in (a.get("street"), a.get("street2")) if x)
            second = " ".join(x for x in (a.get("city"), a.get("zip")) if x) + (", " + a["state_id"][1].split(" (")[0] if a.get("state_id") else "")
            delivery = [x for x in (first, second.strip(", ")) if x]
        lines, no = [], 0
        raw = self.call("sale.order.line", "read", ids=o["order_line"], fields=["sequence", "name", "product_id", "product_uom_qty", "display_type", "price_unit"]) if o["order_line"] else []
        kinds = self._product_kinds(sorted({l["product_id"][0] for l in raw if l.get("product_id") and not l.get("display_type")}))
        for l in sorted(raw, key=lambda x: (x.get("sequence") or 0, x["id"])):
            if l.get("display_type") or not l.get("product_id"):
                continue                                           # section titles and notes are not products
            text = (l.get("name") or "").strip()
            text = re.sub(r"^\[[^\]]+\]\s*", "", text)             # an internal reference in front of the name
            head, _, rest = text.partition("\n")
            name = head.strip() or l["product_id"][1]
            ptype, routes = kinds.get(l["product_id"][0], ("", ()))
            why = classify(name, ptype, routes)
            if not why:
                no += 1                                            # only products that get a drawing are numbered Product 1, 2, ...
            lines.append(SourceLine(no=0 if why else no, name=name, description=rest.strip(), qty=l.get("product_uom_qty") or 1, product_ref=str(l["product_id"][0]), no_drawing=why,
                                    line_ref=str(l["id"]), price=float(l.get("price_unit") or 0)))
        return SourceOrder(source="odoo", ref=o["name"], client_name=company, client_contact=contact, delivery=delivery,
                           salesperson=o["user_id"][1] if o.get("user_id") else "", job_order=str(o.get(self.job_order_field) or "") if self.job_order_field else "",
                           date=str(o.get("date_order") or "")[:10], delivery_date=_day(o.get("commitment_date")), lines=lines,
                           client_emails=contact_emails(people))

    def _product_kinds(self, ids):
        """-> {product id: (product type, [route names])}. Routes need Odoo's Inventory; without them only the type is used."""
        if not ids:
            return {}
        out = {}
        try:
            rows = self.call("product.product", "read", ids=ids, fields=["type", "route_ids"])
        except OdooError:
            rows = self.call("product.product", "read", ids=ids, fields=["type"])
        rids = sorted({r for x in rows for r in (x.get("route_ids") or [])})
        names = {}
        for model in ("stock.route", "stock.location.route"):      # the model was renamed in newer Odoo
            if not rids:
                break
            try:
                names = {r["id"]: r["name"] for r in self.call(model, "read", ids=rids, fields=["name"])}
                break
            except OdooError:
                continue
        for x in rows:
            out[x["id"]] = (x.get("type") or "", [names.get(r, "") for r in (x.get("route_ids") or [])])
        return out

    def open_quotations(self, limit=20):
        """Quotations whose opportunity is still open: not in a won stage and not lost. A quotation with no opportunity is
        shown as well (it can be neither). -> [dict(ref, client, stage)], newest first. Kept for a minute."""
        if time.time() - self._open[0] < 60:
            return self._open[1]
        out = []
        try:
            rows = self.call("sale.order", "search_read", domain=[["state", "in", ["draft", "sent", "sale"]]], fields=["name", "partner_id", "opportunity_id"], limit=80, order="id desc")
            leads, stages = {}, {}
            ids = sorted({r["opportunity_id"][0] for r in rows if r.get("opportunity_id")})
            if ids:
                try:
                    for l in self.call("crm.lead", "read", ids=ids, fields=["stage_id", "active", "probability"]):
                        leads[l["id"]] = l
                    sids = sorted({l["stage_id"][0] for l in leads.values() if l.get("stage_id")})
                    for st in (self.call("crm.stage", "read", ids=sids, fields=["name", "is_won"]) if sids else []):
                        stages[st["id"]] = st
                except OdooError:
                    self.stage_note = "The opportunity stages could not be read with this key, so every quotation is listed."
                    leads = None
            for r in rows:
                stage = ""
                if r.get("opportunity_id") and leads is not None:
                    l = leads.get(r["opportunity_id"][0])
                    if l is None:
                        continue
                    st = stages.get(l["stage_id"][0]) if l.get("stage_id") else None
                    stage = st["name"] if st else ""
                    low = stage.lower()
                    if not l.get("active", True) or (st and st.get("is_won")) or "won" in low or "lost" in low:
                        continue                                    # won, or lost (Odoo archives a lost opportunity)
                out.append(dict(ref=r["name"], client=r["partner_id"][1].split(",")[0] if r.get("partner_id") else "", stage=stage or "No opportunity"))
                if len(out) >= limit:
                    break
        except OdooError:
            out = []
        self._open = (time.time(), out)
        return out

    def search_orders(self, q, limit=12):
        """Quotations and sales orders whose number or client matches q, newest first (issue #86: results as you type).
        -> [dict(ref, client, kind, date, amount, currency, lines, salesperson)]. Raises OdooError when Odoo cannot be read."""
        q = (q or "").strip()
        rows = self.call("sale.order", "search_read", domain=["|", ["name", "ilike", q], ["partner_id", "ilike", q], ["state", "!=", "cancel"]],
                         fields=["name", "partner_id", "state", "date_order", "amount_total", "currency_id", "order_line", "user_id"], limit=limit, order="id desc")
        return [dict(ref=r["name"], client=r["partner_id"][1].split(",")[0] if r.get("partner_id") else "",
                     kind="Sales order" if r.get("state") == "sale" else "Quotation", date=_day(r.get("date_order")),
                     amount=float(r.get("amount_total") or 0), currency=(r.get("currency_id") or [0, ""])[1] if r.get("currency_id") else "",
                     lines=len(r.get("order_line") or []), salesperson=r["user_id"][1] if r.get("user_id") else "") for r in rows]

    def list_refs(self, limit=20):
        return [q["ref"] for q in self.open_quotations(limit)]

    def product_image(self, product_ref):
        """-> the product's photograph as bytes, or None if Odoo has none."""
        rows = self.call("product.product", "read", ids=[int(product_ref)], fields=["image_1024"])
        data = rows[0].get("image_1024") if rows else None
        return base64.b64decode(data) if data else None

    # ---- v5 N28: Product library (read only) ------------------------------------------------------------------
    def library(self, limit=2000):
        """Saleable products: [dict(id, name, code, category, description)]."""
        rows = self.call("product.template", "search_read", domain=[["sale_ok", "=", True]],
                         fields=["name", "default_code", "categ_id", "description_sale"], limit=limit, order="name")
        return [dict(id=r["id"], name=r.get("name") or "", code=r.get("default_code") or "", category=(r.get("categ_id") or [0, ""])[1] or "",
                     description=r.get("description_sale") or "") for r in rows]

    def library_image(self, template_id):
        """-> the product's photograph as bytes, or None."""
        rows = self.call("product.template", "read", ids=[int(template_id)], fields=["image_1024"])
        data = rows[0].get("image_1024") if rows else None
        return base64.b64decode(data) if data else None

    # ---- v5 N08: clients, contacts and addresses (read only) -------------------------------------------------------
    PARTNER_FIELDS = ["name", "type", "function", "email", "phone", "mobile", "street", "street2", "city", "zip", "state_id",
                      "active", "parent_id", "commercial_partner_id", "is_company", "vat"]

    def _partners(self, domain):
        """res.partner rows, archived ones included (so the desk can mark them removed). Newer Odoo versions dropped some
        fields (mobile): asked again without a field Odoo does not know."""
        fields = list(self.PARTNER_FIELDS)
        for _ in range(3):
            try:
                return self.call("res.partner", "search_read", domain=domain + [["active", "in", [True, False]]], fields=fields)
            except OdooError as e:
                bad = next((f for f in fields if f in str(e) and f not in ("name", "type", "active", "commercial_partner_id")), None)
                if not bad:
                    raise
                fields.remove(bad)
        raise OdooError("Odoo did not accept the contact fields")

    def _read(self, model, domain, fields, **kw):
        """search_read that drops a field this Odoo version does not have (e.g. account.payment "ref", called "memo" in
        Odoo 18) and asks again, like the contact fields."""
        fields = list(fields)
        for _ in range(4):
            try:
                return self.call(model, "search_read", domain=domain, fields=fields, **kw)
            except OdooError as e:
                bad = next((f for f in fields if f in str(e) and f not in ("name", "id")), None)
                if not bad:
                    raise
                fields.remove(bad)
        raise OdooError("Odoo did not accept the fields of %s" % model)

    def money(self, order_ref, partner_name=""):
        """v5 N22 (read only): the invoices of a quotation and the client's payments. An advance sits in the ledger, not on
        the quotation, until the invoice exists, so payments not yet matched to an invoice are listed as "advance received
        (ledger)" for the client (Kushal 3-Dec-2026). -> dict(invoices=[...], payments=[...], advance=float)."""
        so = self._read("sale.order", [["name", "=", order_ref]], ["partner_id", "amount_total"], limit=1)
        if not so:
            return dict(invoices=[], payments=[], advance=0.0, total=0.0, missing=True)
        partner = so[0]["partner_id"][0] if so[0].get("partner_id") else 0
        commercial = self._read("res.partner", [["id", "=", partner], ["active", "in", [True, False]]], ["commercial_partner_id"]) if partner else []
        cp = commercial[0]["commercial_partner_id"][0] if commercial and commercial[0].get("commercial_partner_id") else partner
        inv = self._read("account.move", [["move_type", "=", "out_invoice"], ["invoice_origin", "ilike", order_ref], ["state", "=", "posted"]],
                         ["name", "invoice_date", "amount_total", "amount_residual", "payment_state"], order="invoice_date asc")
        pays = self._read("account.payment", [["partner_id", "child_of", cp], ["payment_type", "=", "inbound"], ["state", "not in", ["draft", "cancel", "canceled", "rejected"]]],
                          ["name", "date", "amount", "is_reconciled", "ref", "memo"], order="date asc") if cp else []
        adv = sum(float(p.get("amount") or 0) for p in pays if not p.get("is_reconciled"))
        return dict(total=float(so[0].get("amount_total") or 0), advance=adv,
                    invoices=[dict(name=i["name"], date=_day(i.get("invoice_date")), total=float(i.get("amount_total") or 0),
                                   due=float(i.get("amount_residual") or 0), state=i.get("payment_state") or "") for i in inv],
                    payments=[dict(name=p["name"], date=_day(p.get("date")), amount=float(p.get("amount") or 0), ledger=not p.get("is_reconciled"),
                                   ref=p.get("ref") or p.get("memo") or "") for p in pays])

    def clients(self):
        """Every client company with a quotation or order in Odoo, with its people and addresses.
        -> [dict(company=row, children=[rows])]; rows as Odoo gives them (many2one fields as [id, name] or False)."""
        orders = self.call("sale.order", "search_read", domain=[["state", "!=", "cancel"]], fields=["partner_id"])
        pids = sorted({o["partner_id"][0] for o in orders if o.get("partner_id")})
        if not pids:
            return []
        heads = self.call("res.partner", "read", ids=pids, fields=["commercial_partner_id"])
        cids = sorted({(h.get("commercial_partner_id") or [h["id"]])[0] for h in heads})
        rows = self._partners([["commercial_partner_id", "in", cids]])
        out = {cid: dict(company=None, children=[]) for cid in cids}
        for r in rows:
            cp = (r.get("commercial_partner_id") or [r["id"]])[0]
            if cp not in out:
                continue
            if r["id"] == cp:
                out[cp]["company"] = r
            else:
                out[cp]["children"].append(r)
        return [v for v in out.values() if v["company"]]

    def status(self):
        """A short line for the administrator. Checked at most once a minute."""
        if time.time() - self._status[0] > 60:
            try:
                n = self.call("sale.order", "search_count", domain=[])
                self._status = (time.time(), "Connected. %d quotations and orders can be read." % n)
            except OdooError as e:
                self._status = (time.time(), "Not working: %s" % e)
        return self._status[1]
