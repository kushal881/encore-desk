"""The desk's own database. Orders are copied in from their source with our own ids, so the records stand without Odoo.
SQLite when run locally, Postgres on Railway (DATABASE_URL)."""
import os, datetime
from sqlalchemy import create_engine, inspect, text, literal, ForeignKey, String, Text, Integer, Float, DateTime, JSON, UniqueConstraint, Boolean
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

URL = os.environ.get("DATABASE_URL", "sqlite:///var/desk.sqlite3")
if URL.startswith(("postgres://", "postgresql://")):          # always the psycopg (v3) driver, whatever SQLAlchemy's default is
    URL = "postgresql+psycopg://" + URL.split("://", 1)[1]
if URL.startswith("sqlite:///") and not URL.startswith("sqlite:////"):
    os.makedirs(os.path.dirname(URL[len("sqlite:///"):]) or ".", exist_ok=True)
engine = create_engine(URL)
Session = sessionmaker(engine, expire_on_commit=False)
now = lambda: datetime.datetime.now(datetime.timezone.utc)


class Base(DeclarativeBase):
    pass


class UserLog(Base):
    """Every change on the Users screen (issue #40): who added, changed the role of, switched off or on whom, and when."""
    __tablename__ = "user_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class PortalRequest(Base):
    """A client's request on the portal to add or remove a product (issue #47). Nothing changes by itself: the salesperson
    updates the Odoo quotation and the quotation changes inbox does the rest. The client sees the status and the answer."""
    __tablename__ = "portal_request"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    kind: Mapped[str] = mapped_column(String(10))                       # add | remove
    email: Mapped[str] = mapped_column(String(200), default="")
    name: Mapped[str] = mapped_column(String(200), default="")         # the client who asked
    product: Mapped[str] = mapped_column(Text, default="")             # add: name / description
    qty: Mapped[str] = mapped_column(String(40), default="")           # add: quantity
    items: Mapped[list] = mapped_column(JSON, default=list)            # remove: [dict(no, name, qty)]
    note: Mapped[str] = mapped_column(Text, default="")
    file: Mapped[str] = mapped_column(Text, default="")
    file_name: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="received")   # received | handling | done | declined
    answer: Mapped[str] = mapped_column(Text, default="")
    handled_by: Mapped[str] = mapped_column(String(120), default="")
    answered_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Notification(Base):
    """One notification for one person (issue #48). It stays open until the thing it points at is resolved (a change
    request re-issued or declined, a quotation change handled, a request decided, a task done); opening it only marks it
    seen. Notes that need no action (e.g. the client approved) are resolved when opened."""
    __tablename__ = "notification"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_name: Mapped[str] = mapped_column(String(120))
    source: Mapped[str] = mapped_column(String(60))                    # client:<approval> | approved:<approval> | quote:<id> | change:<id> | engine:<id> | task:<id>
    kind: Mapped[str] = mapped_column(String(30), default="")
    title: Mapped[str] = mapped_column(Text, default="")
    order_ref: Mapped[str] = mapped_column(String(80), default="")
    url: Mapped[str] = mapped_column(Text, default="")
    seen_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class PortalTour(Base):
    """A client email that has seen (or skipped) the portal's first-time tour (issue #43)."""
    __tablename__ = "portal_tour"
    email: Mapped[str] = mapped_column(String(200), primary_key=True)
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Reference(Base):
    """A client reference (issue #72): a sketch, photo, site measurement, PDF or CAD file the client gave us, for the whole
    order (line_no 0) or one product. Never on the portal unless show_client; production sees it only if for_production."""
    __tablename__ = "reference"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"), index=True)     # removed with the order (Remove from the desk)
    line_no: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(10), default="")            # image | photo (heic) | pdf | cad
    path: Mapped[str] = mapped_column(Text, default="")
    thumb: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(String(120), default="")
    source: Mapped[str] = mapped_column(String(10), default="desk")      # desk | portal
    show_client: Mapped[bool] = mapped_column(Boolean, default=False)
    for_production: Mapped[bool] = mapped_column(Boolean, default=False)
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Client(Base):
    __tablename__ = "client"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    contact: Mapped[str] = mapped_column(String(200), default="")
    folder_no: Mapped[str] = mapped_column(String(10), default="")     # the client's folder number in drawing numbers
    # v5 N08: a read-only copy of the Odoo client (company), refreshed by the sync. Never written back to Odoo.
    odoo_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    gst: Mapped[str] = mapped_column(String(40), default="")
    phone: Mapped[str] = mapped_column(String(80), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    synced_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ClientContact(Base):
    """v5 N08: a person at a client, copied from Odoo (res.partner of type contact). Read only on the desk: added and edited
    in Odoo only. Archived or removed in Odoo -> removed_at set; never deleted here (portal access may point at it)."""
    __tablename__ = "client_contact"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("client.id"), index=True)
    odoo_id: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    job: Mapped[str] = mapped_column(String(200), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(80), default="")
    mobile: Mapped[str] = mapped_column(String(80), default="")
    removed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    synced_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    # v5 N10 part 2 (Kushal 4-Dec-2026): portal access for every quotation of the client. "" = never set (old data: the
    # per-quotation access lists stay as they are) | approve | view | none. Desk-only; never written to Odoo.
    portal: Mapped[str] = mapped_column(String(10), default="")
    portal_by: Mapped[str] = mapped_column(String(120), default="")
    portal_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ClientAddress(Base):
    """v5 N08: a client's address, copied from Odoo: the company's own (main) and its delivery / invoice / other addresses.
    Read only on the desk. Archived or removed in Odoo -> removed_at set; never deleted here."""
    __tablename__ = "client_address"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("client.id"), index=True)
    odoo_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(20), default="other")        # main | delivery | invoice | other
    name: Mapped[str] = mapped_column(String(200), default="")
    text: Mapped[str] = mapped_column(Text, default="")                   # one line: street, street 2, city, PIN, state
    removed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    synced_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class SyncRun(Base):
    """v5 N08: one run of the Odoo client sync (every 15 minutes, or Sync now): when, who, and what it found, in plain words."""
    __tablename__ = "sync_run"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    by: Mapped[str] = mapped_column(String(120), default="")              # "" = the 15-minute timer
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    text: Mapped[str] = mapped_column(Text, default="")


class Order(Base):
    __tablename__ = "order_"
    __table_args__ = (UniqueConstraint("source", "source_ref"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("client.id"))
    source: Mapped[str] = mapped_column(String(40))            # where it was read from: odoo, sample, ...
    source_ref: Mapped[str] = mapped_column(String(80))        # its number there; kept only as a reference
    job_order: Mapped[str] = mapped_column(String(80), default="")
    salesperson: Mapped[str] = mapped_column(String(120), default="")
    delivery: Mapped[list] = mapped_column(JSON, default=list)
    delivery_date: Mapped[str] = mapped_column(String(40), default="")     # Odoo's Delivery Date (production deadline); "" = not entered
    read_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    checked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)   # quotation last compared with Odoo
    archived_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # taken off the active lists (issue #50)
    archived_by: Mapped[str] = mapped_column(String(120), default="")
    archived_reason: Mapped[str] = mapped_column(Text, default="")
    brief: Mapped[str] = mapped_column(Text, default="")                      # issue #86: the brief for the designer, from New project
    needed_by: Mapped[str] = mapped_column(String(40), default="")
    designer: Mapped[str] = mapped_column(String(120), default="")
    needs_layout: Mapped[bool] = mapped_column(Boolean, default=False)     # issue #102 / #103: the project has a Layout tab
    no_layout: Mapped[str] = mapped_column(String(120), default="")         # v5 N29: "No layout needed", by whom ("" = not marked)
    # issue #131: the client emails last read from Odoo, [dict(email, name)]; None = not read yet (an order from before #131)
    client_emails: Mapped[list | None] = mapped_column(JSON, nullable=True, default=None)
    client: Mapped[Client] = relationship()
    lines: Mapped[list["OrderLine"]] = relationship(order_by="OrderLine.no", cascade="all, delete-orphan")
    messages: Mapped[list["Message"]] = relationship(order_by="Message.id", cascade="all, delete-orphan")
    steps: Mapped[list["Step"]] = relationship(order_by="Step.id", cascade="all, delete-orphan")
    not_drawn: Mapped[list["NoDrawingLine"]] = relationship(order_by="NoDrawingLine.id", cascade="all, delete-orphan")
    added: Mapped[list["AddedLine"]] = relationship(order_by="AddedLine.id", cascade="all, delete-orphan")


