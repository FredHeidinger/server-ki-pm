"""KIPM-51 (Testliste 2/9): Tests werden von selbst fällig.

Auslöser ist eine Änderung, keine Anzahl: Wird ein Auftrag erledigt, werden die Tests fällig, zu
deren Teilen er gehört. „Fällig“ ist ein Zustand, keine Warteschlange. Dazu: ein neuer Test, eine
geänderte Ausführung oder ein geändertes „gehört zu“ und ein vollständig erledigter Meilenstein.
"""

import pytest

from steuerung import akte, dienst, tests_liste
from steuerung.models import Auftrag, Ereignis, Modul, Objektversion, Test
from tests import test_werkbank_abschluss as werkbank_tests
from tests.conftest import am_pc, arbeitspaket

pytestmark = pytest.mark.django_db

# Fixture aus den Werkbank-Tests: ein übernommener Auftrag, dessen Paket erledigt ist.
fertig = werkbank_tests.fertig

CODE = "src/auth/login.py@abc1234"


def _test(akteur, projekt, name="Durchgang Rechnung", **gehoert_zu) -> Test:
    """Ein Test, der schon einmal bestanden hat: nur so zeigt sich, was ihn wieder fällig macht."""
    t = tests_liste.anlegen(
        akteur, projekt, name=name, ausfuehrung="uv run pytest tests/durchgang", **am_pc(gehoert_zu)
    )
    return _zustand(t, Test.BESTANDEN)


def _zustand(test: Test, zustand: str) -> Test:
    Test.objects.filter(pk=test.pk).update(zustand=zustand, faellig_seit=None, faellig_grund="")
    test.refresh_from_db()
    return test


def _erledigen(akteur, projekt, bindung, *, dateien=CODE, fehlgeschlagen="", auftrag=None, **paket):
    auftrag = auftrag or arbeitspaket(akteur, projekt, **paket)
    dienst.auftrag_freigeben(akteur, auftrag)
    auftrag.refresh_from_db()
    chat = dienst.Akteur.aus_bindung(bindung)
    dienst.auftrag_uebernehmen(chat, auftrag, auftrag.revision_nr)
    dienst.ergebnis_einreichen(
        chat,
        auftrag,
        auftrag.revision_nr,
        zusammenfassung="Umgesetzt.",
        dateien=dateien,
        pruefungen="pytest: grün",
        fehlgeschlagen=fehlgeschlagen,
    )
    auftrag.refresh_from_db()
    return auftrag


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


# --- Falltabelle: ein erledigter Auftrag (Modul kern, Arbeitsort repo) ----------------------------


@pytest.mark.parametrize(
    "gehoert_zu, dateien, fehlgeschlagen, faellig",
    [
        ({}, CODE, "", True),  # ohne „gehört zu“: ganzes Projekt
        ({"module": ["kern"]}, CODE, "", True),
        ({"arbeitsorte": ["repo"]}, CODE, "", True),
        ({"module": ["rand"]}, CODE, "", False),  # anderes Modul
        ({"module": ["rand"], "arbeitsorte": ["repo"]}, CODE, "", True),  # Modul oder Arbeitsort
        ({"pfadmuster": ["src/auth/**"]}, CODE, "", True),  # Datei im Pfadmuster
        ({"pfadmuster": ["src/rechnung/**"]}, CODE, "", False),
        ({"module": ["kern"], "pfadmuster": ["src/rechnung/**"]}, CODE, "", False),  # zusätzlich
        ({"module": ["kern"], "pfadmuster": ["src/auth/**"]}, CODE, "", True),
        ({"module": ["rand"], "pfadmuster": ["src/auth/**"]}, CODE, "", False),
        ({}, "README.md@1\ndocs/plan.TXT@1", "", False),  # nur Dokumente geändert
        ({}, "README.md@1\nsrc/auth/login.py@2", "", True),
        ({}, "src/auth/login.py@2, README.md@1", "", True),  # zwei Einträge in einer Zeile
        ({"pfadmuster": ["src/auth/**"]}, "README.md@1; src/auth/login.py@2", "", True),
        # Aus der Meldung lässt sich keine Datei lesen: nicht prüfbar, also fällig.
        ({}, "@abc1234", "", True),
        ({"pfadmuster": ["src/rechnung/**"]}, "@abc1234", "", True),
        ({}, CODE, "pytest: 2 fehlgeschlagen", False),  # Ergebnis blockiert den Auftrag
    ],
)
def test_falltabelle_erledigter_auftrag(
    akteur, projekt, bindung, gehoert_zu, dateien, fehlgeschlagen, faellig
):
    Modul.objects.create(projekt=projekt, kennung="rand", name="Rand")
    t = _test(akteur, projekt, **gehoert_zu)
    versionen_vorher = _versionen(t)

    auftrag = _erledigen(akteur, projekt, bindung, dateien=dateien, fehlgeschlagen=fehlgeschlagen)

    t.refresh_from_db()
    assert t.revision == 1  # fällig werden ist keine Planänderung
    if not faellig:
        assert t.zustand == Test.BESTANDEN and t.faellig_seit is None and t.faellig_grund == ""
        assert _faellig_ereignisse(t) == [] and _versionen(t) == versionen_vorher
        return
    assert auftrag.zustand == Auftrag.ERLEDIGT  # der auslösende Auftrag bleibt unverändert
    assert t.zustand == Test.FAELLIG and t.faellig_seit is not None
    assert t.faellig_grund == f"{auftrag.nummer} erledigt"
    (ereignis,) = _faellig_ereignisse(t)
    assert ereignis.anlass == f"{auftrag.nummer} erledigt"
    assert _versionen(t) == versionen_vorher + 1
    assert ereignis.version.daten["zustand"] == "faellig"
    assert ereignis.version.daten["faellig_grund"] == f"{auftrag.nummer} erledigt"


