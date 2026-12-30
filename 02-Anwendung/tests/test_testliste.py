"""KIPM-50 (Testliste 1/9): Tabellen ``Test`` und ``Testlauf``, Dienst ``steuerung/tests_liste.py``.

Ein Test ist ein Eintrag T-<n> je Projekt über eine Nahtstelle. Dieser Schritt legt nur Ablage und
die Regeln für Anlegen, Ändern und „nicht mehr gebraucht“ fest; Fälligkeit, Läufe, Schnittstelle
und Oberfläche folgen in den Schritten 2 bis 7.
"""

import importlib

import pytest
from django.db import migrations
from django.utils import timezone

from steuerung import dienst
from steuerung.models import Arbeitsort, Ereignis, Modul, Objektversion, Test, Testlauf

pytestmark = pytest.mark.django_db


@pytest.fixture
def liste():
    from steuerung import tests_liste

    return tests_liste


def _anlegen(liste, akteur, projekt, **mehr):
    angaben = {
        "name": "Rechnung vom Formular bis zur PDF",
        "beschreibung": "Beweist, dass Eingabe, Berechnung und Ausgabe zusammenpassen.",
        "ausfuehrung": "uv run pytest tests/test_durchgang.py",
    }
    angaben.update(mehr)
    return liste.anlegen(akteur, projekt, **angaben)


def _versionen(test) -> list[Objektversion]:
    return list(
        Objektversion.objects.filter(objekt_typ="Test", objekt_id=test.pk).order_by("nummer")
    )


def _ereignisse(test) -> list[Ereignis]:
    return list(
        Ereignis.objects.filter(
            projekt=test.projekt, objekt_typ="Test", objekt_kennung=test.kennung
        ).order_by("id")
    )


def _chat(bindung, projekt):
    return dienst.Akteur.aus_bindung(bindung, projekt=projekt)


# --- Anlegen --------------------------------------------------------------------------------


def test_anlegen_vergibt_nummer_je_projekt_mit_version_und_ereignis(liste, akteur, projekt):
    projekt.refresh_from_db()  # die Fixture hat nach dem Registrieren schon Ereignisse geschrieben
    revision_vorher = projekt.inhalt_revision
    t = _anlegen(liste, akteur, projekt)

    assert t.kennung == "T-1" and t.nummer == 1 and t.projekt == projekt
    # Ein neuer Test ist fällig (KIPM-51); die Falltabelle dazu steht in test_testliste_faellig.py.
    assert t.art == Test.AUTOMATISCH and t.zustand == Test.FAELLIG and t.revision == 1
    assert t.grund == "" and t.pfadmuster == []
    assert list(t.module.all()) == [] and list(t.arbeitsorte.all()) == []  # ganzes Projekt

    (version,) = _versionen(t)
    assert version.nummer == 1 and version.projekt == projekt
    assert version.daten == liste.als_daten(t)
    (ereignis,) = _ereignisse(t)
    assert ereignis.ereignis == "Test angelegt" and ereignis.version == version
    assert ereignis.revision == "1" and ereignis.projekt == projekt
    projekt.refresh_from_db()
    assert projekt.inhalt_revision == revision_vorher + 1

    zweiter = _anlegen(liste, akteur, projekt, name="Zweiter Test")
    assert zweiter.kennung == "T-2"


def test_nummern_zaehlen_je_projekt_getrennt(liste, akteur, projekt, projekt_b):
    _anlegen(liste, akteur, projekt)
    _anlegen(liste, akteur, projekt)
    assert _anlegen(liste, akteur, projekt_b).kennung == "T-1"


def test_chat_des_projekts_legt_an(liste, projekt, bindung):
    t = _anlegen(liste, _chat(bindung, projekt), projekt)
    assert _ereignisse(t)[0].akteur_name == "Chat A"


def test_gehoert_zu_als_kennung_oder_objekt_und_von_hand(liste, akteur, projekt):
    modul, ort = projekt.module.get(), projekt.arbeitsorte.get()
    t = _anlegen(
        liste,
        akteur,
        projekt,
        art=Test.VON_HAND,
        ausfuehrung="1. Anmelden\n2. Rechnung anlegen\n3. PDF öffnen",
        module=["kern"],
        arbeitsorte=[ort],
        pfadmuster=[" src/rechnung/** ", "", "src/rechnung/**", "vorlagen/*.html"],
    )
    assert t.art == Test.VON_HAND
    assert list(t.module.all()) == [modul] and list(t.arbeitsorte.all()) == [ort]
    assert t.pfadmuster == ["src/rechnung/**", "vorlagen/*.html"]  # bereinigt, ohne Doppelte
    daten = liste.als_daten(t)
    assert daten["module"] == ["kern"] and daten["arbeitsorte"] == ["repo"]
    assert daten["kennung"] == "T-1" and daten["art"] == "hand" and daten["zustand"] == "faellig"


