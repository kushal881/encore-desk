# Encore Drawing Desk — instructions for Claude Code

Claude Code reads this file at the start of every session.

## What this app is
The Encore Prime Furniture drawing desk (live on Railway, served at portal.encoreprimefurniture.com). Staff turn Odoo quotations into client drawings and production drawings; clients approve or ask for changes in a client portal.

- Owner and admin: Kushal (kushal@encoreprimefurniture.com). Secondary admin: Sushil Singhal.
- Drawing engines: master copy in `kushal881/encore-engines` (tool/, templates/, library/, ENCORE_DRAWING_RULES.txt, ENCORE_PRODUCT_KNOWLEDGE.txt). The desk fetches approved engines **read-only, by version**, from `ENGINES_REPO` (default `kushal881/encore-approved`). The desk never stores or edits engine code.
- Stack: Python, FastAPI + Jinja templates (`desk/`), SQLAlchemy (Postgres on Railway via `DATABASE_URL`), Google sign-in (`desk/auth.py`), Odoo connector (`desk/sources/odoo.py`). Run: `uvicorn desk.app:app` (see Procfile). Tests: `pytest`.
- Full UI design, screens, storage plan and every decision: `docs/ui/UI_BRIEF.md` and `docs/ui/screens/`. Read the brief before any UI work.

## The v5 build (Kushal 2-Dec-2026): read this before any work
- **Mockup v5 (approved):** https://claude.ai/artifact/3GKTZi5ScXuzn4yhvMMD3j. Every screen you build must match it.
- **Build plan (the source of truth):** https://claude.ai/artifact/8nfRAMWx8a21S3ydjbSKRr. Tabs: Links, Plan (easy → hard), Build order (P0–P7 phases and dates), Time, Existing, Automation. Work in **Build order** sequence; a row starts only when its "Go" box is ticked and its dependencies are live. GitHub issues are titled `[v5 Nxx]` / `[v5 Exx]`.
- **v5 branch (Kushal 4-Dec-2026):** all v5 work goes into the `v5` branch, not `main`. v5 PRs use base `v5` and merge there only after every test passes. Several v5 items may share one PR, to save test waits. `v5` runs on its own Railway test environment (own database, TEST data). The live desk (`main`) stays as it is; `v5` goes into `main` in one step only when Kushal says v5 is ready. Fixes for the live desk still go to `main` as before.
- **Daily:** 3 hours of build a day, 11 am – 2 pm IST, Mon–Sat. Claude builds, tests and plans; Kushal decides and approves. Each day ends with a short digest: what merged, a 5-line check per PR, what waits for Kushal.
- **Odoo (read only):** quotations, contacts and addresses, invoices and payments. An advance payment sits only in the ledger until the invoice exists; it is not linked to the quotation before that, so show it as "advance received (ledger)" matched by client, not by quotation.

