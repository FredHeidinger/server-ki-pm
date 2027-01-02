"""KIPM-65: Eine Änderung ohne Auftrag melden macht die passenden Tests fällig.

Befund aus KIPM-64: Ein Test stand auf „bestanden“, obwohl nach seinem letzten Lauf ein Commit ohne
Auftrag eine zugehörige Datei geändert hatte. Fällig wurde ein Test bisher nur durch einen
erledigten Auftrag. Jetzt lässt sich die Änderung mit Dateien und Stand (Commit) melden
(``tests_liste.aenderung_melden``, Werkzeug ``kipm_test_aenderung``); KI-PM sieht den Ordner
weiterhin nicht und prüft die Angaben nicht.
"""

import pytest

from steuerung import dienst, mcp, tests_liste
from steuerung.models import Ereignis, Objektversion, Test
from tests.conftest import am_pc
from tests.test_mcp import _werkzeug

pytestmark = pytest.mark.django_db

STAND_A, STAND_B = "aaa1111", "bbb2222"
CODE = ["temperatur/umrechnung.py"]
BEFEHL = "python -B -m unittest discover -s temperatur"


def _gelaufen(akteur, projekt, *, stand=STAND_A, ausgang="bestanden", **gehoert_zu) -> Test:
    """Ein Test, dessen letzter Lauf auf ``stand`` endete."""
    t = tests_liste.anlegen(
        akteur, projekt, name="Durchgang", ausfuehrung=BEFEHL, **am_pc(gehoert_zu)
    )
    lauf = tests_liste.lauf_beginnen(akteur, t)
    tests_liste.lauf_ergebnis(akteur, t, lauf=lauf, ausgang=ausgang, befehl=BEFEHL, stand=stand)
    t.refresh_from_db()
    assert t.zustand == ausgang and t.faellig_seit is None
    return t


def _faellig_ereignisse(test: Test) -> list[Ereignis]:
    return list(
        Ereignis.objects.filter(
            projekt=test.projekt,
            objekt_typ="Test",
            objekt_kennung=test.kennung,
            ereignis="Test fällig",
        ).order_by("id")
    )


def _versionen(test: Test) -> int:
    return Objektversion.objects.filter(objekt_typ="Test", objekt_id=test.pk).count()


# --- Der Fall aus KIPM-64 -------------------------------------------------------------------------


def test_aenderung_nach_dem_letzten_lauf_macht_den_test_faellig(akteur, projekt, bindung):
    """Letzter Lauf auf Stand A bestanden, danach ändert ein Commit ohne Auftrag eine Datei, die
    ausdrücklich zum Test gehört: Der Test steht nicht mehr auf „bestanden“."""
    t = _gelaufen(akteur, projekt, pfadmuster=["temperatur/umrechnung.py"])
    chat = dienst.Akteur.aus_bindung(bindung, projekt=projekt)
    versionen = _versionen(t)

    gesetzt = tests_liste.aenderung_melden(chat, projekt, dateien=CODE, stand=STAND_B)

    t.refresh_from_db()
    assert gesetzt == [t]
    assert t.zustand == Test.FAELLIG and t.faellig_seit is not None
    assert "ohne Auftrag" in t.faellig_grund and STAND_B in t.faellig_grund
    assert t.revision == 1  # fällig werden ist keine Planänderung
    (ereignis,) = _faellig_ereignisse(t)[-1:]
    assert ereignis.anlass == t.faellig_grund and ereignis.akteur_name == "Chat A"
    assert _versionen(t) == versionen + 1
    assert tests_liste.letzter_lauf(t).stand == STAND_A  # der Lauf bleibt, wie er war


@pytest.mark.parametrize(
    "gehoert_zu, dateien, faellig",
    [
        ({}, CODE, True),  # ohne „gehört zu“: ganzes Projekt
        ({"pfadmuster": ["temperatur/**"]}, CODE, True),
        ({"pfadmuster": ["rechnung/**"]}, CODE, False),
        # Den Teil (Modul, Arbeitsort) einer Änderung ohne Auftrag kennt KI-PM nicht: lieber fällig.
        ({"module": ["kern"]}, CODE, True),
        ({"arbeitsorte": ["repo"]}, CODE, True),
        ({"module": ["kern"], "pfadmuster": ["rechnung/**"]}, CODE, False),
        ({}, ["README.md", "docs/plan.TXT"], False),  # nur Dokumente
        ({}, ["README.md", "temperatur/umrechnung.py"], True),
        ({"pfadmuster": ["temperatur/**"]}, ["README.md"], False),
        # Schreibweisen: wie in kipm_ergebnis mit @commit, mit Windows-Trenner, als voller Pfad.
        ({"pfadmuster": ["temperatur/**"]}, ["temperatur/umrechnung.py@bbb2222"], True),
        ({"pfadmuster": ["temperatur/**"]}, ["temperatur\\umrechnung.py"], True),
        ({"pfadmuster": ["temperatur/**"]}, ["C:\\Arbeit\\x\\temperatur\\umrechnung.py"], True),
    ],
)
def test_falltabelle_gemeldete_aenderung(akteur, projekt, gehoert_zu, dateien, faellig):
    t = _gelaufen(akteur, projekt, **gehoert_zu)
    versionen, ereignisse = _versionen(t), len(_faellig_ereignisse(t))

    gesetzt = tests_liste.aenderung_melden(akteur, projekt, dateien=dateien, stand=STAND_B)

    t.refresh_from_db()
    if faellig:
        assert gesetzt == [t] and t.zustand == Test.FAELLIG
        assert len(_faellig_ereignisse(t)) == ereignisse + 1
        assert _versionen(t) == versionen + 1
    else:
        assert gesetzt == [] and t.zustand == Test.BESTANDEN
        assert t.faellig_seit is None and t.faellig_grund == ""
        assert len(_faellig_ereignisse(t)) == ereignisse and _versionen(t) == versionen


