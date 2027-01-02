"""Pflegeregeln (Freds Auftrag vom 05.12.2026): Was jeder Chat von KI-PM zuerst bekommt, ist ein
kurzer Eintrag mit Fassung, den Fred im Browser liest und ändert. Er passt immer ganz durch die
Längengrenze der KI-Programme; Sonderregeln stehen beim Werkzeug, und was nicht schiefgehen darf,
prüft der Server.

Belegfall (gemessen am 05.12.2026): Der Anweisungstext hatte 10 220 Zeichen, Claude gab davon
4096 an den Chat weiter; die Sätze „gib dem Auftrag seine Kapitel mit“ und „melde nach jeder
Arbeitsrunde den Stand“ standen dahinter."""

import pytest
from django.urls import reverse

from steuerung import akte, dienst, handbuch, mcp, pflegeregeln
from steuerung.models import Auftrag, Ereignis
from tests import test_mcp
from tests.conftest import arbeitspaket
from tests.test_mcp import _rpc, _werkzeug

pytestmark = pytest.mark.django_db
pc_zugang = test_mcp.pc_zugang  # Fixture wiederverwenden

# Kleinste bekannte Grenze eines KI-Programms für Server-Anweisungen und Werkzeugbeschreibungen.
KLEINSTE_GRENZE = 2048


@pytest.fixture
def kapitel(akteur, projekt):
    return akte.text_anlegen(
        akteur, projekt, titel="Betrieb", text="Betrieb: lokal auf dem PC.", handbuch="kapitel"
    )


def _anweisungen(client, zugang) -> str:
    return _rpc(client, zugang.klartext, "initialize").json()["result"]["instructions"]


# --- Der Zettel passt immer durch ------------------------------------------------------------


def test_anweisungen_bleiben_unter_der_kleinsten_grenze(client, pc_zugang):
    text = _anweisungen(client, pc_zugang)
    assert len(text) <= 1800, len(text)
    assert "Pflegeregeln (Fassung 1)" in text
    assert pflegeregeln.AUSLIEFERUNG in text


def test_auch_die_laengste_erlaubte_fassung_passt(client, akteur, pc_zugang):
    voll = "x" * pflegeregeln.GRENZE
    pflegeregeln.aendern(akteur, voll, erwartete_fassung=1, grund="Probe der Grenze")
    text = _anweisungen(client, pc_zugang)
    assert voll in text and len(text) <= 1800 < KLEINSTE_GRENZE


def test_kein_werkzeugtext_wird_abgeschnitten():
    for w in mcp.werkzeugliste():
        assert len(w["description"]) <= KLEINSTE_GRENZE, (w["name"], len(w["description"]))
        for feld, schema in w["inputSchema"]["properties"].items():
            laenge = len(schema.get("description", ""))
            assert laenge <= KLEINSTE_GRENZE, (w["name"], feld, laenge)


def test_auslieferung_nennt_die_regeln_fuer_jeden_chat():
    text = pflegeregeln.AUSLIEFERUNG
    assert len(text) <= pflegeregeln.GRENZE
    for wort in (
        "Frag Fred, bevor du",
        "fred_sagte",
        "Erfinde sie nie",
        "Arbeit, Aufgaben und Issues führst du nur in KI-PM",
        "Größeres schlägst du Fred für KI-PM vor",
        "keine parallelen Auftragsdateien",
        "Handbuch",
        "kipm_uebernehmen",
        "kipm_fortschritt",
        "grundlage_geaendert",
        "Kapitel",
        "Freds Anweisung",
        "Widersprüche",
    ):
        assert wort in text, wort


# --- Ein Eintrag mit Fassung, den Fred ändert -----------------------------------------------


