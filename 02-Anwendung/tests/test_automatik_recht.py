"""KIPM-40 (Vereinfachung V2, Freds Entscheidung F2 vom 30.11.2026): ein Automatik-Recht je Programm
und Projekt statt Stufenregel, Vollmacht und W1-Erlaubnis. Neu ist der Haken „Aufträge anlegen und
planen“: Damit legt ein PC-Zugang Aufträge ohne fred_sagte an und plant sie; freigeben darf er dabei
nur mit Stufe A. Neue Vollmachten und W1-Erlaubnisse gibt es nicht mehr; bestehende laufen aus.
Bericht: C:\\AIProgramming\\konzepte\\VEREINFACHUNG-GESAMTSYSTEM.md."""

from datetime import timedelta

import pytest
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from steuerung import dienst, mcp, stufenregeln
from steuerung.models import Auftrag, Ereignis
from tests.conftest import arbeitspaket
from tests.test_mcp import _werkzeug

pytestmark = pytest.mark.django_db


@pytest.fixture
def codex(akteur):
    b, schluessel = dienst.bindung_anlegen(akteur, None, name="ChatGPT Desktop (Codex)")
    b.klartext = schluessel
    return b


def _recht(akteur, projekt, zugang, *, anlegen=True, stufe_a=False, stufe_b=False):
    return stufenregeln.erteilen(
        akteur,
        projekt,
        zugang=zugang,
        anlegen=anlegen,
        stufe_a=stufe_a,
        stufe_b=stufe_b,
        gueltig_bis=timezone.now() + timedelta(days=7),
    )


def _anlegen(client, zugang, projekt, **mehr):
    daten = {
        "projekt": projekt.kennung,
        "titel": "Exportfehler beheben",
        "text": "Export bricht ab.",
        "ziel": "Export läuft durch.",
        "nicht_ziele": "keine",
        "arbeitsort": projekt.arbeitsorte.first().kennung,
        "schreibumfang": ["export/**"],
        "abnahmekriterien": ["Export erzeugt eine Datei"],
        "fred_sagte": None,
    }
    daten.update(mehr)
    return _werkzeug(client, zugang.klartext, "kipm_auftrag_anlegen", **daten)


# --- Kriterium 1: anlegen und planen ohne fred_sagte ------------------------------------------


def test_ohne_recht_bleibt_fred_sagte_pflicht(client, projekt, codex):
    fehler, antwort = _anlegen(client, codex, projekt)
    assert fehler and "Frag Fred zuerst" in str(antwort)
    assert not Auftrag.objects.filter(titel="Exportfehler beheben").exists()


def test_mit_recht_legt_der_zugang_ohne_fred_sagte_an(client, akteur, projekt, codex):
    regel = _recht(akteur, projekt, codex)
    fehler, antwort = _anlegen(client, codex, projekt)
    assert not fehler, antwort
    a = Auftrag.objects.get(titel="Exportfehler beheben")
    assert a.zustand == Auftrag.ENTWURF
    assert Ereignis.objects.filter(
        objekt_kennung=a.nummer, anlass__contains=f"Stufenregel {regel.nummer}"
    ).exists()


def test_freigeben_beim_anlegen_braucht_stufe_a(client, akteur, projekt, codex):
    _recht(akteur, projekt, codex, anlegen=True, stufe_a=False)
    fehler, _ = _anlegen(client, codex, projekt, freigeben=True)
    assert fehler
    assert not Auftrag.objects.filter(titel="Exportfehler beheben").exists()


def test_mit_stufe_a_wird_beim_anlegen_freigegeben(client, akteur, projekt, codex):
    _recht(akteur, projekt, codex, anlegen=True, stufe_a=True)
    fehler, antwort = _anlegen(client, codex, projekt, freigeben=True)
    assert not fehler, antwort
    assert Auftrag.objects.get(titel="Exportfehler beheben").zustand == Auftrag.FREIGEGEBEN


def test_mit_recht_plant_der_zugang_ohne_fred_sagte(client, akteur, projekt, codex):
    _recht(akteur, projekt, codex)
    a = arbeitspaket(akteur, projekt)
    fehler, antwort = _werkzeug(
        client,
        codex.klartext,
        "kipm_planen",
        projekt=projekt.kennung,
        auftrag=a.nummer,
        ziel="Neu formuliertes Ziel",
        fred_sagte=None,
    )
    assert not fehler, antwort
    a.refresh_from_db()
    assert a.aktuelle_revision.ziel == "Neu formuliertes Ziel"


def test_recht_gilt_nur_fuer_seinen_zugang_und_sein_projekt(
    client, akteur, projekt, projekt_b, codex
):
    _recht(akteur, projekt_b, codex)
    fehler, _ = _anlegen(client, codex, projekt)
    assert fehler
    claude, schluessel = dienst.bindung_anlegen(akteur, None, name="Claude Desktop")
    claude.klartext = schluessel
    _recht(akteur, projekt, claude)
    fehler, _ = _anlegen(client, codex, projekt)
    assert fehler


def test_recht_ohne_haken_anlegen_erlaubt_kein_anlegen(client, akteur, projekt, codex):
    _recht(akteur, projekt, codex, anlegen=False, stufe_a=True)
    fehler, _ = _anlegen(client, codex, projekt)
    assert fehler


