"""Planter storage on the desk (live desk 2 Dec 2026, Q-2026-11-507 Products 14 and 19): a "Planter with Storage ESP 02" line is
the engine's planter storage (engines #46, type planter_storage), not the shutter cabinet (which clashed). Style comes from the line
or is asked; artificial or live plants is asked on every job unless the line says; an MS frame only when the line asks for one.
An open storage (shelves, no shutters) is no longer drawn as a shutter cabinet: it asks for an engine addition.
Covers old data, an AI change waiting, an issued / approved drawing and empty values. The drawing part needs ENGINES_DIR."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from types import SimpleNamespace as NS
import pytest
from desk.reading import read_line, planter_style, planter_plants
from desk import spec, engines

ORDER = NS(client=NS(name="Planter Test"), delivery=["Delhi"], source_ref="Q-TEST-PL")
GREY = lambda text, kind: NS(hex="#888888", source="estimate")
P19 = ("Planter with Storage ESP 02 (Size: L750 D400 H1200mm)",
       "Material: 18mm Prelaminated particle Board\nHardware: Standard\nLaminate: as per selection")
P14 = ("Planter Storage with MS Frame", "")


def _build(name, description, answers=None):
    l = NS(name=name, description=description, qty=1)
    return spec.build(engines.ENGINES_DIR, ORDER, l, read_line(name, description), answers or {}, 1, finish=GREY)


def _need():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")


def test_read_as_planter_with_its_questions():
    r = read_line(*P19)
    assert r["family"] == "planter"
    assert [q["key"] for q in r["questions"]] == ["style", "plants"]
    assert "shelves" not in [q["key"] for q in r["questions"]]
    r = read_line("Planter with Storage ESP 02 curved ends, artificial plants (Size: L1200 D400 H900mm)", "")
    assert r["questions"] == []
    assert planter_style("Planter storage with open shelf in the middle") == "open_shelf"
    assert planter_style("", "") == "" and planter_plants("", None) == ""      # empty values: asked, never guessed


def test_drawn_by_the_engine_planter():
    _need()
    sp = _build(*P19, answers={"style": "Straight", "plants": "Live"})
    m = sp["model"]
    assert m["type"] == "planter_storage" and (m["L"], m["D"], m["H"]) == (750, 400, 1200)
    assert m["style"] == "straight" and m["plants"] == "live" and "base" not in m
    assert sp["hardware"][0]["desc"].startswith("Soft-close hinge")
    files = engines.draw(sp, "planter/p19")
    assert all(c["ok"] for c in files["checks"]), files["checks"]


def test_ms_frame_only_when_asked():
    _need()
    sp = _build(P14[0], P14[1], answers={"size": "600x600x1200", "style": "Curved ends", "plants": "Artificial"})
    assert sp["model"]["base"] == "ms_frame" and sp["model"]["style"] == "curved" and sp["model"]["plants"] == "artificial"


def test_unanswered_planter_stops_plainly():
    _need()
    with pytest.raises(spec.CannotDraw) as e:
        _build(*P19, answers={"style": "Straight"})
    assert "artificial or live plants" in str(e.value)


def test_open_storage_not_drawn_as_a_shutter_cabinet():
    _need()
    if os.path.exists(os.path.join(engines.ENGINES_DIR, "templates", "item_open_storage.json")):   # engines #68: its own template
        sp = _build("Open Storage ESP 05 (Size: L800 D400 H1200mm)", "Material: 18mm Prelaminated Particle board\nLaminate: Frosty White")
        assert sp["model"]["no_fronts"] is True
    else:
        with pytest.raises(spec.CannotDraw) as e:
            _build("Open Storage ESP 05 (Size: L800 D400 H1200mm)", "Material: 18mm Prelaminated Particle board\nLaminate: Frosty White")
        assert "open storage" in str(e.value) and e.value.request
    # a storage with shutters is still the cabinet, as before (old data unchanged)
    sp = _build("Storage All shutters with shelf (Size: L1200 D450 H750mm)", "", answers={"shelves": "1"})
    assert sp["model"]["type"] == "cabinet"


def test_old_data_ai_waiting_and_issued():
    """Issued / approved drawings are remake copies of their own spec, never rebuilt from the line: an old planter line drawn on
    the cabinet stays as issued. A confirmed change (or an AI change waiting) only adds values to the model; the planter keeps
    its own type."""
    _need()
    old = _build("Storage with shelf (Size: L750 D400 H1200mm)", "", answers={"shelves": "0"})
    again = spec.remake(ORDER, NS(name="x", description="", qty=1, no=1), old, 1)
    assert again["model"]["type"] == "cabinet"
    l = NS(name=P19[0], description=P19[1], qty=1)
    sp = spec.build(engines.ENGINES_DIR, ORDER, l, read_line(*P19), {"style": "Straight", "plants": "Live"}, 1, changes={"L": 900}, finish=GREY)
    assert sp["model"]["type"] == "planter_storage" and sp["model"]["L"] == 900


def test_new_planter_standard_keys():
    """Desk #177 (Kushal 3-Dec-2026): every new planter storage is sent with planter_on_storage and continuous_ends.
    Artificial plants keep their own plants value (the engine keeps the particle-board top); an empty plants answer still
    asks; a planter already issued is remade from its own issued spec and is never given the new keys."""
    _need()
    for answers in ({"style": "Straight", "plants": "Live"}, {"style": "Curved ends", "plants": "Artificial"}):
        m = _build(*P19, answers=answers)["model"]
        assert m["planter_on_storage"] is True and m["continuous_ends"] is True
    m = _build(*P19, answers={"style": "Curved ends", "plants": "Artificial"})["model"]
    assert m["plants"] == "artificial" and m["style"] == "curved"
    with pytest.raises(spec.CannotDraw) as e:                            # empty plants answer: still asked, never guessed
        _build(*P19, answers={"style": "Curved ends", "plants": ""})
    assert "artificial or live plants" in str(e.value)
    issued = _build(*P19, answers={"style": "Curved ends", "plants": "Live"})
    for k in ("planter_on_storage", "continuous_ends"):                  # as it was sent before 3 Dec
        issued["model"].pop(k)
    again = spec.remake(ORDER, NS(name=P19[0], description=P19[1], qty=1, no=1), issued, 1)
    assert "planter_on_storage" not in again["model"] and "continuous_ends" not in again["model"]
    # an AI change waiting / confirmed change on a new planter keeps the standard
    l = NS(name=P19[0], description=P19[1], qty=1)
    sp = spec.build(engines.ENGINES_DIR, ORDER, l, read_line(*P19), {"style": "Straight", "plants": "Live"}, 1, changes={"L": 900}, finish=GREY)
    assert sp["model"]["L"] == 900 and sp["model"]["planter_on_storage"] is True