@pytest.mark.parametrize(
    "muster, pfad, passt",
    [
        ("src/auth/**", "src/auth/tief/unten/x.py", True),
        ("src/auth/**", "src/authx/login.py", False),
        ("vorlagen/*.html", "vorlagen/rechnung.html", True),
        ("vorlagen/*.html", "vorlagen/alt/rechnung.html", False),
        ("**/*.html", "vorlagen/alt/rechnung.html", True),
        ("src/rechnung", "src/rechnung/pdf.py", True),  # ein Ordner meint alles darunter
        ("src/rechnung/", "src/rechnung/pdf.py", True),
        ("src/rechnung", "src/rechnungen/pdf.py", False),
        ("SRC/Auth/**", "src\\auth\\login.py", True),  # Groß/Klein und Windows-Trenner egal
        ("src/auth/**", "./src/auth/login.py", True),
        # Führender Schrägstrich und volle Pfade: der Ordner des Projekts ist unbekannt, es zählt
        # das Ende des Pfads. Im Zweifel lieber fällig.
        ("/src/auth/**", "src/auth/login.py", True),
        ("src/auth/**", "/src/auth/login.py", True),
        ("src/auth/**", "C:\\Projekte\\app\\src\\auth\\login.py", True),
        ("src/auth/**", "/home/fred/app/src/auth/login.py", True),
        ("src/rechnung", "C:/app/src/rechnung/pdf.py", True),
        ("src/auth/**", "C:/app/src/authx/login.py", False),
        ("src/rechnung", "C:/app/src/rechnungen/pdf.py", False),
        ("src/auth/**", "app/src/auth/login.py", False),  # relativ gemeldet: gilt wie gemeldet
        # Ein Muster ohne Ordner meint den Dateinamen in jedem Ordner (wie bei .gitignore).
        ("*.html", "vorlagen/alt/rechnung.html", True),
        ("rechnung.html", "vorlagen/alt/rechnung.html", True),
        ("*.html", "vorlagen/alt/rechnung.py", False),
    ],
)
def test_pfadmuster_vergleich(muster, pfad, passt):
    assert tests_liste.muster_passt(muster, pfad) is passt


def test_untermodul_des_auftrags_zaehlt_zum_modul_des_tests(akteur, projekt, bindung):
    kern = projekt.module.get(kennung="kern")
    Modul.objects.create(projekt=projekt, kennung="kern-ui", name="Aaa Oberfläche", eltern=kern)
    t = _test(akteur, projekt, module=["kern"])
    auftrag = arbeitspaket(akteur, projekt)  # nimmt das erste Modul nach Name: das Untermodul
    assert auftrag.modul.kennung == "kern-ui"

    _erledigen(akteur, projekt, bindung, auftrag=auftrag)

    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG


# --- Bündeln und Zustände ---------------------------------------------------------------------