@pytest.mark.parametrize(
    "angaben, meldung",
    [
        ({"name": "  "}, "Name"),
        ({"name": "x" * 161}, "zu lang"),
        ({"ausfuehrung": " \n "}, "Ausführung"),
        ({"art": "manchmal"}, "Art"),
        ({"pfadmuster": ["a" * 201]}, "Pfadmuster"),
        ({"pfadmuster": [f"src/{n}/**" for n in range(21)]}, "Pfadmuster"),
    ],
)
def test_ungueltige_angaben_legen_nichts_an(liste, akteur, projekt, angaben, meldung):
    with pytest.raises(dienst.DienstFehler, match=meldung):
        _anlegen(liste, akteur, projekt, **angaben)
    assert (
        not Test.objects.exists() and not Objektversion.objects.filter(objekt_typ="Test").exists()
    )


# --- „Gehört zu“ nur im eigenen Projekt, Befugnis ------------------------------------------------


def test_fremdes_modul_und_fremder_arbeitsort_sind_nicht_gefunden(liste, akteur, projekt):
    fremd = dienst.projekt_registrieren(
        akteur, kennung="synth-c", name="Synthetisches C", module=[("fremd", "Fremdes Modul")]
    )
    fremder_ort = dienst.arbeitsort_anlegen(akteur, fremd, kennung="fremdort", name="Fremder Ort")
    faelle = [
        {"module": [fremd.module.get()]},  # Objekt eines anderen Projekts
        {"module": ["fremd"]},  # Kennung, die es nur im anderen Projekt gibt
        {"arbeitsorte": [fremder_ort]},
        {"arbeitsorte": ["fremdort"]},
        {"module": ["kern", "gibt-es-nicht"]},
    ]
    for gehoert_zu in faelle:
        with pytest.raises(dienst.KeinZugriff) as fehler:
            _anlegen(liste, akteur, projekt, **gehoert_zu)
        assert str(fehler.value) == "Nicht gefunden.", gehoert_zu
    assert not Test.objects.exists()

    t = _anlegen(liste, akteur, projekt)
    with pytest.raises(dienst.KeinZugriff, match="Nicht gefunden."):
        liste.aendern(akteur, t, erwartete_revision=1, arbeitsorte=[fremder_ort])
    t.refresh_from_db()
    assert t.revision == 1 and not t.arbeitsorte.exists() and len(_versionen(t)) == 1


def test_abgeschaltetes_modul_und_unbestaetigter_arbeitsort_werden_abgelehnt(
    liste, akteur, projekt
):
    Modul.objects.filter(projekt=projekt).update(aktiv=False)
    with pytest.raises(dienst.DienstFehler, match="Modul kern ist nicht aktiv"):
        _anlegen(liste, akteur, projekt, module=["kern"])
    Arbeitsort.objects.filter(projekt=projekt).update(bestaetigt=False)
    with pytest.raises(dienst.DienstFehler, match="Arbeitsort repo ist noch nicht bestätigt"):
        _anlegen(liste, akteur, projekt, arbeitsorte=["repo"])
    assert not Test.objects.exists()


def test_ohne_befugnis_abgelehnt(liste, akteur, projekt, bindung_b, projekt_b, zweiter_mensch):
    t = _anlegen(liste, akteur, projekt)
    mensch = dienst.Akteur.aus_benutzer(zweiter_mensch)
    fremder_chat = _chat(bindung_b, projekt_b)

    with pytest.raises(dienst.KeinZugriff, match="darf nur der Owner"):
        _anlegen(liste, mensch, projekt)
    with pytest.raises(dienst.KeinZugriff, match="darf nur der Owner"):
        liste.aendern(mensch, t, erwartete_revision=1, name="Anders")
    with pytest.raises(dienst.KeinZugriff, match="darf nur der Owner"):
        liste.nicht_mehr_gebraucht(mensch, t, erwartete_revision=1, grund="weg")

    for aufruf in (
        lambda: _anlegen(liste, fremder_chat, projekt),
        lambda: liste.aendern(fremder_chat, t, erwartete_revision=1, name="Anders"),
        lambda: liste.nicht_mehr_gebraucht(fremder_chat, t, erwartete_revision=1, grund="weg"),
        lambda: liste.holen(fremder_chat, projekt, "T-1"),
        lambda: liste.liste(fremder_chat, projekt),
    ):
        with pytest.raises(dienst.KeinZugriff) as fehler:
            aufruf()
        assert str(fehler.value) == "Nicht gefunden."

    t.refresh_from_db()
    assert t.name == "Rechnung vom Formular bis zur PDF" and t.zustand == Test.FAELLIG
    assert Test.objects.count() == 1 and len(_versionen(t)) == 1 and len(_ereignisse(t)) == 1