class OrderLine(Base):
    __tablename__ = "order_line"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    no: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    qty: Mapped[float] = mapped_column(Float, default=1)
    questions: Mapped[list["Question"]] = relationship(order_by="Question.id", cascade="all, delete-orphan")
    drawing: Mapped["Drawing | None"] = relationship(cascade="all, delete-orphan", uselist=False)
    changes: Mapped[list["Change"]] = relationship(order_by="Change.id", cascade="all, delete-orphan")
    revisions: Mapped[list["Revision"]] = relationship(order_by="Revision.id", cascade="all, delete-orphan")
    sets: Mapped[list["ProductionSet"]] = relationship(order_by="ProductionSet.id", cascade="all, delete-orphan")
    marks: Mapped[list["Mark"]] = relationship(order_by="Mark.no", cascade="all, delete-orphan")
    areas: Mapped[list["LineArea"]] = relationship(order_by="LineArea.id", cascade="all, delete-orphan")
    keep: Mapped[bool] = mapped_column(Boolean, default=False)          # added back to the drawings on purpose: the no-drawing rule leaves it
    source_line: Mapped[str] = mapped_column(String(40), default="")    # the quotation line it is tied to (Odoo sale.order.line id); "" = not tied
    cancelled_by: Mapped[str] = mapped_column(String(120), default="")  # dropped from the quotation after issue: Cancelled stamp, left out of the set
    cancelled_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class NoDrawingLine(Base):
    """A quotation line that gets no drawing: bought-out items, services, installation, delivery (see nodrawing.py)."""
    __tablename__ = "no_drawing_line"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    name: Mapped[str] = mapped_column(Text)
    qty: Mapped[float] = mapped_column(Float, default=1)
    reason: Mapped[str] = mapped_column(String(120), default="")
    description: Mapped[str] = mapped_column(Text, default="")              # kept so the line can be added back to drawings
    no: Mapped[int] = mapped_column(Integer, default=0)                      # its former product number when it was removed; never reused
    by: Mapped[str] = mapped_column(String(120), default="")                 # who removed it ("" = set aside by the rule)
    # v5 N14 follow-up (Kushal 4-Dec-2026): Purchase "Mark ordered", kept on the desk only (never written to Odoo)
    ordered_by: Mapped[str] = mapped_column(String(120), default="")
    ordered_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AddedLine(Base):
    """A product added in the desk that is not in the quotation: the salesperson must update the quotation."""
    __tablename__ = "added_line"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    no: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text)
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Question(Base):
    __tablename__ = "question"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"))
    key: Mapped[str] = mapped_column(String(40))
    text: Mapped[str] = mapped_column(Text)
    options: Mapped[list] = mapped_column(JSON, default=list)
    answer: Mapped[str] = mapped_column(Text, default="")
    answered_by: Mapped[str] = mapped_column(String(120), default="")
    answered_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    since: Mapped[str] = mapped_column(String(20), default="")            # "update": asked after a desk update, not at the first read (#129)
    checked_by: Mapped[str] = mapped_column(String(120), default="")      # a description line answered "Something else": the hand check (#129)
    rejected: Mapped[str] = mapped_column(Text, default="")              # a size answer that is not a size: shown, the question asked again


class Message(Base):
    __tablename__ = "message"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    who: Mapped[str] = mapped_column(String(120))              # "desk" or the user's name
    text: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Drawing(Base):
    """One drawing of one order line. A preview until it is issued; each run of the engine replaces the preview."""
    __tablename__ = "drawing"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="preview")      # preview | failed | issued (issue is not built yet)
    engine_version: Mapped[str] = mapped_column(String(80), default="")
    spec: Mapped[dict] = mapped_column(JSON, default=dict)                   # the client specification the engine was given
    files: Mapped[dict] = mapped_column(JSON, default=dict)                  # pdf / dxf / png paths
    error: Mapped[str] = mapped_column(Text, default="")
    made_by: Mapped[str] = mapped_column(String(120), default="")
    made_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class User(Base):
    """A member of staff allowed into the desk. The list is ours; Google only proves who is signing in."""
    __tablename__ = "user_"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(20), default="drawing")      # admin | admin2 | drawing | coordinator | sales | production
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_sign_in: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    engines_dismissed: Mapped[str] = mapped_column(String(20), default="")   # the newer engine version whose notice they closed
    guide_dismissed: Mapped[bool] = mapped_column(Boolean, default=False)   # closed the dashboard's "New here? Read the guide" card
    tour_done: Mapped[bool] = mapped_column(Boolean, default=False)         # saw (or skipped) the first-time tour
    invited_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)   # last invitation email (issue #67)


class Finish(Base):
    """A shade in the finishes library."""
    __tablename__ = "finish"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)       # as written on orders, upper case
    kind: Mapped[str] = mapped_column(String(40), default="")          # laminate, fabric, edgeband, powder coat ...
    hex: Mapped[str] = mapped_column(String(7))
    source: Mapped[str] = mapped_column(String(40), default="")        # past drawings | catalogue | estimate | photo
    added_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Revision(Base):
    """An issued drawing. Never changed after it is written; a change is a new revision."""
    __tablename__ = "revision"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"))
    number: Mapped[str] = mapped_column(String(80))                    # Encore-Nov-2026-06-02
    rev: Mapped[str] = mapped_column(String(4))
    reason: Mapped[str] = mapped_column(Text, default="")
    engine_version: Mapped[str] = mapped_column(String(80), default="")
    spec: Mapped[dict] = mapped_column(JSON, default=dict)
    files: Mapped[dict] = mapped_column(JSON, default=dict)
    issued_by: Mapped[str] = mapped_column(String(120), default="")
    issued_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Change(Base):
    """A change request on one line: what was typed, how it was understood, and whether the user confirmed it."""
    __tablename__ = "change"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"))
    typed: Mapped[str] = mapped_column(Text)
    understood: Mapped[str] = mapped_column(Text, default="")
    values: Mapped[dict] = mapped_column(JSON, default=dict)           # what it sets on the specification
    status: Mapped[str] = mapped_column(String(20), default="asked")   # asked | confirmed | rejected | cannot
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Step(Base):
    """What happened to an order after drawing: issued, sent to the client, approved, released to production, completed.
    A log, never edited; the order's stage is worked out from it."""
    __tablename__ = "step"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    kind: Mapped[str] = mapped_column(String(20))      # issued | sent | approved | released | completed | reopened
    note: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class EngineRequest(Base):
    """A request for an addition or change to the engines, raised by a user when the engine cannot build something.
    The administrator approves or declines it here. Approval means "build this"; the built change is still
    approved separately in the approved-engines repository before any drawing can use it."""
    __tablename__ = "engine_request"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_ref: Mapped[str] = mapped_column(String(80), default="")
    product: Mapped[str] = mapped_column(Text, default="")
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="asked")   # asked | approved | declined | built
    asked_by: Mapped[str] = mapped_column(String(120), default="")
    asked_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    decided_by: Mapped[str] = mapped_column(String(120), default="")
    decided_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    option: Mapped[str] = mapped_column(String(4), default="")            # A: this client only (product file) | B: engine change
    group_key: Mapped[str] = mapped_column(String(200), default="")      # v5 N24: the same improvement asked again is one request
    cases: Mapped[list] = mapped_column(JSON, default=list)               # v5 N24: every product that needed it [{ref, no, text, by, at}]
    parts: Mapped[list] = mapped_column(JSON, default=list)               # v5 N24: the parts the AI built (parts list table)
    picture: Mapped[str] = mapped_column(Text, default="")                # v5 N24: the AI drawing's picture (path on the server)


