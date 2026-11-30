"""Client-facing legal wording, in ONE place (issue #51, R1 / R2 / R4). Kushal approved these on 30-Nov-2026 from the document
"Encore Client Communications - For Legal Review" (sections 7.1 to 7.4), without waiting for the lawyer. When the lawyer changes
a text, change it here only: the emails, the portal sign-in page, the approval tick and the terms page all read it from here.
Not here yet: the privacy notice (R5, section 7.6) - it needs a retention period and a grievance contact first."""

COMPANY = "Encore Modular Furniture Pvt. Ltd."

# 7.1 - clause for the quotation / order terms, also shown on the portal's terms page
TERMS = ("Drawing approval. Encore Modular Furniture Pvt. Ltd. (“Encore”) will share drawings for this order through its client "
         "portal (portal.encoreprimefurniture.com) and by email. The Client shall name in writing the person(s) authorised to approve "
         "drawings. An approval given on the portal by an authorised person, confirmed with a one-time code sent to that person's email, "
         "or an approval sent in writing from that person's email, is binding on the Client and confirms the sizes, design, finishes and "
         "quantities shown. Manufacturing starts only after approval. Any change requested after approval may change the price and "
         "delivery date and needs a revised drawing and a fresh approval. Encore keeps a record of each approval (name, designation, "
         "email, date, time, device address and a fingerprint of the approved file), which the parties agree is valid evidence of the "
         "approval.")

# 7.2 - notice on the portal sign-in page (R4)
SIGNIN_NOTICE = ("This portal is for clients of Encore Modular Furniture Pvt. Ltd. Only people named by your company for this order can "
                 "sign in. By signing in you agree to our portal terms. Approvals given here are binding as set out in your quotation.")

# 7.3 - one approval statement, for a single drawing and for the whole set (R2). {company}, {drawings} are filled in.
APPROVAL_STATEMENT = ("I am authorised by {company} to approve these drawings. I approve {drawings} for manufacturing as shown, including "
                      "sizes, design, finishes and quantities. I understand that manufacturing will start on this approval and that any "
                      "change after approval may affect price and delivery date.")

# R4 - the short notice next to the approval tick
TICK_NOTICE = "Your approval is binding as set out in your quotation and our portal terms."

# 7.4 - the parts of the drawing emails C1-C4 that point the client to the portal (R1)
PORTAL_ASK = ("Please review and approve them, or mark any change, on our client portal (the link is below). Approval asks for a one-time "
              "code sent to your email. The complete set is also attached as one PDF for your reference.")
REPLY_FALLBACK = ("If you cannot use the portal, you may approve by replying to this email from your own address with the words "
                  "“Approved for manufacturing” and the drawing numbers.")
NO_START = "Manufacturing starts only after approval."
WITHDRAWN = "The cancelled drawings are withdrawn and must not be used."


def statement(company, drawings):
    """The approval statement with the client's company and the drawings filled in; empty values get plain words."""
    return APPROVAL_STATEMENT.format(company=(company or "").strip() or "my company", drawings=(drawings or "").strip() or "these drawings")


def statement_parts(company):
    """(before, after) the drawings in the statement, for the page that fills the drawings in as the client ticks them."""
    s = APPROVAL_STATEMENT.replace("{company}", (company or "").strip() or "my company")
    a, b = s.split("{drawings}", 1)
    return a, b


def linked(text, words="our portal terms"):
    """(before, words, after) for putting a link on `words` inside a notice; when the wording no longer has them,
    (text + " ", "Portal terms", "") so the link is never lost."""
    if words in text:
        a, b = text.split(words, 1)
        return a, words, b
    return text + " ", "Portal terms", ""