# --- Ändern mit erwarteter Revision -----------------------------------------------------------------


def test_aendern_mit_erwarteter_revision(liste, akteur, projekt):
    t = _anlegen(liste, akteur, projekt, module=["kern"])

    t = liste.aendern(akteur, t, erwartete_revision=1, name="Rechnung Ende zu Ende")
    assert t.revision == 2 and t.name == "Rechnung Ende zu Ende"
    assert t.ausfuehrung == "uv run pytest tests/test_durchgang.py"  # nur Angegebenes ändert sich
    assert [m.kennung for m in t.module.all()] == ["kern"]
    versionen = _versionen(t)
    assert [v.nummer for v in versionen] == [1, 2]
    assert versionen[1].daten["name"] == "Rechnung Ende zu Ende"
    assert versionen[0].daten["name"] == "Rechnung vom Formular bis zur PDF"
    ereignisse = _ereignisse(t)
    assert [e.ereignis for e in ereignisse] == ["Test angelegt", "Test geändert"]
    assert ereignisse[1].version == versionen[1] and ereignisse[1].revision == "2"

    with pytest.raises(dienst.Konflikt, match="T-1 wurde inzwischen geändert"):
        liste.aendern(akteur, t, erwartete_revision=1, name="Veraltet")
    t.refresh_from_db()
    assert t.name == "Rechnung Ende zu Ende" and t.revision == 2 and len(_versionen(t)) == 2

    t = liste.aendern(
        akteur,
        t,
        erwartete_revision=2,
        module=[],
        arbeitsorte=["repo"],
        pfadmuster=["src/**"],
        art=Test.VON_HAND,
        ausfuehrung="1. Seite öffnen",
        beschreibung="",
    )
    assert t.revision == 3 and not t.module.exists()
    assert [o.kennung for o in t.arbeitsorte.all()] == ["repo"] and t.pfadmuster == ["src/**"]
    assert t.art == Test.VON_HAND and t.ausfuehrung == "1. Seite öffnen" and t.beschreibung == ""
    assert _versionen(t)[2].daten == liste.als_daten(t)


def test_aendern_ohne_unterschied_schreibt_nichts(liste, akteur, projekt):
    t = _anlegen(liste, akteur, projekt, module=["kern"])
    t = liste.aendern(akteur, t, erwartete_revision=1, name=t.name, module=[projekt.module.get()])
    assert t.revision == 1 and len(_versionen(t)) == 1 and len(_ereignisse(t)) == 1


def test_aendern_prueft_die_angaben(liste, akteur, projekt):
    t = _anlegen(liste, akteur, projekt)
    for angaben, meldung in (
        ({"name": ""}, "Name"),
        ({"ausfuehrung": ""}, "Ausführung"),
        ({"art": "x"}, "Art"),
    ):
        with pytest.raises(dienst.DienstFehler, match=meldung):
            liste.aendern(akteur, t, erwartete_revision=1, **angaben)
    t.refresh_from_db()
    assert t.revision == 1 and len(_versionen(t)) == 1