class ChangeRequest(Base):
    """A change that needs an administrator's permission: a change after client approval (unlocks that drawing for one
    new revision), or a revision raise. The decision creates a task for the person who asked."""
    __tablename__ = "change_request"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))                        # after_approval | revision
    order_ref: Mapped[str] = mapped_column(String(80))
    line_no: Mapped[int] = mapped_column(Integer, default=0)
    product: Mapped[str] = mapped_column(Text, default="")
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="asked")     # asked | approved | rejected
    asked_by: Mapped[str] = mapped_column(String(120), default="")
    asked_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    decided_by: Mapped[str] = mapped_column(String(120), default="")
    decided_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")


class Task(Base):
    """Something a person has to do because of an administrator's decision (their request approved or rejected)."""
    __tablename__ = "task"
    id: Mapped[int] = mapped_column(primary_key=True)
    assignee: Mapped[str] = mapped_column(String(120))
    order_ref: Mapped[str] = mapped_column(String(80), default="")
    line_no: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(40), default="")          # engine:<id> | change:<id>
    status: Mapped[str] = mapped_column(String(10), default="open")      # open | done
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    done_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Photo(Base):
    """A photograph of a product, kept by product name so the same product shows it on every order."""
    __tablename__ = "photo"
    id: Mapped[int] = mapped_column(primary_key=True)
    product: Mapped[str] = mapped_column(String(200), unique=True)     # product name, lower case
    path: Mapped[str] = mapped_column(Text)
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class ClientAction(Base):
    """What staff did with a client's answer on one issued drawing (issue #34): applied the change (sent to the change
    panel), re-issued the next revision, replied, or rejected. Replies and rejections are shown to the client on the portal."""
    __tablename__ = "client_action"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    approval_id: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20))                       # applied | reissued | reply | reject | decision | answered (v5 N30)
    text: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class QuoteVersion(Base):
    """A saved copy of the quotation's lines each time Odoo shows a difference (version 1 = as first read)."""
    __tablename__ = "quote_version"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    n: Mapped[int] = mapped_column(Integer, default=1)
    lines: Mapped[list] = mapped_column(JSON, default=list)             # [dict(ref, name, description, qty, price, no_drawing)]
    why: Mapped[str] = mapped_column(String(40), default="")            # first read | webhook | project opened | check now | nightly
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class QuoteChange(Base):
    """One difference between two quotation versions, with what it means for the product's drawing at its stage
    (UI_BRIEF, quotation change rules) and how it was handled."""
    __tablename__ = "quote_change"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    version: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(20))                       # added | dropped | qty | spec | price
    line_ref: Mapped[str] = mapped_column(String(40), default="")
    line_no: Mapped[int] = mapped_column(Integer, default=0)            # the desk product, 0 = none yet
    name: Mapped[str] = mapped_column(Text, default="")
    before: Mapped[dict] = mapped_column(JSON, default=dict)
    after: Mapped[dict] = mapped_column(JSON, default=dict)
    stage: Mapped[str] = mapped_column(String(20), default="")          # not drawn | drawn | issued | approved | production
    status: Mapped[str] = mapped_column(String(20), default="open")     # open | handled | ignored
    handled_by: Mapped[str] = mapped_column(String(120), default="")
    handled_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class ProductionSet(Base):
    """The production (or subcontractor) drawings of one product, made from one issued revision."""
    __tablename__ = "production_set"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"))
    revision_id: Mapped[int] = mapped_column(ForeignKey("revision.id"))
    kind: Mapped[str] = mapped_column(String(20))                      # PRODUCTION | VENDOR
    files: Mapped[list] = mapped_column(JSON, default=list)            # [dict(title, pdf, pages, name)]
    details: Mapped[dict] = mapped_column(JSON, default=dict)          # job order no., date, deadline
    engine_version: Mapped[str] = mapped_column(String(80), default="")
    made_by: Mapped[str] = mapped_column(String(120), default="")
    made_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    prod_no: Mapped[int] = mapped_column(Integer, default=1)              # P1, P2 ...: a released set changed later becomes the next P
    spec: Mapped[dict] = mapped_column(JSON, default=dict)               # the specification it was drawn from ({} = the revision's, older sets)
    released_by: Mapped[str] = mapped_column(String(120), default="")    # released to the shop floor ("" = not yet)
    released_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    joinery: Mapped[bool] = mapped_column(Boolean, default=False)        # joinery sheet + drilling list asked for (engines v20, 30-Nov-2026)
    drilling: Mapped[str] = mapped_column(Text, default="")              # the drilling list Excel ("" = none)
    drilling_note: Mapped[str] = mapped_column(Text, default="")         # holes counted, or why it could not be made