def test_fred_aendert_die_pflegeregeln_im_browser(client, owner_client, pc_zugang):
    seite = owner_client.get(reverse("verbindungen")).content.decode()
    assert "Pflegeregeln" in seite and "Fassung 1" in seite
    assert "Frag Fred, bevor du" in seite

    formular = owner_client.get(reverse("pflegeregeln")).content.decode()
    assert "<textarea" in formular and str(pflegeregeln.GRENZE) in formular

    neu = "1. Frag Fred zuerst.\n2. Melde nach jeder Runde den Stand."
    antwort = owner_client.post(
        reverse("pflegeregeln"),
        {"text": neu, "grund": "gekürzt", "erwartete_fassung": 1},
    )
    assert antwort.status_code == 302
    assert pflegeregeln.aktuell() == (2, neu)
    assert "Pflegeregeln (Fassung 2)" in _anweisungen(client, pc_zugang)
    assert "Melde nach jeder Runde den Stand." in _anweisungen(client, pc_zugang)
    seite = owner_client.get(reverse("verbindungen")).content.decode()
    assert "Fassung 2" in seite and "gekürzt" in seite


def test_konflikt_im_browser_behaelt_freds_text_und_laesst_ihn_speichern(akteur, owner_client):
    """Befund der Gegenprüfung: Ändert der Assistent, während Fred tippt, bleibt Freds Text im
    Feld, die Seite nennt die neue Fassung, und das nächste Speichern gelingt."""
    pflegeregeln.aendern(akteur, "1. Vom Assistenten.", erwartete_fassung=1, grund="dazwischen")
    eingabe = {"text": "1. Freds Text.", "grund": "meine Fassung", "erwartete_fassung": 1}
    antwort = owner_client.post(reverse("pflegeregeln"), eingabe)
    assert antwort.status_code == 200
    seite = antwort.content.decode()
    assert "Fassung 2" in seite and "dazwischen" in seite
    assert "noch nichts gespeichert" in seite and "Jetzt gilt Fassung 2" in seite
    assert "1. Freds Text." in seite and "1. Vom Assistenten." in seite
    assert 'name="erwartete_fassung" value="2"' in seite
    assert pflegeregeln.aktuell()[0] == 2

    antwort = owner_client.post(reverse("pflegeregeln"), eingabe | {"erwartete_fassung": 2})
    assert antwort.status_code == 302
    assert pflegeregeln.aktuell() == (3, "1. Freds Text.")


def test_zu_lang_leer_und_veraltet_werden_abgelehnt(akteur):
    with pytest.raises(dienst.DienstFehler, match="höchstens"):
        pflegeregeln.aendern(
            akteur, "x" * (pflegeregeln.GRENZE + 1), erwartete_fassung=1, grund="g"
        )
    with pytest.raises(dienst.DienstFehler, match="leer"):
        pflegeregeln.aendern(akteur, "  ", erwartete_fassung=1, grund="g")
    with pytest.raises(dienst.DienstFehler, match="Grund"):
        pflegeregeln.aendern(akteur, "Regel", erwartete_fassung=1, grund=" ")
    pflegeregeln.aendern(akteur, "Regel", erwartete_fassung=1, grund="neu")
    with pytest.raises(dienst.Konflikt, match="Fassung 2"):
        pflegeregeln.aendern(akteur, "Andere", erwartete_fassung=1, grund="veraltet")
    assert pflegeregeln.aktuell() == (2, "Regel")


def test_nur_owner_oder_sein_assistent_aendert(zweiter_mensch, akteur, bindung):
    with pytest.raises(dienst.KeinZugriff):
        pflegeregeln.aendern(
            dienst.Akteur.aus_benutzer(zweiter_mensch), "x", erwartete_fassung=1, grund="g"
        )
    with pytest.raises(dienst.KeinZugriff):
        pflegeregeln.aendern(
            dienst.Akteur.aus_bindung(bindung), "x", erwartete_fassung=1, grund="g"
        )
    assert pflegeregeln.aktuell()[0] == 1


