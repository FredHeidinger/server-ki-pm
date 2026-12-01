"""KIPM-46 (NEX-729 Punkt 3, Freds Entscheidung „a“ vom 01.12.2026): Meldet die Werkbank einen
Abschluss mit Lücken, beendet KI-PM die Ausführung von selbst -- über den Halt „abbrechen“ des
bestehenden Vertrags. Das Repo wird frei, der Auftrag bleibt BLOCKIERT mit seinem Grund."""

import pytest

from steuerung import views, werkbank
from steuerung.models import (
    AUSFUEHRUNG_AKTIV,
    Auftrag,
    Ereignis,
    Meldung,
    WerkbankAktion,
)
from tests.test_werkbank_aktionen import abgleich, ereignis

pytestmark = pytest.mark.django_db

LUECKEN = {
    "code": "ABSCHLUSS_UNVOLLSTAENDIG",
    "text": "Zustand des Auftrags: BLOCKIERT (nicht abgeschlossen).; Kriterium AK-1 ist nicht belegt.",
    "ausgang_unklar": False,
}


def _luecken(client, ausf, instanz):
    ereignis(client, ausf, instanz, "fehler", dict(LUECKEN))


def test_abschluss_mit_luecken_fordert_den_abbruch_an(client, w_ausfuehrung, w_instanz):
    _luecken(client, w_ausfuehrung, w_instanz)
    assert w_ausfuehrung.halt_zweck == "abbrechen"
    assert w_ausfuehrung.zustand == "abbruch_angefordert"
    a = w_ausfuehrung.auftrag
    a.refresh_from_db()
    assert a.zustand == Auftrag.BLOCKIERT  # blockiert bleibt sichtbar, nicht „in Arbeit“
    halte = abgleich(client, w_instanz)["halte"]
    assert [h["zweck"] for h in halte] == ["abbrechen"]
    assert halte[0]["ausfuehrung_id"] == str(w_ausfuehrung.ausfuehrung_id)
    assert not WerkbankAktion.objects.exists()  # kein Klick in Freds Namen


def test_eine_zweite_luecken_meldung_fordert_nicht_erneut_an(client, w_ausfuehrung, w_instanz):
    _luecken(client, w_ausfuehrung, w_instanz)
    _luecken(client, w_ausfuehrung, w_instanz)
    a = w_ausfuehrung.auftrag
    anforderungen = Ereignis.objects.filter(objekt_kennung=a.nummer, ereignis="Abbruch angefordert")
    assert anforderungen.count() == 1


def test_nach_der_bestaetigung_ist_das_repo_frei_und_der_auftrag_blockiert(
    client, w_ausfuehrung, w_instanz
):
    _luecken(client, w_ausfuehrung, w_instanz)
    body = ereignis(client, w_ausfuehrung, w_instanz, "abbruch_bestaetigt", {"commits_bleiben": []})
    assert body["technischer_zustand"] == "abgebrochen"  # Gegenprüfung: nicht „abschluss_gemeldet“
    assert w_ausfuehrung.zustand not in AUSFUEHRUNG_AKTIV
    assert w_ausfuehrung.halt_bestaetigt_am is not None
    a = w_ausfuehrung.auftrag
    a.refresh_from_db()
    assert a.zustand == Auftrag.BLOCKIERT
    assert not any(b.get("offen") for b in w_ausfuehrung.bedarf)  # kein Knopf ohne Ausführung
    meldung = Meldung.objects.filter(auftrag=a).order_by("-id").first()
    assert meldung.art in Meldung.BLOCKIERENDE
    assert "Repo" in meldung.text and "neu schneiden" in meldung.text.lower()
    assert abgleich(client, w_instanz)["halte"] == []


def test_auch_halt_bestaetigt_mit_zweck_abbrechen_laesst_ihn_blockiert(
    client, w_ausfuehrung, w_instanz
):
    # Gegenprüfung (Befund 1): der Vertrag erlaubt beide Bestätigungswege
    _luecken(client, w_ausfuehrung, w_instanz)
    ereignis(client, w_ausfuehrung, w_instanz, "halt_bestaetigt", {"zweck": "abbrechen"})
    assert w_ausfuehrung.zustand not in AUSFUEHRUNG_AKTIV
    a = w_ausfuehrung.auftrag
    a.refresh_from_db()
    assert a.zustand == Auftrag.BLOCKIERT


def test_der_hauptknopf_sagt_was_zu_tun_ist(client, w_ausfuehrung, w_instanz):
    # Gegenprüfung (Befund 2): vorher „In Arbeit … nichts zu tun“
    _luecken(client, w_ausfuehrung, w_instanz)
    ereignis(client, w_ausfuehrung, w_instanz, "abbruch_bestaetigt", {"commits_bleiben": []})
    a = w_ausfuehrung.auftrag
    a.refresh_from_db()
    h = views.hauptaktion(a)
    assert h["kurz"] and "neu schneiden" in h["satz"] and "nichts zu tun" not in h["satz"]


def test_freds_eigenes_abbrechen_bricht_weiter_ab(client, akteur, w_ausfuehrung, w_instanz):
    _luecken(client, w_ausfuehrung, w_instanz)
    aktion = werkbank.aktion_erstellen(akteur, w_ausfuehrung, "abbrechen")
    ereignis(client, w_ausfuehrung, w_instanz, "abbruch_bestaetigt", {"commits_bleiben": []})
    a = w_ausfuehrung.auftrag
    a.refresh_from_db()
    assert a.zustand == Auftrag.ABGEBROCHEN
    aktion.refresh_from_db()
    assert aktion.zustand == "ausgefuehrt"


@pytest.mark.parametrize(
    "daten",
    [
        {"code": "ABSCHLUSS_UNVOLLSTAENDIG", "text": "x", "paket": "p1"},  # nur ein Paket
        {"code": "ABSCHLUSS_UNVOLLSTAENDIG", "text": "x", "ausgang_unklar": True},
        {"code": "WSL_LESEPROBE_FEHLER", "text": "Halt der Werkbank"},
    ],
)
def test_andere_fehler_loesen_keinen_abbruch_aus(client, w_ausfuehrung, w_instanz, daten):
    ereignis(client, w_ausfuehrung, w_instanz, "fehler", daten)
    assert w_ausfuehrung.halt_zweck == ""
    assert abgleich(client, w_instanz)["halte"] == []