class ProdBatch(Base):
    """v5 N23 (mockup v5, Quotation > Production): a production set, picked from the approved drawings of a quotation (S1, S2 ...).
    Holds what the engines made for the products in it: the complete BOM, a BOM per product, the cutting diagrams, the panel
    and board labels; the production and department drawings are the products' own production sets. revs = {product no:
    revision id} it was made from: when a product has a newer revision the set is flagged to be made again (redo)."""
    __tablename__ = "prod_batch"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    no: Mapped[int] = mapped_column(Integer, default=1)
    revs: Mapped[dict] = mapped_column(JSON, default=dict)
    files: Mapped[dict] = mapped_column(JSON, default=dict)             # {complete_bom, product_bom: {no: path}, cutting, labels, boardlabels}
    errors: Mapped[dict] = mapped_column(JSON, default=dict)            # {part: reason} for what could not be made
    note: Mapped[str] = mapped_column(Text, default="")
    made_by: Mapped[str] = mapped_column(String(120), default="")
    made_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class ProdChange(Base):
    """A construction change on a product's production drawing (screen 11): frame, supports, joinery, hardware placement,
    edge band, cut sizes. Allowed only when the client drawing stays exactly as approved. Before release it changes the
    current P; after release it needs an administrator (P1 -> P2) and production gets a stop alert."""
    __tablename__ = "prod_change"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"))
    set_id: Mapped[int] = mapped_column(Integer, default=0)              # the production set it was asked on
    marker: Mapped[int] = mapped_column(Integer, default=0)
    typed: Mapped[str] = mapped_column(Text)
    said: Mapped[str] = mapped_column(Text, default="")
    answer: Mapped[str] = mapped_column(Text, default="")
    values: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="")          # answer | cannot | refused | failed | trial | accepted | undone | asked | approved | rejected
    reason: Mapped[str] = mapped_column(Text, default="")
    spec: Mapped[dict] = mapped_column(JSON, default=dict)               # the production specification with the change
    files: Mapped[list] = mapped_column(JSON, default=list)              # the trial production set
    bom: Mapped[list] = mapped_column(JSON, default=list)                # BOM effect lines: [dict(item, before, after)]
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Mark(Base):
    """A numbered marker a user placed on a drawing, to point at a part when describing a change. Numbers run on per product."""
    __tablename__ = "mark"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"))
    shown: Mapped[str] = mapped_column(String(40))                    # which sheet: r<revision id>, or d<time of the preview>
    no: Mapped[int] = mapped_column(Integer)
    x: Mapped[float] = mapped_column(Float)                           # position on the sheet, per cent of its width and height
    y: Mapped[float] = mapped_column(Float)
    label: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    turn_id: Mapped[int] = mapped_column(Integer, default=0)            # issue #82: the AI message it went out with (0 = a chip not sent yet)
    client_no: Mapped[int] = mapped_column(Integer, default=0)          # issue #94: the number the client saw (1, 2, 3 in their request); 0 = staff marker / old data
    ask_id: Mapped[int] = mapped_column(Integer, default=0)             # issue #94: the client's change request (approval record) it was sent with
    decision: Mapped[str] = mapped_column(String(20), default="")          # v5 N12: "" | accepted | edited | not; v5 N30: partly | rejected | recommend
    decision_text: Mapped[str] = mapped_column(Text, default="")          # v5 N12: the point as edited by Encore
    decided_by: Mapped[str] = mapped_column(String(120), default="")


