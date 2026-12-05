"""v5 N15: screen and click tests in a real browser (Chromium through Playwright), run on every pull request.

- 1024 x 700 (the smallest office screen): no sideways scrolling on any main screen, and no script errors. Each screen's
  main action must sit inside the first 700 px once that screen is rebuilt for mockup v5: such screens are listed in
  MUST_FIT. Screens not yet rebuilt are measured and reported (printed), not failed; each v5 screen PR moves its screen
  into MUST_FIT.
- Every link on each main screen is opened (no error page), and every button that does not save anything (tabs,
  filters, open / close, "?") is pressed with no script error.
- Phone (390 x 844): the client portal sign-in and drawing pages have no sideways scrolling.
Standing cases (CLAUDE.md): old data (a bridge drawing uploaded by an earlier desk), an AI change waiting, an approved /
locked drawing, and an empty value (a line with no drawing) are each opened. Skips itself when Playwright or its
browser is missing (in GitHub Actions it fails instead). Drawing a preview needs ENGINES_DIR; without it the drawing pages are skipped."""
import os, sys, tempfile, re, socket, threading, time
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
os.environ.setdefault("SECRET_KEY", "screen-tests")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest

REQUIRED = os.environ.get("SCREEN_TESTS_REQUIRED") == "1"      # set in GitHub Actions: there a missing browser fails
if REQUIRED:
    import playwright.sync_api as pw
else:
    pw = pytest.importorskip("playwright.sync_api")
import uvicorn
from fastapi.testclient import TestClient
from desk.app import app, load
from desk import db, engines, issuing

REF = "Q-2026-10-444"
A = "/orders/" + REF
W, H = 1024, 700
MAIL = []

# Screens rebuilt for mockup v5 whose main action must be inside the first 700 px: (path, CSS selector of the action).
# Each v5 screen PR adds its screen here.
MUST_FIT = []
# The same for screens of one product: (path with {no}, case from data(), selector).
MUST_FIT_CASES = [(A + "/view/{no}", "drawn", "#next"), (A + "/view/{no}", "drawn", "#sendform .send"),   # v5 N18: drawing + chat
                  (A + "/view/{no}", "ai_waiting", "#next")]

# Buttons whose words mean they save, send or delete something: never pressed by the click test.
SAVES = re.compile(r"(send|save|issue|approve|reject|delete|remove|upload|draw|redraw|accept|undo|archive|release|make|"
                   r"sign|log ?out|confirm|apply|request|ask|answer|check|tick|replace|keep|cancel|add|update|sync|start|"
                   r"refresh|decline|reply|go with|mark|withdraw|copy|reset|change|use|done|submit)", re.I)


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


@pytest.fixture(scope="module")
def server():
    issuing.send = lambda to, cc, subject, body, att=None, name=None: MAIL.append(dict(to=to, subject=subject))
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True); t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.1)
    yield "http://127.0.0.1:%d" % port
    srv.should_exit = True; t.join(5)


@pytest.fixture(scope="module")
def browser():
    try:
        p = pw.sync_playwright().start()
        b = p.chromium.launch()
    except Exception as e:                                         # no browser on this machine
        if REQUIRED:
            raise
        pytest.skip("Chromium for Playwright is not installed: %s" % str(e).splitlines()[0])
    yield b
    b.close(); p.stop()


@pytest.fixture(scope="module")
def data():
    """The sample quotation with the standing cases. Returns {case: product no} for what could be set up."""
    c = TestClient(app)
    c.post("/login/dev/1")
    c.get(A)
    cases = {}
    if engines.ENGINES_DIR:
        for _ in range(4):                                          # answer every question with its first option, then draw
            with db.Session() as s:
                qs = [(q.id, (q.options or ["1"])[0]) for q in s.query(db.Question).join(db.OrderLine).join(db.Order)
                      .filter(db.Order.source_ref == REF) if not q.answer]
            if not qs:
                break
            for qid, v in qs:
                c.post("%s/answer/%d" % (A, qid), data={"value": v})
        c.post(A + "/draw")
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        ls = sorted(s.query(db.OrderLine).filter_by(order_id=o.id), key=lambda l: l.no)
        drawn = [l for l in ls if l.drawing is not None and l.drawing.status != "failed"]
        if drawn:
            cases["drawn"] = drawn[-1].no
            l1 = drawn[0]                                           # approved / locked
            r = db.Revision(line_id=l1.id, number="Encore-Nov-2026-09-01", rev="A", engine_version=l1.drawing.engine_version,
                            spec=l1.drawing.spec, files=l1.drawing.files)
            s.add(r); s.flush()
            l1.drawing.made_at = r.issued_at
            s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="email"))
            cases["approved"] = l1.no
        if len(drawn) > 1:                                          # old data: a bridge drawing from an earlier desk
            d = drawn[1].drawing
            d.engine_version, d.spec = "BRIDGE", dict(d.spec or {}, bridge={"upload": 1, "request": 0})
            cases["old_bridge"] = drawn[1].no
        if len(drawn) > 2:                                          # an AI change waiting for Accept / Undo
            s.add(db.AiTurn(line_id=drawn[2].id, shown="d%d" % drawn[2].drawing.id, typed="2 shelves", kind="change",
                            status="trial", values={"model.shelves": 2}, by="Sushil Singhal"))
            cases["ai_waiting"] = drawn[2].no
        s.add(db.NoDrawingLine(order_id=o.id, no=99, name="Installation and transport", qty=1, reason="", by=""))   # empty value
        s.commit()
    cases["first"] = ls[0].no
    return cases


