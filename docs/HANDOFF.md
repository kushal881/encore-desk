# Handoff: where the work stands (1 Dec 2026)

For the next chat. Read `CLAUDE.md` first. Kushal is not a developer: keep answers short and give "click this, expect that" lists.
Check this note against GitHub before acting on it: PRs may have been merged since.

## 1. Desk PRs waiting for Kushal's Merge (merge in this order)

| PR | What | Notes |
|---|---|---|
| #116 | Layout plan picture: names with `&` or `<` (issue #115) | Small fix to `desk/plan.py` `svg()`. Independent of the others. |
| #101 | AI bridge drawings (issue #95, hard rule 2 as changed 30-Nov) | Kushal's three retest faults (30-Nov) fixed. Tests pass, no conflicts. |
| #117 | "Read this sketch": sketch to drawing on the drawing page (#103 part 6) | **Based on #101's branch.** Merge #101 first; then GitHub retargets #117 to `main`. |
| #118 | Layout furniture listed for the Odoo quotation (#102 option A) | See section 2. |

Each PR description ends with its staging check list. Once merged, comment on the issue; never close an issue yourself.

**Fix first: the automatic tests are red on `main` since 1 Dec 2026.** Eight test files hard-code "Nov-2026" in drawing
numbers, which now come out as "Dec-2026": test_approvals, test_bom, test_flow, test_issue, test_more, test_portal,
test_project, test_storage. More files contain "Nov-2026" and may break as the month moves on. The code is right; the tests
should use the current month (or a fixed date). Until this is fixed, every PR's test run shows these 8 failures.

## 2. Issue #102 / #103 (layout tool): what is left

All six parts are built. Parts 1-5 are merged (#105-#110); part 6 is #117.
- **Products from the layout: decided (Kushal, 1-Dec-2026): option A.** The desk does not create products. The approval step
  lists the placed furniture (same item and size across rooms = one line) with a CSV download for sales to add to the Odoo
  quotation. Those lines then arrive as quotation changes, like any other line. Built in #118.
- **.dwg in / out: blocked on real files.** The converter (LibreDWG `dwg2dxf` / `dxf2dwg`) is not installed on Railway, and it
  has not been tried on real client drawings. **Needed from Kushal: 3 to 5 real client .dwg files.** Until then the desk
  asks for a .dxf (Kushal's Lab_Layout file came as .dxf and reads fine).
  - Do not run any converter on a client file without Kushal's OK: the safety check refused this once.
- **Kushal's Lab_Layout.dxf is a client file: never commit it.** Its golden test (`tests/test_layout_lab.py`,
  `tests/test_plan_svg_escape.py`) runs only when `TEST_LAB_PLAN` points at a private copy, and is skipped otherwise.

## 3. Engines (encore-approved / encore-engines)

- **Automatic approval is on until 15 Dec 2026** (encore-approved #42 merged, encore-engines #53; hard rule 1 in CLAUDE.md).
  The approval workflow merges passing proposals one at a time, oldest first. As of 1-Dec no proposal had been merged
  automatically yet (latest version v21). Check the encore-approved Actions tab: this chat's GitHub access cannot read workflow runs.
- **encore-approved #43** (preview drawings on every proposal, encore-engines #52) waits for Kushal's Merge. It changes only
  `.github/`, so the workflow cannot merge it itself.
- **Open proposals:** #27, #30-#32, #34, #36-#41 (the #51 queue), #44 (BOM purchase list, encore-engines #54),
  #45 (wardrobe rules part 1, encore-engines #44).
- **Wardrobe part 2 (encore-engines #44) waits for Kushal's answers** to the 7 open points posted on that issue: front gaps,
  back type, depth, height, module width, hinge count, plinth. Nothing in the wardrobe engine changes until then.
- After #37 (kitchen units) is approved: build kitchen part 2 (`engine-kitchen-l`, L / U kitchens), and add the new kitchen
  unit kinds to the desk.
- Then continue the build order in encore-engines #51 (Wave 1: #45, #46, #47, #49, #48).

## 4. Staging checks (Railway staging, TEST quotations)

1. **#116:** upload Lab_Layout.dxf, pick First Floor, open the plan picture. Expect "GLASS WARE, CHEMICAL& SOLVENT STORE" shown, with no XML error.
2. **#101** (needs the AI key): on a TEST cabinet ask for "an open niche 450 wide on the left". Expect questions first, then a BRIDGE drawing.
   - Expect the hardware list to include every drawn item (glass shelf, supports, LED and driver), 1 pair of channels per drawer, and the AI's answers under "Assumed".
3. **#117** (needs the AI key): add a sketch photo to a TEST product. Press **Read this sketch**, answer the questions, then **The list is right** and **Draw it**.
   - Expect every size from the sketch ticked off before issue is allowed.
4. **#118:** take a TEST layout to step 5. Expect "For the Odoo quotation" with one line per item and size, and a CSV download. Expect no new products in the desk.
5. **Engines:** after a proposal merges, expect a tagged version (v22 …) and an "Automatic approval … merged" comment on the proposal and its engine issue.
   - Expect a daily summary on encore-engines #51 at 20:10 IST.

## 5. Working notes

- Tests: `python tests/run_all.py` (each file in its own process), with `ENGINES_DIR` / `TEST_ENGINES_SRC` pointing at a checkout
  of `kushal881/encore-approved`. Never run two suites at once against the same test database.
- Engine branches: start from the workshop branch `approved`, never edit `ENGINE_LOCK.json`, and never run `regress.py --save`:
  it wipes the factory-PC client fingerprints. Patch only the keys meant to change.
- One feature per branch and PR; every PR has tests for old data, an AI change waiting, an approved / locked drawing and an
  empty value, and ends with a 5-line staging list.