class Review(Base):
    """Someone looked at a drawing in the viewer, its automatic checks passed, and they marked it ready to issue.
    Tied to the exact drawing shown (key d<time of the preview>): a redraw needs a new check."""
    __tablename__ = "review"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"))
    shown: Mapped[str] = mapped_column(String(40))
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class ProdPreview(Base):
    """A production drawing made only to look at, before the real production set exists. Job order and deadline are
    placeholders (JO-[NO.], [DATE]) until they are known. Never issued, never sent to production."""
    __tablename__ = "prod_preview"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"))
    shown: Mapped[str] = mapped_column(String(40))                    # the client drawing it was made from
    pdf: Mapped[str] = mapped_column(Text, default="")
    pages: Mapped[int] = mapped_column(Integer, default=1)
    error: Mapped[str] = mapped_column(Text, default="")
    engine_version: Mapped[str] = mapped_column(String(80), default="")
    made_by: Mapped[str] = mapped_column(String(120), default="")
    made_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class BuildAck(Base):
    """v5 N20: an answer to one item of the hidden build check of a drawing. Amber items are confirmed by the designer; a red
    item is kept as it is only by Kushal or Sushil. An answer holds for the drawing made at drawing_at (a redraw asks again)."""
    __tablename__ = "build_ack"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"))
    drawing_at: Mapped[str] = mapped_column(String(40), default="")
    key: Mapped[str] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(20), default="confirmed")       # confirmed (amber) | kept (red, admin)
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class HelpAsk(Base):
    """v5 N13: "I'm not sure" -> Ask someone. A person drawing asks Kushal or Sushil about a question or a build-check item of
    one product; the answer comes back to the product's chat."""
    __tablename__ = "help_ask"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_ref: Mapped[str] = mapped_column(String(80))
    line_no: Mapped[int] = mapped_column(default=0)
    about: Mapped[str] = mapped_column(String(220), default="")              # q:<question id> | b:<build-check key>
    topic: Mapped[str] = mapped_column(Text, default="")                    # the question or check, as shown
    note: Mapped[str] = mapped_column(Text, default="")
    asked_by: Mapped[str] = mapped_column(String(120), default="")
    asked_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    answer: Mapped[str] = mapped_column(Text, default="")
    answered_by: Mapped[str] = mapped_column(String(120), default="")
    answered_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PortalMessage(Base):
    """v5 N21: the general conversation between the client and Encore on one quotation (not about one drawing). The client
    writes on the portal (Messages); Encore answers on the desk (Client approval)."""
    __tablename__ = "portal_message"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    side: Mapped[str] = mapped_column(String(10), default="client")       # client | encore
    who: Mapped[str] = mapped_column(String(200), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class OrderConfirm(Base):
    """v5 N22: the client's order on a quotation: a purchase order (number and file), or the quotation accepted as it is.
    Given on the portal (then Encore accepts it) or recorded by Encore with proof. Accepted = locked: after that a change is
    only by a request that the other side accepts or declines (OrderChange)."""
    __tablename__ = "order_confirm"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    how: Mapped[str] = mapped_column(String(20), default="po")             # po | accept
    po_number: Mapped[str] = mapped_column(String(120), default="")
    file: Mapped[str] = mapped_column(Text, default="")
    file_name: Mapped[str] = mapped_column(Text, default="")
    side: Mapped[str] = mapped_column(String(10), default="client")         # client (portal) | encore (recorded)
    by: Mapped[str] = mapped_column(String(200), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    status: Mapped[str] = mapped_column(String(20), default="waiting")      # waiting | accepted | declined
    accepted_by: Mapped[str] = mapped_column(String(120), default="")
    accepted_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")


class OrderChange(Base):
    """v5 N22: a change asked to a locked order, by the client (portal) or by Encore; the other side accepts or declines."""
    __tablename__ = "order_change"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    side: Mapped[str] = mapped_column(String(10), default="client")
    by: Mapped[str] = mapped_column(String(200), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    status: Mapped[str] = mapped_column(String(20), default="asked")        # asked | accepted | declined
    answered_by: Mapped[str] = mapped_column(String(200), default="")


class AiTurn(Base):
    """One request to the AI change assistant on one product: what was typed, what it answered or proposed, and for a
    proposed change the trial drawing the engine made from it (never shown as the drawing until someone accepts it)."""
    __tablename__ = "ai_turn"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"))
    shown: Mapped[str] = mapped_column(String(40), default="")          # the drawing it was asked on (d<time> / r<id>)
    typed: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(20))                       # change | answer | cannot
    said: Mapped[str] = mapped_column(Text, default="")                  # the change in plain words
    answer: Mapped[str] = mapped_column(Text, default="")
    values: Mapped[dict] = mapped_column(JSON, default=dict)             # what it sets in the product file
    status: Mapped[str] = mapped_column(String(20), default="")         # answer | cannot | trial | failed | accepted | undone | withdrawn
    spec: Mapped[dict] = mapped_column(JSON, default=dict)               # the trial specification
    files: Mapped[dict] = mapped_column(JSON, default=dict)              # the trial drawing (pdf, png, parts, checks)
    error: Mapped[str] = mapped_column(Text, default="")                 # why the engine refused the trial
    engine_version: Mapped[str] = mapped_column(String(80), default="")
    change_id: Mapped[int] = mapped_column(Integer, default=0)           # the confirmed change made on Accept
    parts: Mapped[list] = mapped_column(JSON, default=list)              # issue #82: one line per marker / typed text of one send
                                                                         # [dict(marker, typed, kind, said, values, answer, dropped)]
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class BridgeJob(Base):
    """An AI bridge drawing (issue #95): what the engine cannot draw, or drew differently from the request, drawn by the AI
    as a "blocks" product file that the approved engine draws on Encore's sheet. Asks first when unsure; draws only when
    the questions are answered or the user says "go with your assumptions"."""
    __tablename__ = "bridge_job"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"))
    kind: Mapped[str] = mapped_column(String(10), default="change")      # change (on an engine product) | new (a whole product)
    request: Mapped[str] = mapped_column(Text, default="")
    questions: Mapped[list] = mapped_column(JSON, default=list)          # [dict(text, options, answer, assumed)]
    assumptions: Mapped[list] = mapped_column(JSON, default=list)        # ["I'll keep the plinth at 100", ...]
    status: Mapped[str] = mapped_column(String(20), default="asking")    # asking | ready | drawn | failed | cancelled
    said: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    spec: Mapped[dict] = mapped_column(JSON, default=dict)               # the blocks product file the engine drew
    files: Mapped[dict] = mapped_column(JSON, default=dict)
    auto: Mapped[list] = mapped_column(JSON, default=list)               # the automatic checks [dict(title, ok, note)]
    request_id: Mapped[int] = mapped_column(Integer, default=0)          # the engine request filed for it
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class SketchRead(Base):
    """"Read this sketch" (issue #95 sketch to drawing, built on the drawing page as #103 part 6): the AI reads a client's sketch
    (a reference picture, #72) for one product: read -> ask -> confirm -> draw (engine product file, or a bridge drawing) ->
    compare (every size read from the sketch ticked off against the drawing before it can be issued)."""
    __tablename__ = "sketch_read"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"), index=True)
    reference_id: Mapped[int] = mapped_column(Integer, default=0)        # the client reference it was read from
    lines: Mapped[list] = mapped_column(JSON, default=list)              # what was read: [dict(text, value, unclear, fixed_by)]
    questions: Mapped[list] = mapped_column(JSON, default=list)          # [dict(text, options, answer)]
    assumptions: Mapped[list] = mapped_column(JSON, default=list)        # from Encore's standards, shown as "assumed"
    engine: Mapped[bool] = mapped_column(Boolean, default=False)         # the engine's product file can show it all
    summary: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="asking")    # asking | confirm | confirmed | drawn | failed | cancelled
    route: Mapped[str] = mapped_column(String(10), default="")           # engine | bridge (when drawn)
    turn_id: Mapped[int] = mapped_column(Integer, default=0)             # the AI change (engine route)
    job_id: Mapped[int] = mapped_column(Integer, default=0)              # the bridge request (bridge route)
    ticks: Mapped[dict] = mapped_column(JSON, default=dict)              # line index -> "drawing" (found on it) | name of who ticked
    error: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Layout(Base):
    """A project's furniture layout (issues #102 / #103): the client's floor plan as read (walls, doors, windows, columns,
    beams, rooms), then rooms and site sizes, the brief per room, the furniture, approval. One row per revision."""
    __tablename__ = "layout"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"), index=True)
    rev: Mapped[str] = mapped_column(String(4), default="A")
    status: Mapped[str] = mapped_column(String(20), default="plan")      # plan | rooms | brief | furniture | approval | sent | approved | changes
    source_kind: Mapped[str] = mapped_column(String(10), default="")     # dwg | dxf | sketch
    reference_id: Mapped[int] = mapped_column(Integer, default=0)        # the client's file, kept as a client reference (#72)
    dxf_path: Mapped[str] = mapped_column(Text, default="")              # the .dxf read (converted from the .dwg when it was one)
    plan: Mapped[dict] = mapped_column(JSON, default=dict)
    questions: Mapped[list] = mapped_column(JSON, default=list)          # [dict(key, text, options, answer)]
    plan_ok: Mapped[bool] = mapped_column(Boolean, default=False)        # the designer confirmed the plan as read
    site: Mapped[dict] = mapped_column(JSON, default=dict)               # Kushal 06-Dec-2026: ceiling, lift_w/d/h, door_w (mm), wheelchair
    furn_flags: Mapped[dict] = mapped_column(JSON, default=dict)         # step 4: dict(flags=[red flags], snapshot=what it was suggested from)
    unverified_ok: Mapped[bool] = mapped_column(Boolean, default=False)  # step 5: "sizes not site-verified: the client's sizes are used" ticked
    designer_ok: Mapped[str] = mapped_column(String(120), default="")    # step 5: who approved as designer ("" = not yet)
    designer_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    designer_fp: Mapped[str] = mapped_column(String(64), default="")     # what was approved; a later change voids the approval
    kushal_ok: Mapped[str] = mapped_column(String(120), default="")      # Kushal's approval
    kushal_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    kushal_fp: Mapped[str] = mapped_column(String(64), default="")
    sent_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)   # sent to the client on the portal
    sent_by: Mapped[str] = mapped_column(String(120), default="")
    sent_pdf: Mapped[str] = mapped_column(Text, default="")              # the PDF the client sees (as approved inside)
    client_ok: Mapped[str] = mapped_column(String(200), default="")      # the client's approval: name (designation), email; "" = not yet
    client_email: Mapped[str] = mapped_column(String(200), default="")
    client_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    client_asks: Mapped[list] = mapped_column(JSON, default=list)        # the client's change requests: [dict(at, by, email, note, marks)]
    error: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class LayoutRoom(Base):
    """One room of a layout (issues #102 / #103, steps 2 and 3): the client's size as read from the plan, the site size
    (measured on site, editable any time; it replaces the client size), whether it was site-verified, and the brief for the
    room (one line per item, e.g. "24 linear workstations 1200 x 600"). Every change is kept in LayoutRoomLog."""
    __tablename__ = "layout_room"
    id: Mapped[int] = mapped_column(primary_key=True)
    layout_id: Mapped[int] = mapped_column(ForeignKey("layout.id"), index=True)
    room: Mapped[int] = mapped_column(Integer, default=0)                # the room's id in Layout.plan["rooms"]
    name: Mapped[str] = mapped_column(String(80), default="")
    client_w: Mapped[int | None] = mapped_column(Integer, nullable=True)  # mm, from the client's plan (None = not known)
    client_l: Mapped[int | None] = mapped_column(Integer, nullable=True)
    site_w: Mapped[int | None] = mapped_column(Integer, nullable=True)    # mm, measured on site (None = not measured)
    site_l: Mapped[int | None] = mapped_column(Integer, nullable=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)       # site-verified
    verified_by: Mapped[str] = mapped_column(String(120), default="")
    verified_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    brief: Mapped[list] = mapped_column(JSON, default=list)              # [dict(text, qty, what, sizes, ask)] one per line
    order: Mapped[int] = mapped_column(Integer, default=0)


