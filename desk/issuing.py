"""Issue (screen 6): email templates, the combined PDF, approval fingerprints and sending mail.

Mail goes out from the company address through Google Workspace with an app password (decided 27-Nov-2026):
SMTP_PASSWORD (required, set in Railway), SMTP_USER / MAIL_FROM (default info@encoreprimefurniture.com),
SMTP_HOST (smtp.gmail.com), SMTP_PORT (587). Until the client portal exists, the combined PDF is attached and the
client approves by replying."""
import hashlib, os, re, smtplib, datetime
from email.message import EmailMessage

COMPANY = "info@encoreprimefurniture.com"

from . import legal

# The drawing emails C1-C4 (issue #51, R1, Kushal 30-Nov-2026): the portal is where the client views, asks for changes and approves;
# the attached PDF is for reference; an email reply from the client's own address is the fallback. Shared wording: desk/legal.py.
_ASK = legal.PORTAL_ASK + "\n\n" + legal.REPLY_FALLBACK + "\n\n" + legal.NO_START
TEMPLATES = {
    "first": ("Drawings for approval (first issue)", "Drawings for approval: {quote} · {client}",
              "Dear {contact},\n\nThe drawings for quotation {quote} ({count} drawing{s}: {revs}) are ready for your approval.\n\n"
              + _ASK + "\n\nRegards,\n{user}\nEncore Prime Furniture"),
    "revised": ("Revised drawings", "Revised drawings: {quote} · {client}",
                "Dear {contact},\n\nAs discussed, the drawings for quotation {quote} have been revised ({revs}).\n\n"
                + _ASK + "\n\nRegards,\n{user}\nEncore Prime Furniture"),
    "additional": ("Additional products", "Additional drawings: {quote} · {client}",
                   "Dear {contact},\n\nThe drawings for the products added to quotation {quote} ({revs}) are ready for your approval.\n\n"
                   + _ASK + "\n\nRegards,\n{user}\nEncore Prime Furniture"),
    "cancelled": ("Cancelled products", "Cancelled products: {quote} · {client}",
                  "Dear {contact},\n\nSome products have been cancelled from quotation {quote}. " + legal.WITHDRAWN + " The updated set is "
                  "on our client portal (the link is below) and attached as one PDF for your reference; the cancelled drawings are marked.\n\n"
                  "Please confirm on the portal, or by replying to this email from your own address.\n\nRegards,\n{user}\nEncore Prime Furniture"),
}


def fill(kind, quote, client, contact, revs, user):
    """-> (subject, body) of a template with the order's details filled in."""
    _, subject, body = TEMPLATES[kind]
    v = dict(quote=quote, client=client, contact=contact or "Sir / Madam", count=len(revs), s="" if len(revs) == 1 else "s",
             revs=", ".join(revs) if revs else "no drawings", user=user)
    return subject.format(**v), body.format(**v)


def emails(text):
    """'a@x.com, b@y.com' -> ['a@x.com', 'b@y.com'], or raises ValueError naming the address that is not one."""
    out = []
    for e in re.split(r"[,;\s]+", text or ""):
        if not e:
            continue
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", e):
            raise ValueError("%s is not an email address" % e)
        out.append(e.lower())
    return out


def fingerprint(path):
    """The approved file's fingerprint (sha256), kept with every approval record."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 16), b""):
            h.update(b)
    return h.hexdigest()


def combined_name(client, day=None):
    day = day or datetime.date.today()
    return "%s-%s.pdf" % (re.sub(r"[^\w .&-]", "", client).strip(), day.strftime("%d-%b-%Y"))


def combine(pdfs, out):
    """One PDF from the drawings in the order given (serial order). The desk only joins finished PDFs; it draws nothing."""
    import pymupdf
    doc = pymupdf.open()
    for p in pdfs:
        with pymupdf.open(p) as d:
            doc.insert_pdf(d)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    doc.save(out)
    doc.close()
    return out


def configured():
    return bool(os.environ.get("SMTP_PASSWORD"))


def send(to, cc, subject, body, attachment=None, attachment_name=None):
    """Sends one email from the company address. Raises RuntimeError with a plain reason when it cannot."""
    if not configured():
        raise RuntimeError("Email is not set up yet: add SMTP_PASSWORD (the Google app password of %s) in Railway." % COMPANY)
    m = EmailMessage()
    m["From"] = os.environ.get("MAIL_FROM", "Encore Prime Furniture <%s>" % COMPANY)
    m["To"], m["Subject"] = ", ".join(to), subject
    if cc:
        m["Cc"] = ", ".join(cc)
    m.set_content(body)
    if attachment:
        with open(attachment, "rb") as f:
            m.add_attachment(f.read(), maintype="application", subtype="pdf", filename=attachment_name or os.path.basename(attachment))
    try:
        with smtplib.SMTP(os.environ.get("SMTP_HOST", "smtp.gmail.com"), int(os.environ.get("SMTP_PORT", "587")), timeout=30) as s:
            s.starttls()
            s.login(os.environ.get("SMTP_USER", COMPANY), os.environ["SMTP_PASSWORD"])
            s.send_message(m)
    except smtplib.SMTPAuthenticationError:
        raise RuntimeError("Google refused the email password. Check SMTP_PASSWORD (an app password of %s) in Railway." % COMPANY)
    except (smtplib.SMTPException, OSError) as e:
        raise RuntimeError("The email could not be sent (%s). Nothing was recorded as sent." % type(e).__name__)


def ensure_access(order_id, people, by, can_approve=True, why=""):
    """Puts each email on the order's portal access list if it is not there yet (issue #131), so whoever drawings are sent
    to, or whom Odoo names, can sign in. people: emails, or dict(email, name). Rows already on the list are left exactly
    as they are; empty or invalid emails are skipped. Each addition is logged in the order's conversation. -> [emails added]"""
    from sqlalchemy import select
    from . import db
    added = []
    with db.Session() as s:
        have = {a.email for a in s.scalars(select(db.PortalAccess).where(db.PortalAccess.order_id == order_id))}
        for p in people or []:
            e, name = (p.get("email"), p.get("name")) if isinstance(p, dict) else (p, "")
            e = (e or "").strip().lower()
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", e) or e in have:
                continue
            have.add(e)
            s.add(db.PortalAccess(order_id=order_id, email=e[:200], name=(name or "").strip()[:200], can_approve=bool(can_approve), added_by=by[:120]))
            s.add(db.Message(order_id=order_id, who="desk", text="Portal access given for %s (%s) automatically%s." % (
                e, "can approve" if can_approve else "view and comment", ", " + why if why else "")))
            added.append(e)
        s.commit()
    return added


def from_source(order_id, found):
    """The client emails just read from Odoo for one order (issue #131): kept on the order, and each email Odoo names that
    was not there at the last read is put on the portal access list (can approve, view and comment). An email someone
    removed from the list by hand is not added back while Odoo still has it. -> [emails added]"""
    from . import db
    found = [dict(email=(p.get("email") or "").strip().lower(), name=p.get("name") or "") for p in (found or []) if (p.get("email") or "").strip()]
    with db.Session() as s:
        o = s.get(db.Order, order_id)
        if o is None:
            return []
        before = {p.get("email") for p in (o.client_emails or [])}
        o.client_emails = found
        s.commit()
    return ensure_access(order_id, [p for p in found if p["email"] not in before], "Odoo", True, "from the Odoo quotation")