def test_zwei_erledigte_auftraege_ergeben_einen_faelligen_test(akteur, projekt, bindung):
    t = _test(akteur, projekt, module=["kern"])
    erster = _erledigen(akteur, projekt, bindung, titel="Erster")
    t.refresh_from_db()
    seit, versionen = t.faellig_seit, _versionen(t)

    _erledigen(akteur, projekt, bindung, titel="Zweiter")

    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG and t.faellig_seit == seit  # fällig seit der ersten Änderung
    assert t.faellig_grund == f"{erster.nummer} erledigt"
    assert len(_faellig_ereignisse(t)) == 1 and _versionen(t) == versionen
    assert Test.objects.filter(projekt=projekt).count() == 1


def test_fehlgeschlagener_test_wird_wieder_faellig_abgeschalteter_nie(akteur, projekt, bindung):
    rot = _zustand(_test(akteur, projekt, name="Rot"), Test.FEHLGESCHLAGEN)
    weg = _test(akteur, projekt, name="Weg")
    tests_liste.nicht_mehr_gebraucht(akteur, weg, erwartete_revision=1, grund="Modul entfällt")

    _erledigen(akteur, projekt, bindung)

    rot.refresh_from_db()
    weg.refresh_from_db()
    assert rot.zustand == Test.FAELLIG
    assert weg.zustand == Test.NICHT_MEHR_GEBRAUCHT and weg.faellig_seit is None
    assert _faellig_ereignisse(weg) == []


def test_laufender_test_bleibt_laufend_und_merkt_sich_die_neue_aenderung(akteur, projekt, bindung):
    t = _zustand(_test(akteur, projekt), Test.LAEUFT)

    erster = _erledigen(akteur, projekt, bindung, titel="Erster")

    t.refresh_from_db()
    assert t.zustand == Test.LAEUFT  # der Lauf wird nicht überschrieben
    assert t.faellig_seit is not None and t.faellig_grund == f"{erster.nummer} erledigt"
    seit = t.faellig_seit
    assert len(_faellig_ereignisse(t)) == 1

    _erledigen(akteur, projekt, bindung, titel="Zweiter")
    t.refresh_from_db()
    assert t.zustand == Test.LAEUFT and t.faellig_seit == seit
    assert len(_faellig_ereignisse(t)) == 1


# --- Werkbank ---------------------------------------------------------------------------------


def test_abschluss_der_werkbank_macht_passende_tests_faellig(
    client, akteur, projekt, fertig, w_instanz
):
    Modul.objects.create(projekt=projekt, kennung="rand", name="Rand")
    passt = _test(akteur, projekt, name="Kern", module=["kern"])
    fremd = _test(akteur, projekt, name="Rand", module=["rand"])
    # Die Werkbank meldet Pakete statt Dateien: ein Pfadmuster lässt sich nicht prüfen und gilt.
    muster = _test(akteur, projekt, name="Muster", pfadmuster=["src/rechnung/**"])

    werkbank_tests.abschluss(client, fertig, w_instanz)

    auftrag = fertig.auftrag
    auftrag.refresh_from_db()
    assert auftrag.zustand == Auftrag.ERLEDIGT
    for t in (passt, fremd, muster):
        t.refresh_from_db()
    assert passt.zustand == Test.FAELLIG and passt.faellig_grund == f"{auftrag.nummer} erledigt"
    assert muster.zustand == Test.FAELLIG
    assert fremd.zustand == Test.BESTANDEN and _faellig_ereignisse(fremd) == []


# --- Meilenstein ------------------------------------------------------------------------------


def test_vollstaendig_erledigter_meilenstein_macht_alle_tests_faellig(akteur, projekt, bindung):
    Modul.objects.create(projekt=projekt, kennung="rand", name="Rand")
    fremd = _test(akteur, projekt, name="Rand", module=["rand"])  # passt zu keinem der Aufträge
    weg = _test(akteur, projekt, name="Weg")
    tests_liste.nicht_mehr_gebraucht(akteur, weg, erwartete_revision=1, grund="entfällt")
    m = akte.meilenstein_anlegen(akteur, projekt, name="Version 1")
    erster = arbeitspaket(akteur, projekt, titel="Erster", umfang="src/a/**")
    zweiter = arbeitspaket(akteur, projekt, titel="Zweiter", umfang="src/b/**")
    dritter = arbeitspaket(akteur, projekt, titel="Dritter", umfang="src/c/**")
    for auftrag in (erster, zweiter, dritter):
        dienst.meilenstein_zuordnen(akteur, auftrag, m)
    dienst.auftrag_abbrechen(akteur, dritter, "doch nicht")  # Abgebrochene zählen nicht mit

    _erledigen(akteur, projekt, bindung, auftrag=erster)
    fremd.refresh_from_db()
    assert fremd.zustand == Test.BESTANDEN  # der Meilenstein ist noch nicht vollständig

    # Der letzte Auftrag ändert nur Dokumente: für sich macht er nichts fällig, der Meilenstein schon.
    _erledigen(akteur, projekt, bindung, auftrag=zweiter, dateien="README.md@1")

    fremd.refresh_from_db()
    weg.refresh_from_db()
    assert fremd.zustand == Test.FAELLIG
    assert fremd.faellig_grund == "Meilenstein „Version 1“ vollständig erledigt"
    assert weg.zustand == Test.NICHT_MEHR_GEBRAUCHT