def test_schon_zugeordnetes_abgeschaltetes_teil_blockiert_keine_aenderung(liste, akteur, projekt):
    t = _anlegen(liste, akteur, projekt, module=["kern"], arbeitsorte=["repo"])
    Modul.objects.filter(projekt=projekt).update(aktiv=False)
    Arbeitsort.objects.filter(projekt=projekt).update(aktiv=False)

    # Eine Schnittstelle schickt alle Felder mit: Unverändertes darf weder scheitern noch schreiben.
    t = liste.aendern(akteur, t, erwartete_revision=1, module=["kern"], arbeitsorte=["repo"])
    assert t.revision == 1 and len(_versionen(t)) == 1
    t = liste.aendern(
        akteur, t, erwartete_revision=1, name="Neuer Name", module=["kern"], arbeitsorte=["repo"]
    )
    assert t.revision == 2 and t.name == "Neuer Name"
    assert [m.kennung for m in t.module.all()] == ["kern"]
    assert [o.kennung for o in t.arbeitsorte.all()] == ["repo"]

    # Neu dazunehmen lässt sich ein abgeschalteter Teil weiterhin nicht.
    t = liste.aendern(akteur, t, erwartete_revision=2, module=[], arbeitsorte=[])
    with pytest.raises(dienst.DienstFehler, match="Modul kern ist nicht aktiv"):
        liste.aendern(akteur, t, erwartete_revision=3, module=["kern"])
    with pytest.raises(dienst.DienstFehler, match="Arbeitsort repo ist nicht aktiv"):
        liste.aendern(akteur, t, erwartete_revision=3, arbeitsorte=["repo"])
    t.refresh_from_db()
    assert t.revision == 3 and not t.module.exists() and not t.arbeitsorte.exists()


def test_gehoert_zu_als_einzelner_text_und_in_falscher_form(liste, akteur, projekt):
    t = _anlegen(
        liste,
        akteur,
        projekt,
        module="kern",  # ein Text ist eine Kennung, nicht eine Folge von Zeichen
        arbeitsorte="repo",
        pfadmuster="src/**\n\nvorlagen/*.html",  # ein Text ist ein Muster je Zeile
    )
    assert [m.kennung for m in t.module.all()] == ["kern"]
    assert [o.kennung for o in t.arbeitsorte.all()] == ["repo"]
    assert t.pfadmuster == ["src/**", "vorlagen/*.html"]

    for angaben in ({"pfadmuster": 5}, {"module": 5}, {"arbeitsorte": 7.5}):
        with pytest.raises(dienst.DienstFehler, match="Liste"):
            liste.aendern(akteur, t, erwartete_revision=1, **angaben)
    t.refresh_from_db()
    assert t.revision == 1 and len(_versionen(t)) == 1


def test_gehoert_zu_prueft_den_stand_der_datenbank_nicht_das_uebergebene_objekt(
    liste, akteur, projekt
):
    ort = Arbeitsort.objects.get(projekt=projekt, kennung="repo")
    Arbeitsort.objects.filter(pk=ort.pk).update(bestaetigt=False)
    assert ort.bestaetigt  # das Objekt in der Hand ist veraltet
    with pytest.raises(dienst.DienstFehler, match="Arbeitsort repo ist noch nicht bestätigt"):
        _anlegen(liste, akteur, projekt, arbeitsorte=[ort])
    assert not Test.objects.exists()


# --- Nicht mehr gebraucht: nie löschen --------------------------------------------------------------


def test_nicht_mehr_gebraucht_mit_grund(liste, akteur, projekt):
    t = _anlegen(liste, akteur, projekt)

    with pytest.raises(dienst.DienstFehler, match="Grund"):
        liste.nicht_mehr_gebraucht(akteur, t, erwartete_revision=1, grund="  ")
    with pytest.raises(dienst.Konflikt, match="T-1 wurde inzwischen geändert"):
        liste.nicht_mehr_gebraucht(akteur, t, erwartete_revision=7, grund="Modul entfällt")
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG and t.revision == 1

    t = liste.nicht_mehr_gebraucht(akteur, t, erwartete_revision=1, grund="Modul entfällt")
    assert t.zustand == Test.NICHT_MEHR_GEBRAUCHT and t.grund == "Modul entfällt"
    assert t.faellig_seit is None and t.faellig_grund == ""  # außer Betrieb ist nichts fällig
    assert t.revision == 2
    version = _versionen(t)[-1]
    assert version.nummer == 2 and version.daten["zustand"] == "nicht_mehr_gebraucht"
    assert version.daten["grund"] == "Modul entfällt"
    ereignis = _ereignisse(t)[-1]
    assert ereignis.ereignis == "Test nicht mehr gebraucht" and ereignis.version == version
    assert "Modul entfällt" in ereignis.anlass

    # Der Eintrag bleibt stehen und ist danach unveränderlich.
    assert Test.objects.filter(pk=t.pk).exists()
    with pytest.raises(dienst.Konflikt, match="T-1 wird nicht mehr gebraucht"):
        liste.aendern(akteur, t, erwartete_revision=2, name="Doch wieder")
    with pytest.raises(dienst.Konflikt, match="T-1 wird nicht mehr gebraucht"):
        liste.nicht_mehr_gebraucht(akteur, t, erwartete_revision=2, grund="nochmal")
    assert len(_versionen(t)) == 2

    # Die Nummer wird nicht neu vergeben.
    assert _anlegen(liste, akteur, projekt, name="Nachfolger").kennung == "T-2"