def test_chat_liest_und_aendert_nur_mit_freds_worten(client, pc_zugang, bindung):
    fehler, daten = _werkzeug(client, bindung.klartext, "kipm_pflegeregeln", fred_sagte=None)
    assert not fehler and daten["pflegeregeln"]["fassung"] == 1
    assert daten["pflegeregeln"]["text"] == pflegeregeln.AUSLIEFERUNG
    assert daten["pflegeregeln"]["grenze"] == pflegeregeln.GRENZE

    argumente = {"text": "1. Neu.", "erwartete_fassung": 1, "grund": "Fred will es kürzer"}
    fehler, daten = _werkzeug(
        client, pc_zugang.klartext, "kipm_pflegeregeln_aendern", fred_sagte=None, **argumente
    )
    assert fehler and "fred_sagte" in daten["fehler"]
    fehler, daten = _werkzeug(client, bindung.klartext, "kipm_pflegeregeln_aendern", **argumente)
    assert fehler and pflegeregeln.aktuell()[0] == 1
    fehler, daten = _werkzeug(client, pc_zugang.klartext, "kipm_pflegeregeln_aendern", **argumente)
    assert not fehler, daten
    assert daten["pflegeregeln"] == {
        "fassung": 2,
        "text": "1. Neu.",
        "grenze": pflegeregeln.GRENZE,
        "grund": "Fred will es kürzer",
    }
    assert pflegeregeln.verlauf()[0].fassung == 2
    ereignis = Ereignis.objects.filter(objekt_typ="Pflegeregeln").get()
    assert ereignis.objekt_kennung == "Fassung 2"
    assert "Fred will es kürzer" in ereignis.anlass and "Fred sagte" in ereignis.anlass


# --- Sonderregeln stehen beim Werkzeug -------------------------------------------------------


def _beschreibung(name: str) -> str:
    return next(w["description"] for w in mcp.werkzeugliste() if w["name"] == name)


def test_sonderregeln_stehen_beim_werkzeug():
    assert "W2 (Chat → Werkbank direkt)" in _beschreibung("kipm_w1_erlaubnisse")
    assert "ausschließlich eine vom Owner gespeicherte" in _beschreibung("kipm_w1_auftrag_anlegen")
    assert "echte Rückfrage" in _beschreibung("kipm_w1_auftrag_anlegen")
    assert "Nutzerabnahme gibt es nicht" in _beschreibung("kipm_auftraege")
    assert "nach jeder Arbeitsrunde" in _beschreibung("kipm_fortschritt")
    assert "bindend" in _beschreibung("kipm_lesen")
    assert "Kapiteländerung" in _beschreibung("kipm_ergebnis")
    assert "kipm_auftraege" in _beschreibung("kipm_auftrag_anlegen")
    assert "Anlegen und planen" in _beschreibung("kipm_planen")
    assert "nie fred_sagte" in _beschreibung("kipm_aktionen")
    assert "teilen" in _beschreibung("kipm_text_anlegen")
    assert "Folgen Fred nennen" in _beschreibung("kipm_verschieben_pruefen")
    assert "nach_lieferung" in _beschreibung("kipm_warten_auf_lieferung")


# --- Was nicht schiefgehen darf, prüft der Server --------------------------------------------


def _planen(client, zugang, auftrag, **argumente):
    return _werkzeug(
        client,
        zugang.klartext,
        "kipm_planen",
        projekt=auftrag.projekt.kennung,
        auftrag=auftrag.nummer,
        **argumente,
    )


def test_chat_gibt_im_projekt_mit_handbuch_nicht_ohne_kapitel_frei(
    client, akteur, projekt, pc_zugang, kapitel
):
    a = arbeitspaket(akteur, projekt)
    fehler, daten = _planen(client, pc_zugang, a, freigeben=True)
    assert fehler, daten
    assert "kapitel" in daten["fehler"] and "U-" in daten["fehler"]
    a.refresh_from_db()
    assert a.zustand == Auftrag.ENTWURF

    fehler, daten = _planen(client, pc_zugang, a, freigeben=True, kapitel=[kapitel.kennung])
    assert not fehler, daten
    assert daten["auftrag"]["zustand"] == Auftrag.FREIGEGEBEN