class LayoutRoomLog(Base):
    """Every change to a room of a layout: who, when, old -> new (site sizes against the client's, names, briefs)."""
    __tablename__ = "layout_room_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("layout_room.id"), index=True)
    field: Mapped[str] = mapped_column(String(40), default="")
    old: Mapped[str] = mapped_column(Text, default="")
    new: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Standard(Base):
    """One standard (issues #102 / #103): a furniture size (L / D / H lists in mm), a planning clearance or a strength limit
    (value, preferred). Read by the layout tool and the AI; edited by the administrators on the Standards page."""
    __tablename__ = "standard"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(12), default="size")       # size | clearance | limit
    key: Mapped[str] = mapped_column(String(40), unique=True)
    item: Mapped[str] = mapped_column(Text, default="")
    l: Mapped[str] = mapped_column(String(120), default="")
    d: Mapped[str] = mapped_column(String(120), default="")
    h: Mapped[str] = mapped_column(String(120), default="")
    value: Mapped[int | None] = mapped_column(Integer, nullable=True)
    preferred: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    order: Mapped[int] = mapped_column(Integer, default=0)
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)     # ticked by Kushal; until then a draft
    changed_by: Mapped[str] = mapped_column(String(120), default="")
    changed_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class LibraryProduct(Base):
    """v5 N28: one product of the Product library, read from Odoo (product.template, saleable). Read only: Odoo is never written.
    Sizes and the space a product needs come from Standards (std_key), never typed here."""
    __tablename__ = "library_product"
    id: Mapped[int] = mapped_column(primary_key=True)
    odoo_id: Mapped[int] = mapped_column(Integer, unique=True)
    name: Mapped[str] = mapped_column(Text, default="")
    code: Mapped[str] = mapped_column(String(120), default="")
    category: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    std_key: Mapped[str] = mapped_column(String(40), default="")
    photo: Mapped[str] = mapped_column(Text, default="")                 # path of the photo file, "" when Odoo has none
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    synced_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class StandardLog(Base):
    """Every change on the Standards page: who, when, which field, old -> new."""
    __tablename__ = "standard_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    standard_id: Mapped[int] = mapped_column(Integer, default=0)
    item: Mapped[str] = mapped_column(Text, default="")
    field: Mapped[str] = mapped_column(String(20), default="")
    old: Mapped[str] = mapped_column(Text, default="")
    new: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class LayoutItem(Base):
    """One piece of furniture on a layout (issues #102 / #103, step 4), placed from a line of its room's brief.
    x, y: the footprint's lower-left corner in the plan's drawing (mm); rot: the side its front / chair space faces
    (0 = up the drawing, 90 = right, 180 = down, 270 = left). custom: not a standard size (reason says why)."""
    __tablename__ = "layout_item"
    id: Mapped[int] = mapped_column(primary_key=True)
    layout_id: Mapped[int] = mapped_column(ForeignKey("layout.id"), index=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("layout_room.id"), index=True)
    line: Mapped[int] = mapped_column(Integer, default=0)                # index of the brief line it comes from
    n: Mapped[int] = mapped_column(Integer, default=1)                   # 1 .. the line's quantity
    std_key: Mapped[str] = mapped_column(String(40), default="")
    kind: Mapped[str] = mapped_column(String(20), default="")
    name: Mapped[str] = mapped_column(String(120), default="")
    L: Mapped[int] = mapped_column(Integer, default=0)
    D: Mapped[int] = mapped_column(Integer, default=0)
    H: Mapped[int] = mapped_column(Integer, default=0)
    custom: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str] = mapped_column(Text, default="")
    x: Mapped[float] = mapped_column(Float, default=0)
    y: Mapped[float] = mapped_column(Float, default=0)
    rot: Mapped[int] = mapped_column(Integer, default=0)
    placed: Mapped[bool] = mapped_column(Boolean, default=False)
    by_hand: Mapped[bool] = mapped_column(Boolean, default=False)        # moved or turned by the designer
    flags: Mapped[list] = mapped_column(JSON, default=list)              # notes (strength, under the desks)
    block: Mapped[list] = mapped_column(JSON, default=list)              # unsafe sizes: [dict(level, text, safe)]


class LineArea(Base):
    """Where a product goes, when the client asks: several areas, each with a quantity, adding up to the product's qty.
    Printed in the sheet's Area field. No rows = the Area field stays as the quotation line has it (or blank)."""
    __tablename__ = "line_area"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("order_line.id"))
    area: Mapped[str] = mapped_column(Text)
    qty: Mapped[float] = mapped_column(Float, default=1)
    by: Mapped[str] = mapped_column(String(120), default="")


class ProductionFile(Base):
    """A file the approved engines made for production of the whole order: the bill of material (Excel) with its cut list.
    panel_saw: made with the panel-saw cutting rules (4 mm saw cut, cut sizes, grain, optimised boards)."""
    __tablename__ = "production_file"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    kind: Mapped[str] = mapped_column(String(20), default="bom")
    panel_saw: Mapped[bool] = mapped_column(Boolean, default=False)
    path: Mapped[str] = mapped_column(Text, default="")
    name: Mapped[str] = mapped_column(Text, default="")
    revisions: Mapped[str] = mapped_column(Text, default="")             # the issued drawings it was made from
    summary: Mapped[str] = mapped_column(Text, default="")               # board labels (issue #61): "12 boards · 18 mm MDF: 8 · ..."
    engine_version: Mapped[str] = mapped_column(String(80), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    made_by: Mapped[str] = mapped_column(String(120), default="")
    made_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class PortalAccess(Base):
    """Who may sign in to the client portal for one order. Only these emails can; CC addresses and forwarded mails cannot.
    can_approve: approve drawings; otherwise view and comment. Every addition and removal is logged in the conversation."""
    __tablename__ = "portal_access"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    email: Mapped[str] = mapped_column(String(200))
    name: Mapped[str] = mapped_column(String(200), default="")
    can_approve: Mapped[bool] = mapped_column(Boolean, default=False)
    added_by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class EmailLog(Base):
    """An email sent (or tried) to the client from the Issue screen."""
    __tablename__ = "email_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    kind: Mapped[str] = mapped_column(String(20), default="first")
    to: Mapped[str] = mapped_column(Text, default="")
    cc: Mapped[str] = mapped_column(Text, default="")
    subject: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")
    attachment: Mapped[str] = mapped_column(Text, default="")            # file name of the combined PDF, "" = none
    error: Mapped[str] = mapped_column(Text, default="")                 # "" = sent
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class MailSend(Base):
    """Every email the desk sends or tries to send, from any screen (issue #128): to whom, what kind, sent or the reason it
    failed. Shown in Settings (Email check) and, for sign-in codes, on the Issue tab's portal access list. A sign-in code
    itself is never stored: its subject is kept with the code masked."""
    __tablename__ = "mail_send"
    id: Mapped[int] = mapped_column(primary_key=True)
    to: Mapped[str] = mapped_column(Text, default="")
    subject: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(40), default="")           # sign-in code | approval code | test | other
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str] = mapped_column(Text, default="")                 # "" = sent
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Approval(Base):
    """The client's answer on one issued drawing (decision 11): approved, or changes asked. Recorded by staff when the
    client replied by email or phone (the portal records its own later, code-verified). Kept with the fingerprint of
    the exact PDF approved. An approval locks that drawing for the client."""
    __tablename__ = "approval"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("order_.id"))
    revision_id: Mapped[int] = mapped_column(ForeignKey("revision.id"))
    outcome: Mapped[str] = mapped_column(String(20))                    # approved | changes
    name: Mapped[str] = mapped_column(String(200), default="")
    designation: Mapped[str] = mapped_column(String(200), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    how: Mapped[str] = mapped_column(String(40), default="")            # email | phone | signed PDF | portal
    on: Mapped[str] = mapped_column(String(20), default="")             # the date the client gave it
    note: Mapped[str] = mapped_column(Text, default="")
    proof: Mapped[str] = mapped_column(Text, default="")                # attached mail / signed PDF (path)
    proof_name: Mapped[str] = mapped_column(Text, default="")
    pdf_sha256: Mapped[str] = mapped_column(String(64), default="")
    ip: Mapped[str] = mapped_column(String(60), default="")
    code_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    decision: Mapped[str] = mapped_column(String(20), default="")          # v5 N30: a request without markers, decided as one point
    decision_text: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[str] = mapped_column(String(120), default="")


class Enquiry(Base):
    """v6 N1 (desk #257, ERP plan phase 1, Kushal 9-Dec-2026): an enquiry before any Odoo quotation exists. Starts from the
    client's own files (CAD plans, BOQs, sketches, photos, site sizes); the Requirement List (N5) is read from them.
    client_id links the desk's client copy when the name matches; a new client is kept here only (never written to Odoo
    from this record: the Odoo lead comes with N7)."""
    __tablename__ = "enquiry"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True)            # ENQ-2026-0001
    client_id: Mapped[int | None] = mapped_column(ForeignKey("client.id"), nullable=True)
    client_name: Mapped[str] = mapped_column(String(200), default="")
    contact: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(80), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    site: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(20), default="office")          # office | boq | custom | oem | trading
    notes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="new")           # new (N1); reading, list, confirmed, quoted come later
    list_rev: Mapped[int] = mapped_column(Integer, default=0)
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    files: Mapped[list["EnquiryFile"]] = relationship(order_by="EnquiryFile.id", cascade="all, delete-orphan")