def test_werkzeugliste_verlangt_fred_sagte_dort_nicht_mehr():
    eintraege = {w["name"]: w for w in mcp.werkzeugliste()}
    for name in ("kipm_auftrag_anlegen", "kipm_planen"):
        schema = eintraege[name]["inputSchema"]
        assert "fred_sagte" in schema["properties"]
        assert "fred_sagte" not in schema["required"]
    assert "fred_sagte" in eintraege["kipm_text_anlegen"]["inputSchema"]["required"]


# --- Kriterium 2: ein Ort für Automatik-Rechte, keine neuen Vollmachten oder W1 ---------------


def test_einstellungen_zeigen_einen_bereich_automatik_rechte(owner_client, projekt):
    html = owner_client.get(
        reverse("projekt_einstellungen", kwargs={"kennung": projekt.kennung})
    ).content.decode()
    assert "Automatik-Rechte" in html
    assert "Aufträge anlegen und planen" in html
    assert "+ Vollmacht erteilen" not in html


def test_neue_vollmachten_und_w1_erlaubnisse_gibt_es_nicht_mehr(owner_client):
    for name, kw in (("vollmacht_erteilen", {"kennung": "x"}), ("w1_erteilen", {})):
        with pytest.raises(NoReverseMatch):
            reverse(name, kwargs=kw)
    html = owner_client.get(reverse("verbindungen")).content.decode()
    assert "W1-Erlaubnis erteilen" not in html


def test_bestehende_w1_erlaubnis_steht_in_den_einstellungen_und_ist_widerrufbar(
    owner_client, akteur, projekt, bindung, w_pbindung
):
    from steuerung import werkbank

    w_pbindung.repo_fingerabdruck = "repo"
    w_pbindung.bereit = True
    w_pbindung.save()
    d = werkbank.delegation_erteilen(
        akteur,
        projekt,
        bindung,
        aktionen=["auftrag_anlegen", "freigeben", "zuweisen"],
        ziele=[w_pbindung],
        budget={"waehrung": "USD", "geld_mikro": 1, "zeit_ms": 1, "aufrufe": 1},
        gueltig_bis=timezone.now() + timedelta(days=1),
    )
    html = owner_client.get(
        reverse("projekt_einstellungen", kwargs={"kennung": projekt.kennung})
    ).content.decode()
    bereich = html.split("Automatik-Rechte")[1].split("</section>")[0]
    assert f"W1-{d.pk}" in bereich
    assert reverse("w1_widerrufen", kwargs={"delegation_id": d.pk}) in bereich


# --- Befunde der Gegenprüfung -------------------------------------------------------------------


def test_freigeben_als_text_braucht_ebenfalls_stufe_a(client, akteur, projekt, codex):
    _recht(akteur, projekt, codex, anlegen=True, stufe_a=False)
    fehler, _ = _anlegen(client, codex, projekt, freigeben="true")
    assert fehler
    assert not Auftrag.objects.filter(titel="Exportfehler beheben").exists()


def test_planen_ohne_freds_worte_nur_bei_entwuerfen(client, akteur, projekt, codex):
    """Kein Neuschnitt laufender oder freigegebener Aufträge ohne Fred."""
    _recht(akteur, projekt, codex, anlegen=True, stufe_a=True)
    a = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, a)
    fehler, _ = _werkzeug(
        client,
        codex.klartext,
        "kipm_planen",
        projekt=projekt.kennung,
        auftrag=a.nummer,
        ziel="Umgeschrieben",
        fred_sagte=None,
    )
    assert fehler
    a.refresh_from_db()
    assert a.zustand == Auftrag.FREIGEGEBEN and a.aktuelle_revision.ziel != "Umgeschrieben"


def test_lieferketten_trennen_braucht_freds_worte(client, akteur, projekt, codex):
    _recht(akteur, projekt, codex, anlegen=True)
    a = arbeitspaket(akteur, projekt)
    fehler, _ = _werkzeug(
        client,
        codex.klartext,
        "kipm_planen",
        projekt=projekt.kennung,
        auftrag=a.nummer,
        ziel="Anders",
        lieferketten_bestaetigt=True,
        fred_sagte=None,
    )
    assert fehler


def test_kaputter_inhalt_ergibt_400(client, codex, projekt):
    antwort = client.post(
        reverse("api_auftrag_anlegen"),
        data="{kein json",
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {codex.klartext}",
        HTTP_X_KIPM_PROJEKT=projekt.kennung,
    )
    assert antwort.status_code == 400


def test_wiederholung_nach_widerruf_liefert_die_fruehere_antwort(client, akteur, projekt, codex):
    regel = _recht(akteur, projekt, codex)
    fehler, erste = _anlegen(client, codex, projekt, anfrage_kennung="anlegen-1")
    assert not fehler, erste
    stufenregeln.widerrufen(akteur, regel)
    fehler, zweite = _anlegen(client, codex, projekt, anfrage_kennung="anlegen-1")
    assert not fehler, zweite
    assert zweite.get("wiederholt") is True
    assert Auftrag.objects.filter(titel="Exportfehler beheben").count() == 1