def test_abgebrochener_auftrag_loest_nichts_aus(akteur, projekt, bindung):
    t = _test(akteur, projekt)
    m = akte.meilenstein_anlegen(akteur, projekt, name="Version 1")
    erster = arbeitspaket(akteur, projekt, titel="Erster", umfang="src/a/**")
    zweiter = arbeitspaket(akteur, projekt, titel="Zweiter", umfang="src/b/**")
    for auftrag in (erster, zweiter):
        dienst.meilenstein_zuordnen(akteur, auftrag, m)
    _erledigen(akteur, projekt, bindung, auftrag=erster, dateien="README.md@1")

    dienst.auftrag_abbrechen(
        akteur, zweiter, "doch nicht"
    )  # damit wäre der Meilenstein vollständig

    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN and _faellig_ereignisse(t) == []


# --- Neuer und geänderter Test ----------------------------------------------------------------


def test_neu_angelegter_test_ist_faellig(akteur, projekt):
    t = tests_liste.anlegen(akteur, projekt, name="Neu", ausfuehrung="uv run pytest")
    assert t.zustand == Test.FAELLIG and t.faellig_seit is not None
    assert t.faellig_grund == "neu angelegt"
    daten = Objektversion.objects.get(objekt_typ="Test", objekt_id=t.pk).daten
    assert daten["zustand"] == "faellig" and daten["faellig_grund"] == "neu angelegt"
    assert _faellig_ereignisse(t) == []  # das Ereignis „Test angelegt“ sagt es schon


@pytest.mark.parametrize(
    "aenderung, grund",
    [
        ({"ausfuehrung": "uv run pytest tests/neu"}, "Ausführung geändert"),
        ({"module": ["kern"]}, "„gehört zu“ geändert"),
        ({"arbeitsorte": ["repo"]}, "„gehört zu“ geändert"),
        ({"pfadmuster": ["src/**"]}, "„gehört zu“ geändert"),
        ({"ausfuehrung": "x", "pfadmuster": ["src/**"]}, "Ausführung und „gehört zu“ geändert"),
        ({"name": "Nur umbenannt", "beschreibung": "anders", "art": Test.VON_HAND}, None),
    ],
)
def test_geaenderte_ausfuehrung_oder_gehoert_zu_macht_faellig(akteur, projekt, aenderung, grund):
    t = _test(akteur, projekt)
    versionen = _versionen(t)

    t = tests_liste.aendern(akteur, t, erwartete_revision=1, **aenderung)

    assert t.revision == 2 and _versionen(t) == versionen + 1  # eine Änderung, eine Version
    assert _faellig_ereignisse(t) == []  # das Ereignis „Test geändert“ trägt den neuen Zustand
    if grund is None:
        assert t.zustand == Test.BESTANDEN and t.faellig_seit is None
    else:
        assert t.zustand == Test.FAELLIG and t.faellig_seit is not None
        assert t.faellig_grund == grund
        daten = Objektversion.objects.filter(objekt_typ="Test", objekt_id=t.pk).latest("nummer")
        assert daten.daten["zustand"] == "faellig"


def test_aenderung_an_laufendem_test_ueberschreibt_den_lauf_nicht(akteur, projekt):
    t = _zustand(_test(akteur, projekt), Test.LAEUFT)
    t = tests_liste.aendern(akteur, t, erwartete_revision=1, ausfuehrung="uv run pytest neu")
    assert t.zustand == Test.LAEUFT and t.faellig_grund == "Ausführung geändert"
    assert t.faellig_seit is not None