class EnquiryFile(Base):
    """v6 N1: one client file of an enquiry, kept exactly as received (Inputs/). Removed files are only marked."""
    __tablename__ = "enquiry_file"
    id: Mapped[int] = mapped_column(primary_key=True)
    enquiry_id: Mapped[int] = mapped_column(ForeignKey("enquiry.id"), index=True)
    name: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(10), default="")               # image | photo | pdf | cad | sheet
    path: Mapped[str] = mapped_column(Text, default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    removed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    removed_by: Mapped[str] = mapped_column(String(120), default="")


class ReqLine(Base):
    """v6 N3 (desk #259): one line of an enquiry's Requirement List, read from a client file (rules first, AI only where
    the rules can't). kind item = something to supply; term = a tender or BOQ condition to accept or except.
    tag stays to_confirm until the salesperson confirms the list (N5). flags: plain-words checks on this line."""
    __tablename__ = "req_line"
    id: Mapped[int] = mapped_column(primary_key=True)
    enquiry_id: Mapped[int] = mapped_column(ForeignKey("enquiry.id"), index=True)
    rev: Mapped[int] = mapped_column(Integer, default=0)
    no: Mapped[int] = mapped_column(Integer, default=0)                   # order on the list
    kind: Mapped[str] = mapped_column(String(10), default="item")         # item | term
    area: Mapped[str] = mapped_column(String(200), default="")
    serial: Mapped[str] = mapped_column(String(40), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    size: Mapped[str] = mapped_column(String(120), default="")
    unit: Mapped[str] = mapped_column(String(40), default="")
    qty: Mapped[float | None] = mapped_column(Float, nullable=True)
    file_id: Mapped[int | None] = mapped_column(ForeignKey("enquiry_file.id"), nullable=True)
    where: Mapped[str] = mapped_column(String(200), default="")           # "Sheet BOH & Staff, row 12"
    picture: Mapped[str] = mapped_column(Text, default="")
    flags: Mapped[list] = mapped_column(JSON, default=list)
    tag: Mapped[str] = mapped_column(String(20), default="to_confirm")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    # v6 N5 (#261): the salesperson's decisions on the line
    model: Mapped[str] = mapped_column(Text, default="")                   # Encore model or bought-out product, from Products
    product_id: Mapped[int | None] = mapped_column(ForeignKey("library_product.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")                    # answer to the checks, or the term's wording
    checked: Mapped[bool] = mapped_column(Boolean, default=False)          # the line's checks were looked at
    removed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    by: Mapped[str] = mapped_column(String(120), default="")
    cost: Mapped[float | None] = mapped_column(Float, nullable=True)      # v6 N9: factory cost per unit (purchase price for bought-out)
    cost_how: Mapped[str] = mapped_column(String(120), default="")        # where the cost came from: calculator, drawing BOM, vendor rate...
    # v6 N9 part 3 (#299): the breakdown when the cost came from the drawing's engine BOM: dict(drawing, rev, lines, opens, estimates)
    cost_detail: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)


class ReqListRev(Base):
    """v6 N5 (#261): a confirmed Requirement List, kept as it was confirmed (Rev 1, 2...), for comparing and for what
    the drawings were made from."""
    __tablename__ = "req_list_rev"
    id: Mapped[int] = mapped_column(primary_key=True)
    enquiry_id: Mapped[int] = mapped_column(ForeignKey("enquiry.id"), index=True)
    rev: Mapped[int] = mapped_column(Integer, default=1)
    lines: Mapped[list] = mapped_column(JSON, default=list)
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Rate(Base):
    """v6 N8 (desk #264): one rate used for costing: a board, edge band, hardware item, MS and powder coat, machine or
    labour time, site cost, or a margin rule. placeholder = not yet Kushal's real rate. Rates are never deleted."""
    __tablename__ = "rate"
    id: Mapped[int] = mapped_column(primary_key=True)
    group: Mapped[str] = mapped_column(String(60), default="")
    key: Mapped[str] = mapped_column(String(60), unique=True)              # used by the costing rules, never shown
    name: Mapped[str] = mapped_column(Text, default="")
    unit: Mapped[str] = mapped_column(String(20), default="")
    rate: Mapped[float] = mapped_column(Float, default=0)
    placeholder: Mapped[bool] = mapped_column(Boolean, default=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    changed_by: Mapped[str] = mapped_column(String(120), default="")
    changed_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class RateChange(Base):
    """v6 N8: the history of a rate. A costing keeps the rates it was made with."""
    __tablename__ = "rate_change"
    id: Mapped[int] = mapped_column(primary_key=True)
    rate_id: Mapped[int] = mapped_column(ForeignKey("rate.id"), index=True)
    old: Mapped[float | None] = mapped_column(Float, nullable=True)
    new: Mapped[float] = mapped_column(Float, default=0)
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Costing(Base):
    """v6 N9 (desk #265): an approved costing of one BOQ revision, kept as approved with the rates it used. A BOQ change
    after approval makes it out of date (boq_rev no longer the latest)."""
    __tablename__ = "costing"
    id: Mapped[int] = mapped_column(primary_key=True)
    enquiry_id: Mapped[int] = mapped_column(ForeignKey("enquiry.id"), index=True)
    boq_rev: Mapped[int] = mapped_column(Integer, default=0)
    lines: Mapped[list] = mapped_column(JSON, default=list)
    rates: Mapped[dict] = mapped_column(JSON, default=dict)
    totals: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="approved")     # approved | waiting (needs the second approval)
    approved_by: Mapped[str] = mapped_column(String(120), default="")
    second_by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class EnqQuote(Base):
    """v6 N10 (desk #266): one sent or drafted version of an enquiry's quotation. The quotation number stays; Ref goes
    1, 2, 3... with each version (Kushal 4-Dec-2026). data = what the PDF was made from, kept as sent."""
    __tablename__ = "enq_quote"
    id: Mapped[int] = mapped_column(primary_key=True)
    enquiry_id: Mapped[int] = mapped_column(ForeignKey("enquiry.id"), index=True)
    number: Mapped[str] = mapped_column(String(40), default="")
    ref: Mapped[int] = mapped_column(Integer, default=1)
    date: Mapped[str] = mapped_column(String(20), default="")
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    pdf: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="draft")     # draft | sent | accepted | changes
    sent_to: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    answer: Mapped[str] = mapped_column(Text, default="")                # the client's acceptance or change request
    # v6 N10 part 2 (#266): the client answers online from the link in the quotation email
    answer_by: Mapped[str] = mapped_column(String(200), default="")      # "client: name <email>" online, else the staff member who recorded it
    answer_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    seen_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)   # staff opened the online answer