@pytest.mark.parametrize(
    "lauf_stand, gemeldet, bleibt",
    [
        (STAND_B, STAND_B, True),
        (STAND_B, "BBB2222cdef0123", True),  # derselbe Commit, einmal kurz und einmal lang
        ("bbb2222cdef0123", STAND_B, True),
        (STAND_A, STAND_B, False),
        # Kein reiner Commit: ungesicherte Änderungen sind ein anderer Stand.
        ("bbb2222 mit ungesicherten Änderungen", STAND_B, False),
        ("bbb22", "bbb2222", False),  # zu kurz für eine sichere Zuordnung
    ],
)
def test_lauf_auf_dem_gemeldeten_stand_gilt_weiter(akteur, projekt, lauf_stand, gemeldet, bleibt):
    """Wer erst testet und dann meldet, muss nicht noch einmal testen."""
    t = _gelaufen(akteur, projekt, stand=lauf_stand)

    gesetzt = tests_liste.aenderung_melden(akteur, projekt, dateien=CODE, stand=gemeldet)

    t.refresh_from_db()
    assert (t.zustand == Test.BESTANDEN) is bleibt
    assert gesetzt == ([] if bleibt else [t])


def test_fehlgeschlagener_test_wird_auf_neuem_stand_faellig(akteur, projekt):
    t = _gelaufen(akteur, projekt, ausgang="fehlgeschlagen")
    assert tests_liste.aenderung_melden(akteur, projekt, dateien=CODE, stand=STAND_A) == []
    t.refresh_from_db()
    assert t.zustand == Test.FEHLGESCHLAGEN  # auf diesem Stand ist er schon gelaufen

    assert tests_liste.aenderung_melden(akteur, projekt, dateien=CODE, stand=STAND_B) == [t]
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG


def test_schon_faelliger_test_bleibt_seit_der_ersten_aenderung_faellig(akteur, projekt):
    t = _gelaufen(akteur, projekt)
    tests_liste.aenderung_melden(akteur, projekt, dateien=CODE, stand=STAND_B)
    t.refresh_from_db()
    seit, grund, ereignisse = t.faellig_seit, t.faellig_grund, len(_faellig_ereignisse(t))

    assert tests_liste.aenderung_melden(akteur, projekt, dateien=CODE, stand="ccc3333") == []

    t.refresh_from_db()
    assert (t.faellig_seit, t.faellig_grund) == (seit, grund)
    assert len(_faellig_ereignisse(t)) == ereignisse


def test_laufender_test_ist_nach_dem_ergebnis_wieder_faellig(akteur, projekt):
    t = _gelaufen(akteur, projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t)

    assert tests_liste.aenderung_melden(akteur, projekt, dateien=CODE, stand=STAND_B) == [t]

    t.refresh_from_db()
    assert t.zustand == Test.LAEUFT and t.faellig_seit is not None
    tests_liste.lauf_ergebnis(
        akteur, t, lauf=lauf, ausgang="bestanden", befehl=BEFEHL, stand=STAND_A
    )
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG


def test_nicht_mehr_gebrauchter_test_bleibt_ausser_betrieb(akteur, projekt):
    t = _gelaufen(akteur, projekt)
    tests_liste.nicht_mehr_gebraucht(akteur, t, erwartete_revision=1, grund="entfällt")

    assert tests_liste.aenderung_melden(akteur, projekt, dateien=CODE, stand=STAND_B) == []

    t.refresh_from_db()
    assert t.zustand == Test.NICHT_MEHR_GEBRAUCHT