# --- Lesen ------------------------------------------------------------------------------------------


def test_holen_und_liste(liste, akteur, projekt, projekt_b, bindung):
    erster = _anlegen(liste, akteur, projekt)
    zweiter = _anlegen(liste, akteur, projekt, name="Zweiter")
    _anlegen(liste, akteur, projekt_b, name="Im anderen Projekt")
    chat = _chat(bindung, projekt)

    assert liste.liste(chat, projekt) == [erster, zweiter]
    for kennung in ("T-2", "t-2", "2", 2):
        assert liste.holen(chat, projekt, kennung) == zweiter
    for kennung in ("T-3", "T-0", "M-1", "", None, "T-x"):
        with pytest.raises(dienst.KeinZugriff, match="Nicht gefunden."):
            liste.holen(akteur, projekt, kennung)
    # T-1 gibt es in beiden Projekten; geholt wird immer der des genannten Projekts.
    assert liste.holen(akteur, projekt_b, "T-1").name == "Im anderen Projekt"

    ereignisse_vorher = Ereignis.objects.count()
    liste.liste(akteur, projekt)
    liste.holen(akteur, projekt, "T-1")
    assert Ereignis.objects.count() == ereignisse_vorher  # Lesen schreibt kein Ereignis


def test_als_daten_nennt_alle_angaben(liste, akteur, projekt):
    t = _anlegen(liste, akteur, projekt, module=["kern"], pfadmuster=["src/**"])
    assert liste.als_daten(t) == {
        "kennung": "T-1",
        "name": "Rechnung vom Formular bis zur PDF",
        "beschreibung": "Beweist, dass Eingabe, Berechnung und Ausgabe zusammenpassen.",
        "module": ["kern"],
        "arbeitsorte": [],
        "pfadmuster": ["src/**"],
        "ausfuehrung": "uv run pytest tests/test_durchgang.py",
        "art": "automatisch",
        "ort": "",
        "ort_grund": "",
        "zustand": "faellig",
        "grund": "",
        "faellig_seit": t.faellig_seit.isoformat(),
        "faellig_grund": "neu angelegt",
        "revision": 1,
    }


# --- Ablage für die Folgeschritte (Fälligkeit, Läufe) ---------------------------------------------


def test_ablage_haelt_faelligkeit_und_lauf(liste, akteur, projekt, bindung):
    """Die Schritte 2 und 3 ändern keine Tabellen mehr: Die Spalten müssen jetzt stehen."""
    t = _anlegen(liste, akteur, projekt)
    assert t.faellig_seit is not None and t.faellig_grund == "neu angelegt"
    assert [z for z, _ in Test.ZUSTAENDE] == [
        "neu",
        "faellig",
        "laeuft",
        "bestanden",
        "fehlgeschlagen",
        "nicht_mehr_gebraucht",
    ]

    lauf = Testlauf.objects.create(
        test=t,
        stand="abc1234",
        befehl="uv run pytest tests/test_durchgang.py",
        gemeldet_von="Chat A",
        bindung=bindung,
    )
    assert lauf.ausgang == Testlauf.LAEUFT and lauf.beendet_am is None
    assert lauf.begonnen_am is not None and lauf.ausgabe == "" and lauf.benutzer is None
    lauf.ausgang, lauf.beendet_am, lauf.ausgabe = Testlauf.BESTANDEN, timezone.now(), "1 passed"
    lauf.save()
    assert list(t.laeufe.all()) == [lauf]
    assert {a for a, _ in Testlauf.AUSGAENGE} == {"laeuft", "bestanden", "fehlgeschlagen"}


def test_migration_ist_nur_additiv():
    modul = importlib.import_module("steuerung.migrations.0043_testliste")
    arten = {type(op) for op in modul.Migration.operations}
    assert arten <= {migrations.CreateModel, migrations.AddConstraint, migrations.AddField}
    angelegt = {
        op.name for op in modul.Migration.operations if isinstance(op, migrations.CreateModel)
    }
    assert angelegt == {"Test", "Testlauf"}