class QuoteEdit(Base):
    """v6 (Kushal 11-Dec-2026): one change on a quotation draft, or a note: the quotation's chatter. Staff change quantity,
    description and picture themselves (logged, with undo). A rate below the list price, every discount and a list price
    change wait for Kushal or Sushil (status waiting -> approved / rejected); they change these directly.
    item = the line's place on the quotation (0, 1...), -1 for the whole quotation. old / new = the values before and after."""
    __tablename__ = "quote_edit"
    id: Mapped[int] = mapped_column(primary_key=True)
    quote_id: Mapped[int] = mapped_column(ForeignKey("enq_quote.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="note")        # qty | text | picture | rate | discount | price | note
    item: Mapped[int] = mapped_column(Integer, default=-1)
    old: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)
    new: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)
    note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(12), default="done")      # done | waiting | approved | rejected | withdrawn | undone
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)
    decided_by: Mapped[str] = mapped_column(String(120), default="")
    decided_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StoredFile(Base):
    """A file the desk keeps in the private storage bucket (storage.py): where it was made on the desk's disk, and its
    name in the bucket. The disk copy is only a working copy; the bucket copy is the one kept."""
    __tablename__ = "stored_file"
    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(String(600), unique=True)          # the local path recorded in the drawing / revision
    key: Mapped[str] = mapped_column(Text)                                # its name in the bucket
    size: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class FileLog(Base):
    """Every view and download of a kept file, by staff or by a client on the portal (brief: log every view, download, approval)."""
    __tablename__ = "file_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    who: Mapped[str] = mapped_column(String(200), default="")             # staff name, or the client's email
    side: Mapped[str] = mapped_column(String(10), default="desk")         # desk | portal
    action: Mapped[str] = mapped_column(String(20), default="view")       # view | download
    name: Mapped[str] = mapped_column(Text, default="")                   # the file name shown
    key: Mapped[str] = mapped_column(Text, default="")                    # bucket name, "" = served from the desk's disk
    order_id: Mapped[int] = mapped_column(Integer, default=0)
    ip: Mapped[str] = mapped_column(String(60), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


class PortalCode(Base):
    """A one-time 6-digit code emailed to a client on the portal: to sign in, or to approve drawings (decision 11).
    Only its fingerprint is kept. Valid 10 minutes, 5 tries, used once."""
    __tablename__ = "portal_code"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200))
    purpose: Mapped[str] = mapped_column(String(20), default="signin")   # signin | approve
    order_id: Mapped[int] = mapped_column(Integer, default=0)             # approve: the order it is for
    code_hash: Mapped[str] = mapped_column(String(64))
    expires: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    tries: Mapped[int] = mapped_column(Integer, default=0)
    used: Mapped[bool] = mapped_column(Boolean, default=False)
    ip: Mapped[str] = mapped_column(String(60), default="")
    at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=now)


# Columns that hold an order / line id WITHOUT a database link, kept on purpose when an order is removed (issue #50):
# logs and one-time codes stay as history; nothing refuses the delete because of them.
UNLINKED_KEPT = {("file_log", "order_id"), ("portal_code", "order_id"), ("client_action", "approval_id")}


def _children(table):
    """Every (table, column) whose foreign key points at table."""
    return [(t, fk.parent) for t in Base.metadata.sorted_tables for fk in t.foreign_keys if fk.column.table is table]


def purge(s, table, ids):
    """Deletes rows of table (by id) and, first, every row anywhere that points at them, following every foreign key -
    so a table added later can never block the delete again (issue #50). Runs in the caller's transaction. -> rows deleted."""
    from sqlalchemy import select as _select
    ids = list(ids)
    if not ids:
        return 0
    n = 0
    for child, col in _children(table):
        if child is table:
            continue
        pk = list(child.primary_key.columns)[0]
        n += purge(s, child, s.execute(_select(pk).where(col.in_(ids))).scalars().all())
    n += s.execute(table.delete().where(list(table.primary_key.columns)[0].in_(ids))).rowcount
    return n


def delete_order(s, order_id):
    """Removes one order and everything that belongs to it, in one transaction (the caller commits)."""
    return purge(s, Order.__table__, [order_id])


# Tables that name an order by its number (order_ref) instead of a database link. They are not reached by purge(), so a
# permanent delete clears them by number (Kushal, 28-Nov-2026: an engine request still showed a deleted test project).
BY_ORDER_REF = ("EngineRequest", "ChangeRequest", "Task", "Notification")


def delete_order_refs(s, order_ref):
    """Deletes the rows that name an order only by its number. -> rows deleted. The caller commits."""
    n = 0
    if not order_ref:
        return 0
    for name in BY_ORDER_REF:
        model = globals()[name]
        n += s.execute(model.__table__.delete().where(model.__table__.c.order_ref == order_ref)).rowcount
    return n


def delete_line(s, line_id):
    """Removes one product (order line) and everything that belongs to it (the caller commits)."""
    return purge(s, OrderLine.__table__, [line_id])


def _default_sql(col, dialect):
    """The value existing rows get when a column is added: the column's own default, as SQL. None = no default."""
    d = col.default
    if d is None:
        return None
    if d.is_callable:
        fn = getattr(d.arg, "__wrapped__", d.arg)
        name = getattr(fn, "__name__", "")
        if isinstance(col.type, DateTime):                           # existing rows: the time of the upgrade
            return "CURRENT_TIMESTAMP" if dialect.name == "postgresql" else "'%s'" % now().strftime("%Y-%m-%d %H:%M:%S")
        if name in ("dict", "list"):
            return "'{}'" if name == "dict" else "'[]'"
        return None
    v = d.arg
    if isinstance(v, (dict, list)):
        import json
        return "'%s'" % json.dumps(v).replace("'", "''")
    return str(literal(v).compile(dialect=dialect, compile_kwargs={"literal_binds": True}))


def add_column_sql(table, col, dialect):
    """ALTER TABLE ... ADD COLUMN for one model column that the database does not have yet. Only ever adds: existing rows
    take the column's default. Foreign keys and unique rules are not added to an existing table (the column itself is)."""
    q = dialect.identifier_preparer.quote
    sql = "ALTER TABLE %s ADD COLUMN %s%s %s" % (q(table.name), "IF NOT EXISTS " if dialect.name == "postgresql" else "",
                                                 q(col.name), col.type.compile(dialect=dialect))
    default = _default_sql(col, dialect)
    if default is not None:
        sql += " DEFAULT %s" % default
        if not col.nullable:
            sql += " NOT NULL"
    return sql


def upgrade(eng=None):
    """Brings tables made by an earlier version of the desk up to date: adds every column the models have and the table
    lacks. Never drops, renames or changes a column, and never touches the rows' existing values. -> ["table.column", ...]"""
    eng = eng or engine
    insp = inspect(eng)
    added = []
    with eng.begin() as con:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue                                              # create_all makes new tables whole
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                if col.primary_key:
                    raise RuntimeError("Table %s has no primary key column %s; it cannot be repaired automatically" % (table.name, col.name))
                con.execute(text(add_column_sql(table, col, eng.dialect)))
                added.append("%s.%s" % (table.name, col.name))
    for a in added:
        print("Database: added column %s" % a, flush=True)
    return added


def init():
    Base.metadata.create_all(engine)
    upgrade(engine)
