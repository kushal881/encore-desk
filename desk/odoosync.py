"""v5 N08: a read-only copy of Odoo's clients, their contacts and their addresses, so the Client page (N10) and the portal can
list them without asking Odoo each time.

- Which clients: every company with a quotation or order in Odoo (not cancelled).
- Every 15 minutes in the background (ODOO_SYNC_MINUTES; 0 turns it off), and "Sync now" on Settings → Odoo connection.
- Read only: nothing is ever written to Odoo, and staff cannot create a client, contact or address on the desk.
- A desk client made earlier from a quotation (by name) is matched to its Odoo client once and keeps everything it has.
- A contact or address archived or removed in Odoo is marked removed (removed_at), never deleted: old quotations and portal
  access may still point at it. It comes back if Odoo restores it.
- Each run is logged (SyncRun) with a plain sentence; when Odoo cannot be read, nothing on the desk changes.
Routes are kept here, apart from app.py; app.py includes this router at its end."""
import os, threading, time
from fastapi import APIRouter, Form
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from . import db
from .sources.odoo import OdooError

router = APIRouter()
MINUTES = int(os.environ.get("ODOO_SYNC_MINUTES", "15") or 0)
_LOCK = threading.Lock()
ADDRESS_KINDS = {"delivery": "delivery", "invoice": "invoice", "other": "other", "private": "other", "followup": "other"}


def _s(v, n=200):
    """An Odoo value as text: False / None -> ''."""
    return " ".join(str(v).split())[:n] if v not in (None, False) else ""


def address_text(r):
    """Street, street 2, city, PIN, state on one line; '' when Odoo has none of them."""
    state = r.get("state_id")
    state = state[1].replace(" (IN)", "") if isinstance(state, (list, tuple)) and len(state) > 1 else ""
    parts = [_s(r.get("street")), _s(r.get("street2")), _s(r.get("city")), _s(r.get("zip")), state]
    return ", ".join(p for p in parts if p)


def _client_for(s, comp):
    """The desk client for an Odoo company: by Odoo id, else a desk client of the same name not yet matched, else a new copy."""
    oid, name = comp["id"], _s(comp.get("name")) or "Odoo client %d" % comp["id"]
    c = s.scalar(select(db.Client).where(db.Client.odoo_id == oid))
    if c is None:
        c = next((x for x in s.scalars(select(db.Client).where(db.Client.odoo_id.is_(None)))
                  if x.name.strip().lower() == name.lower()), None)
    if c is None:
        taken = s.scalar(select(db.Client).where(db.Client.name == name))
        c = db.Client(name=name if taken is None else "%s (Odoo %d)" % (name, oid))
        s.add(c)
    c.odoo_id = oid
    return c


def _set(row, **vals):
    """Sets only what differs. -> True if anything changed."""
    changed = False
    for k, v in vals.items():
        if getattr(row, k) != v:
            setattr(row, k, v); changed = True
    return changed


def sync(source, by=""):
    """One run. -> the SyncRun logged (ok, text). Never raises for Odoo trouble: it is logged and nothing changes."""
    if not _LOCK.acquire(blocking=False):
        return None                                                   # a run is already going
    try:
        try:
            data = source.clients()
        except OdooError as e:
            return _log(by, False, "Odoo could not be read: %s. Nothing on the desk was changed." % e)
        now = db.now()
        n = dict(clients=0, new_clients=0, contacts=0, addresses=0, changed=0, removed=0)
        with db.Session() as s:
            for item in data:
                comp = item["company"]
                c = _client_for(s, comp)
                if c.id is None:
                    n["new_clients"] += 1
                s.flush()
                n["clients"] += 1
                if _set(c, gst=_s(comp.get("vat"), 40), phone=_s(comp.get("phone"), 80), email=_s(comp.get("email"))):
                    n["changed"] += 1
                c.synced_at = now
                seen_c, seen_a = set(), set()
                # the company's own address is its main address; each child is a person (Odoo type "contact") or an address
                for r, kind in [(comp, "main")] + [(r, ADDRESS_KINDS.get(r.get("type") or "contact")) for r in item["children"]]:
                    gone = not r.get("active", True)
                    if kind is None:
                        model, seen, vals = db.ClientContact, seen_c, dict(name=_s(r.get("name")), job=_s(r.get("function")), email=_s(r.get("email")),
                                                                           phone=_s(r.get("phone"), 80), mobile=_s(r.get("mobile"), 80))
                    else:
                        if kind == "main" and not address_text(r):
                            continue                                   # no address entered on the company
                        model, seen, vals = db.ClientAddress, seen_a, dict(kind=kind, name=_s(r.get("name")), text=address_text(r))
                    x = s.scalar(select(model).where(model.client_id == c.id, model.odoo_id == r["id"]))
                    if x is None:
                        x = model(client_id=c.id, odoo_id=r["id"]); s.add(x)
                    vals["removed_at"] = (x.removed_at or now) if gone else None
                    if _set(x, **vals):
                        n["removed" if gone else "changed"] += 1
                    x.synced_at = now
                    seen.add(r["id"])
                    if not gone:
                        n["contacts" if kind is None else "addresses"] += 1
                # gone from Odoo altogether: marked removed, never deleted
                for model, seen in ((db.ClientContact, seen_c), (db.ClientAddress, seen_a)):
                    for x in s.scalars(select(model).where(model.client_id == c.id, model.removed_at.is_(None))):
                        if x.odoo_id not in seen:
                            x.removed_at = now; n["removed"] += 1
            s.commit()
        text = "%d clients, %d contacts, %d addresses read from Odoo%s%s%s." % (
            n["clients"], n["contacts"], n["addresses"],
            "; %d new on the desk" % n["new_clients"] if n["new_clients"] else "",
            "; %d changed" % n["changed"] if n["changed"] else "; no changes",
            "; %d removed in Odoo" % n["removed"] if n["removed"] else "")
        return _log(by, True, text)
    finally:
        _LOCK.release()


def _log(by, ok, text):
    with db.Session() as s:
        r = db.SyncRun(by=by, ok=ok, text=text[:1000])
        s.add(r); s.commit(); s.refresh(r); s.expunge(r)
    return r


def last_run():
    with db.Session() as s:
        r = s.scalar(select(db.SyncRun).order_by(db.SyncRun.id.desc()).limit(1))
        if r is not None:
            s.expunge(r)
    return r


def _keep_syncing(source):
    while True:
        time.sleep(MINUTES * 60)
        try:
            sync(source)
        except Exception as e:                                         # noqa: BLE001 -- the timer never stops the desk
            print("Odoo sync failed: %s" % e, flush=True)


def start(source):
    """Every MINUTES in the background, only when Odoo is set up. -> the thread, or None."""
    if not MINUTES or not getattr(source, "configured", False):
        return None
    th = threading.Thread(target=_keep_syncing, args=(source,), name="odoo-sync", daemon=True)
    th.start()
    return th


from .app import ODOO, User, _settings_user                            # noqa: E402 -- app.py includes this router at its end


@router.post("/settings/odoo-sync")
def sync_now(user=User):
    """Sync now (administrators): one run straight away; the result shows on Settings → Odoo connection."""
    _settings_user(user)
    if not ODOO.configured:
        _log(user.name, False, "Odoo is not set up on this server (ODOO_URL and ODOO_KEY in Railway).")
    else:
        r = sync(ODOO, by=user.name)
        if r is None:
            _log(user.name, True, "A sync was already running; its result shows here when it ends.")
    return RedirectResponse("/settings#odoo", status_code=303)


start(ODOO)