def test_ausdruecklich_ohne_kapitel_gibt_frei(client, akteur, projekt, pc_zugang, kapitel):
    a = arbeitspaket(akteur, projekt)
    fehler, daten = _planen(client, pc_zugang, a, freigeben=True, kapitel=[])
    assert not fehler, daten
    assert daten["auftrag"]["zustand"] == Auftrag.FREIGEGEBEN


def test_ohne_handbuch_und_von_hand_bleibt_alles_wie_bisher(
    client, akteur, projekt, projekt_b, pc_zugang, kapitel
):
    ohne_handbuch = arbeitspaket(akteur, projekt_b)
    fehler, daten = _planen(client, pc_zugang, ohne_handbuch, freigeben=True)
    assert not fehler, daten
    von_hand = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, von_hand)  # Fred in der Oberfläche
    von_hand.refresh_from_db()
    assert von_hand.zustand == Auftrag.FREIGEGEBEN


def test_auch_die_stufenregel_gibt_nicht_ohne_kapitel_frei(
    client, owner_client, akteur, projekt, pc_zugang, kapitel
):
    """Stufe A gibt ohne Freds Worte frei: Gerade dann muss der Auftrag seine Kapitel kennen."""
    from tests.test_stufenregel import _regel

    _regel(owner_client, projekt, pc_zugang, a=True, b=False)
    a = arbeitspaket(akteur, projekt)
    werte = {"projekt": projekt.kennung, "auftrag": a.nummer, "revision": a.revision_nr}
    fehler, daten = _werkzeug(
        client, pc_zugang.klartext, "kipm_planung_freigeben", fred_sagte=None, **werte
    )
    assert fehler and "kapitel" in daten["fehler"], daten
    a.refresh_from_db()
    assert a.zustand == Auftrag.ENTWURF

    handbuch.auftrag_kapitel_setzen(akteur, a, [kapitel])
    fehler, daten = _werkzeug(
        client, pc_zugang.klartext, "kipm_planung_freigeben", fred_sagte=None, **werte
    )
    assert not fehler, daten
    a.refresh_from_db()
    assert a.zustand == Auftrag.FREIGEGEBEN


def test_anlegen_mit_freigabe_ohne_kapitel_legt_nichts_an(
    client, akteur, projekt, pc_zugang, kapitel
):
    plan = {
        "projekt": projekt.kennung,
        "titel": "Sicherung prüfen",
        "text": "Probe",
        "ziel": "Sicherung läuft.",
        "nicht_ziele": "keine",
        "arbeitsort": "repo",
        "schreibumfang": ["docs/**"],
        "abnahmekriterien": ["Sicherung liegt vor"],
        "freigeben": True,
    }
    fehler, daten = _werkzeug(client, pc_zugang.klartext, "kipm_auftrag_anlegen", **plan)
    assert fehler and "kapitel" in daten["fehler"]
    assert not Auftrag.objects.filter(titel="Sicherung prüfen").exists()

    fehler, daten = _werkzeug(
        client, pc_zugang.klartext, "kipm_auftrag_anlegen", kapitel=[kapitel.kennung], **plan
    )
    assert not fehler, daten
    assert daten["auftrag"]["zustand"] == Auftrag.FREIGEGEBEN
    assert [k["kennung"] for k in daten["auftrag"]["handbuch"]["kapitel"]] == [kapitel.kennung]


def test_uebernahme_nennt_das_fehlende_kapitel(client, akteur, projekt, bindung, kapitel):
    a = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, a)  # von Hand, ohne Kapitel
    a.refresh_from_db()
    fehler, daten = _werkzeug(
        client, bindung.klartext, "kipm_uebernehmen", auftrag=a.nummer, revision=a.revision_nr
    )
    assert not fehler, daten
    hinweis = daten["auftrag"]["handbuch"]["kapitel_fehlt"]
    assert "kein Kapitel" in hinweis and "kipm_projektkontext" in hinweis

    handbuch.auftrag_kapitel_setzen(akteur, a, [kapitel])
    fehler, daten = _werkzeug(client, bindung.klartext, "kipm_lesen", auftrag=a.nummer)
    assert not fehler and "kapitel_fehlt" not in daten["auftrag"]["handbuch"]
