"""v5 N24: drawing improvements written by themselves (CLAUDE.md hard rule 2).

Whenever the AI builds parts the engine could not, a short improvement request is written for Kushal in Approvals > Drawing
improvements: what was needed, for which kind of product, the parts list the AI built and a picture of the drawing. The same
improvement needed again (another product, another order) is added to the same request as one more case instead of a new
request, so Kushal sees how often it comes up. He approves (this client only, or an engine change), changes the wording in the
note, or rejects, as before; an approved engine change becomes an engine-... branch through encore-approved.
"""
import re
from sqlalchemy import select
from . import db

STOP = set("a an the of for and or to in on at with without by from into is are be it its this that please make add put "
           "change new same one two three four five mm x as per like place replace replaced instead remove removed need needs want wants should can".split())


def family(product):
    """'Storage with 2 shutters (Laurel)' -> 'storage'; the first word that is not a number."""
    words = [w for w in re.findall(r"[a-z]+", (product or "").lower().split("(")[0]) if w not in STOP]
    return words[0] if words else "product"


def feature(text):
    """The words that say what was asked, sorted, so 'glass shelf in place of the shutter' and 'shutter replaced by a glass
    shelf' are the same improvement."""
    words = [w for w in re.findall(r"[a-z]+", (text or "").lower()) if w not in STOP and len(w) > 2]
    return " ".join(sorted(dict.fromkeys(words))[:6])


def group_key(kind, product, text):
    return ("%s|%s|%s" % (kind or "change", family(product), feature(text)))[:200]


def file(s, ref, product, kind, request, asked_by, text, parts=None, picture=""):
    """Writes (or adds a case to) the improvement request for an AI-built drawing. -> the EngineRequest."""
    key = group_key(kind, product, request)
    case = dict(ref=ref, product=product, text=(request or "")[:300], by=asked_by, at=db.now().isoformat())
    r = s.scalar(select(db.EngineRequest).where(db.EngineRequest.group_key == key, db.EngineRequest.status == "asked")
                 .order_by(db.EngineRequest.id))
    if r is not None and key.split("|")[2]:
        if not any(c.get("ref") == ref and c.get("product") == product for c in r.cases or []):
            r.cases = list(r.cases or []) + [case]
        r.parts = parts or r.parts
        r.picture = picture or r.picture
        return r
    r = db.EngineRequest(order_ref=ref[:80], product=product, asked_by=asked_by, text=text[:2000], group_key=key,
                         cases=[case], parts=parts or [], picture=picture or "")
    s.add(r)
    return r