# --- Angaben und Befugnis --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "angaben, meldung",
    [
        ({"dateien": None, "stand": STAND_B}, "Die Dateien fehlen"),
        ({"dateien": [], "stand": STAND_B}, "Die Dateien fehlen"),
        ({"dateien": [" ", ""], "stand": STAND_B}, "Die Dateien fehlen"),
        ({"dateien": "temperatur/umrechnung.py", "stand": STAND_B}, "Erwartet wird eine Liste"),
        ({"dateien": CODE, "stand": ""}, "Der Stand fehlt"),
        ({"dateien": CODE, "stand": None}, "Der Stand fehlt"),
        ({"dateien": CODE, "stand": "x" * 81}, "Der Stand ist zu lang"),
        ({"dateien": [f"src/d{i}.py" for i in range(501)], "stand": STAND_B}, "Zu viele Dateien"),
    ],
)
def test_ohne_dateien_oder_stand_wird_nichts_faellig(akteur, projekt, angaben, meldung):
    t = _gelaufen(akteur, projekt)
    versionen, ereignisse = _versionen(t), len(_faellig_ereignisse(t))
    with pytest.raises(dienst.DienstFehler, match=meldung):
        tests_liste.aenderung_melden(akteur, projekt, **angaben)
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN
    assert len(_faellig_ereignisse(t)) == ereignisse and _versionen(t) == versionen


def test_melden_darf_der_chat_des_projekts_und_der_owner(
    akteur, projekt, bindung_b, projekt_b, zweiter_mensch
):
    t = _gelaufen(akteur, projekt)
    fremder_chat = dienst.Akteur.aus_bindung(bindung_b, projekt=projekt_b)
    mensch = dienst.Akteur.aus_benutzer(zweiter_mensch)

    with pytest.raises(dienst.KeinZugriff) as fehler:
        tests_liste.aenderung_melden(fremder_chat, projekt, dateien=CODE, stand=STAND_B)
    assert str(fehler.value) == "Nicht gefunden."
    with pytest.raises(dienst.KeinZugriff, match="darf nur der Owner"):
        tests_liste.aenderung_melden(mensch, projekt, dateien=CODE, stand=STAND_B)
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN


# --- Werkzeug kipm_test_aenderung ------------------------------------------------------------------


def test_werkzeug_meldet_ohne_fred_sagte_und_nennt_die_faelligen_tests(
    client, akteur, projekt, bindung
):
    """Wie ein Testlauf: eine Meldung zur eigenen Arbeit, auch für unbeaufsichtigte Läufe."""
    t = _gelaufen(akteur, projekt, pfadmuster=["temperatur/**"])
    _gelaufen(akteur, projekt, pfadmuster=["rechnung/**"])

    fehler, daten = _werkzeug(
        client,
        bindung.klartext,
        "kipm_test_aenderung",
        dateien=CODE,
        stand=STAND_B,
        fred_sagte=None,
    )

    assert not fehler, daten
    assert daten["faellig_geworden"] == [t.kennung]
    tests = daten["tests"]
    assert tests["vorhanden"] == 2 and [e["kennung"] for e in tests["liste"]] == [t.kennung]
    assert tests["liste"][0]["zustand"] == "faellig" and tests["liste"][0]["ausfuehrung"] == BEFEHL
    for wort in ("kipm_test_beginnen", "kipm_test_ergebnis", "hand"):
        assert wort in tests["hinweis"], wort
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG


def test_werkzeug_nennt_auch_den_schon_faelligen_passenden_test(client, akteur, projekt, bindung):
    t = _gelaufen(akteur, projekt)
    tests_liste.aenderung_melden(akteur, projekt, dateien=CODE, stand=STAND_B)

    fehler, daten = _werkzeug(
        client, bindung.klartext, "kipm_test_aenderung", dateien=CODE, stand="ccc3333"
    )

    assert not fehler, daten
    assert daten["faellig_geworden"] == []
    assert [e["kennung"] for e in daten["tests"]["liste"]] == [t.kennung]


def test_werkzeug_bei_reinen_dokumenten_wird_nichts_faellig(client, akteur, projekt, bindung):
    t = _gelaufen(akteur, projekt)

    fehler, daten = _werkzeug(
        client, bindung.klartext, "kipm_test_aenderung", dateien=["README.md"], stand=STAND_B
    )

    assert not fehler, daten
    assert daten["faellig_geworden"] == [] and daten["tests"]["liste"] == []
    assert daten["tests"]["hinweis"] == ""
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN


def test_werkzeug_ohne_angaben_wird_abgelehnt(client, akteur, projekt, bindung):
    _gelaufen(akteur, projekt)
    fehler, daten = _werkzeug(client, bindung.klartext, "kipm_test_aenderung", dateien=CODE)
    assert fehler and "Der Stand fehlt" in str(daten)


def test_beschreibungen_nennen_den_weg():
    """Ein Chat, der „bestanden“ auf einem alten Stand sieht, erfährt beim Lesen der Testliste,
    was zu tun ist."""
    werkzeuge = {w["name"]: w["description"] for w in mcp.werkzeugliste()}
    assert "kipm_test_aenderung" in werkzeuge["kipm_tests"]
    for wort in ("ohne Auftrag", "dateien", "stand", "Dokumente", "prüft"):
        assert wort in werkzeuge["kipm_test_aenderung"], wort