## Hard rules
1. **Engines are locked.** Never change a file in `encore-engines` for a client's specific requirement. Client-specific changes go only in that client's product `.json`. An engine change happens only when Kushal asks, is made generic (optional, off by default), passes `engine_check.py`, is approved by Kushal, and only then is committed.
   - **Automatic approval until the v5 build is finished (Kushal 2-Dec-2026, encore-engines #53; was "until 15 Dec").** The encore-approved workflow merges a proposal by itself when the full engine check, the golden drawings (changed only where the proposal says) and the proposal's own tests pass with no conflict: oldest first, one at a time, each merge a numbered version (vN) that one revert undoes. Not automatic (waits for Kushal): a change to a finalized (locked) component, to the reference of an approved client drawing, or to client project files. Issued and client-approved drawings never change. Kushal can turn it off at any time (repository variable `AUTO_APPROVE` = `off` in encore-approved). Chats still never edit `ENGINE_LOCK.json` or merge proposals themselves.
2. **One seamless drawing, engine + AI (Kushal 2-Dec-2026, mockup v5; replaces the BRIDGE rule of 30-Nov).** For the user it works like drawing in a Claude chat: the engine draws what it can, the AI builds the rest and asks only the questions it needs, in plain words, on the drawing and in the chat. Users never see the words engine or bridge.
   - The AI builds missing parts as a **parts list** (boards, sizes, joints, hardware) that the engine renders, so the BOM, cutting lists and production sheets work for every drawing. On engine drawings the AI still changes only values in the product `.json`; it never edits an engine drawing's PDF or engine code.
   - A **hidden build check** (joinery, clashes, spans, hardware fit, edge band, board size) runs on every build. Red = must fix before sending; amber = confirm. Parts the AI built are boxed in blue and checked once ("Checked") before sending.
   - "I'm not sure" → plain explanation → **Ask someone**: Kushal or Sushil answers. Only they may keep a red check as is. A drawing with an open red check cannot be sent.
   - In the background the AI writes a short improvement request (grouped, with parts list and picture) into Approvals; Kushal approves / changes / rejects; an approval becomes an `engine-…` branch through encore-approved.
3. **Zero-error rule.** A finalized component (e.g. a leg type) never changes unless someone asks. Drawings that fail clash, true-view isometric or engine checks cannot be issued.
4. **No client files or secrets in git.** Drawings, client data, `.env`, keys stay out of the repo. Files go to the private Railway Storage Bucket (see brief).
5. Wording: "Product 1, 2…", never "Line 1".
6. **No drawing** for bought-out items (Odoo route Buy, not Manufacture), services, and installation / transportation / delivery / freight lines. The desk sets these aside before the engine (`desk/nodrawing.py`); never send them to the engine.

## Shared with the Field Sales app (Kushal 6-Dec-2026)
The field sales app is rebuilt in `kushal881/encore-field` (chat "Field sales app design and handoff"). The desk v5 build keeps priority. In the last v5 phase ("Field Sales pages (from the field app build)", planned, waiting for the field chat's handoff note: do not start it) a "Field Sales" heading with the field admin pages comes into the desk's side menu at portal.encoreprimefurniture.com: their own files, one menu line, one connecting line (`app.include_router`), using the desk's sign-in, user list and roles; their data comes from the field server.
- **Shared items (do not change without a flag):** the side menu in `desk/templates/base.html`; sign-in and the user list with roles (`desk/auth.py`, `db.User`); the Salesperson role (`sales`); the read-only copy of Odoo clients and contacts (`db.Client`, `db.ClientContact`, `desk/odoosync.py`); client portal access by contact email (`db.PortalAccess`, `ClientContact.portal`, `desk/issuing.py` ensure_access / client_rules / from_source); the product library (`desk/library.py`, `db.LibraryProduct`).
- **Any desk work that changes a shared item:** say so in the summary to Kushal and raise an issue in `kushal881/encore-field` describing the change (what changed, why, what the field pages must do).
- **Never change anything in `kushal881/encore-field`** (raising an issue there is the only action).
- Odoo: the desk stays read-only. The field app writes clients, contacts and leads to Odoo with its own Odoo user; they reach the desk's client copy through the normal sync (only companies with a quotation or order).

## How to work
- Start every new piece of work by writing the plan **into its GitHub issue** (what exists, what changes, what is new) before writing code.
- **One screen or one feature per branch and pull request.** Never push straight to `main`.  Claude opens the PR; it is merged only after every test passes (Kushal 2-Dec-2026).
- Every PR must include tests for its logic and must pass them (see Testing).
- After a PR is opened, tell Kushal what to click on the Railway staging/PR environment to check it.
- If a screen needs something the engine doesn't provide, stop and list it for Kushal. Don't work around it.
- Keep answers short and plain. Kushal is not a developer: explain what to check, not how the code works.

## Before every PR (Kushal, 28-Nov-2026)
- Check these cases and add a test for each: **old data from earlier versions** (tables, previews and drawings made by an earlier desk or engine version), **a drawing with an AI change still waiting** (Accept / Undo not pressed), **an approved or locked drawing**, **an empty or missing value**.
- Every PR description ends with a 5-line "click this, expect that" list for staging.

## Issue queue (Kushal, 28-Nov-2026)
When Kushal says "work the issue queue": read the open GitHub issues in this repo, oldest first. Fix each one on its own branch and PR (engine work: as `engine-…` branches through encore-approved). Then comment on the issue with the PR or proposal number and the staging check list. **Never close an issue yourself**; Kushal or the reviewing chat closes it after testing.

## Known state (27-Nov-2026)
- Railway (Pro plan, project `worthy-creation`, service `web`) deploys `main` automatically. A 5 GB volume is mounted at `/data`; `FILES_DIR=/data/files`, so generated files survive redeploys. Postgres and the web volume have daily, weekly and monthly backups. Moving files to the private Storage Bucket (see brief) is still planned, for the portal and signed links.
- **Run tests with `python tests/run_all.py`**, never a plain `pytest` over the whole folder: each test file sets up its own temporary database and must run in its own process. The drawing tests need `ENGINES_DIR` pointing at a copy of the approved engines.
- GitHub Actions (`.github/workflows/tests.yml`) runs all tests on every pull request against the newest approved engine version from `kushal881/encore-approved` (needs the `ENGINES_READ_TOKEN` repository secret).
- `encore-engines` already has `engine-check.yml`, `tool/regress.py` and `tool/regress_fingerprints.json`: use these as the golden-drawing check.
- Portal links in emails use Railway's `DESK_URL` (live: `https://portal.encoreprimefurniture.com`); without it they use whatever address the page was opened on. No email text has the address written in.
- Railway project `fantastic-renewal` is the separate Field Sales App. Don't touch it while working on the desk (see "Shared with the Field Sales app").

## Testing
1. **Unit tests** for rules: stage moves, quotation change matrix, revision raising (qty-only change after issue raises a revision), roles and permissions, portal access list, approval records.
2. **Golden drawings:** use the engines' `tool/regress.py` with `regress_fingerprints.json`. Any change must regenerate the reference drawings identically unless the change is meant to alter them.
3. **Tests run automatically** on every PR (GitHub Actions).
4. **Staging:** a separate Railway environment with its own database and test bucket, connected to test quotations in Odoo (marked TEST). Nothing reaches the live desk until Kushal approves after staging.