def _context(browser, base, width=W, height=H, portal_email=None):
    """A browser signed in as Kushal (staff) or as a portal client, by copying the test client's session cookie."""
    c = TestClient(app, base_url=base)
    if portal_email:
        c.post("/portal/code", data={"email": portal_email})
        code = re.search(r"(\d{6})", next(m for m in reversed(MAIL) if m["to"] == [portal_email])["subject"]).group(1)
        c.post("/portal/signin", data={"email": portal_email, "code": code, "keep": "1"}, follow_redirects=False)
    else:
        c.post("/login/dev/1")
    ctx = browser.new_context(viewport={"width": width, "height": height})
    ctx.add_cookies([{"name": k, "value": v, "url": base} for k, v in c.cookies.items()])
    return ctx


def _open(page, url, errors):
    errors.clear()
    try:
        page.wait_for_load_state("load", timeout=3000)
    except pw.Error:
        pass
    try:
        r = page.goto(url, wait_until="load")
    except pw.Error:                                                   # a click before was still navigating: once more
        page.wait_for_timeout(500)
        r = page.goto(url, wait_until="load")
    assert r is not None and r.status < 400, (url, r and r.status)
    assert "Internal Server Error" not in page.content(), url
    return r


def _sideways(page):
    return page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")


def _screens(cases):
    out = ["/", "/projects", A, A + "/work", A + "/products", A + "/files", A + "/issue", A + "/changes", "/settings", "/approvals", "/clients", "/purchase", "/clients/1"]
    for k in ("drawn", "approved", "old_bridge", "ai_waiting"):
        if k in cases:
            out += [A + "/view/%d" % cases[k]]
    out += [A + "/specify/%d" % cases["first"]]
    return list(dict.fromkeys(out))


def test_main_screens_fit_1024_without_errors(server, browser, data):
    ctx = _context(browser, server)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    report = []
    for path in _screens(data):
        _open(page, server + path, errors)
        assert _sideways(page) <= 1, "%s scrolls sideways at %dpx by %dpx" % (path, W, _sideways(page))
        assert not errors, (path, errors)
        report.append("%-40s page height %5dpx" % (path, page.evaluate("document.documentElement.scrollHeight")))
    for path, sel in MUST_FIT + [(p.format(no=data[k]), sel) for p, k, sel in MUST_FIT_CASES if k in data]:
        _open(page, server + path, errors)
        box = page.locator(sel).first.bounding_box()
        assert box and box["y"] + box["height"] <= H, "%s: %s is below the first %dpx" % (path, sel, H)
    print("\nScreens at %dx%d (not yet in MUST_FIT are reported only):\n  %s" % (W, H, "\n  ".join(report)))
    ctx.close()


def test_every_link_opens(server, browser, data):
    ctx = _context(browser, server)
    page = ctx.new_page()
    errors, seen, bad = [], set(), []
    page.on("pageerror", lambda e: errors.append(str(e)))
    for path in _screens(data):
        _open(page, server + path, errors)
        hrefs = page.eval_on_selector_all("a[href]", "els => els.map(e => e.getAttribute('href'))")
        for h in hrefs:
            if not h.startswith("/") or h.startswith("//") or h in seen or "logout" in h or "signout" in h:
                continue
            seen.add(h)
            r = ctx.request.get(server + h, max_redirects=5)
            if r.status >= 500 or r.status == 404:
                bad.append("%s -> %s (%d)" % (path, h, r.status))
    assert seen, "no links found"
    assert not bad, "links that fail:\n" + "\n".join(bad)
    ctx.close()


def test_every_safe_button_clicks_without_errors(server, browser, data):
    """Buttons that only show or hide something (tabs, filters, open / close, ?) are pressed; nothing may throw."""
    ctx = _context(browser, server)
    page = ctx.new_page()
    errors, pressed = [], 0
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda d: d.dismiss())                         # a confirm box is always answered No
    for path in _screens(data):
        _open(page, server + path, errors)
        btns = page.locator("button[type=button]:visible, summary:visible, [role=tab]:visible, .help:visible")
        for i in range(min(btns.count(), 40)):
            b = btns.nth(i)
            try:
                if not b.is_visible() or SAVES.search(b.inner_text() or "") or SAVES.search(b.get_attribute("aria-label") or ""):
                    continue
                if b.evaluate("e => !!e.closest('form') && e.tagName === 'BUTTON' && e.type !== 'button'"):
                    continue
                b.click(timeout=2000)
                pressed += 1
                page.wait_for_timeout(50)
            except pw.Error:
                continue
            if page.url.split("#")[0] != server + path:                # a button that navigates: come back
                _open(page, server + path, [])
        assert not errors, (path, errors)
    assert pressed, "no buttons were pressed"
    ctx.close()


def test_portal_on_a_phone(server, browser, data):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    _open(page, server + "/portal/login", errors)
    assert _sideways(page) <= 1 and not errors
    small = page.eval_on_selector_all("button:visible", "els => els.filter(e => e.getBoundingClientRect().height < 32).map(e => e.innerText)")
    assert not small, "buttons too small to tap on the sign-in page: %s" % small
    ctx.close()
    if "approved" not in data:
        return
    email = "singh@achievers.in"                                    # a client on the access list sees the approved drawing
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        s.add(db.PortalAccess(order_id=o.id, email=email, can_approve=True, added_by="test")); s.commit()
        rid = s.query(db.Revision).order_by(db.Revision.id.desc()).first().id
    ctx = _context(browser, server, 390, 844, portal_email=email)
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    for path in ("/portal/orders", "/portal" + A, "/portal%s/d/%d" % (A, rid)):
        _open(page, server + path, errors)
        assert _sideways(page) <= 1, "%s scrolls sideways on a phone by %dpx" % (path, _sideways(page))
        assert not errors, (path, errors)
    ctx.close()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", "-s"]))
