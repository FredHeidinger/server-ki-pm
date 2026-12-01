"""KIPM-45: Pro Aktion genau ein sichtbarer, funktionierender Weg. Auslöser: Auf der Auftragsseite
gab es bei einer laufenden Werkbank zwei „Abbrechen“; der obere meldete nur einen Konflikt, der
untere im Kasten „Ausführung“ wirkte (Fred fand ihn nicht). Erwartungen aus dem Auftrag, nicht aus
dem Code abgeleitet."""

import re

import pytest
from django.urls import reverse

from steuerung import dienst, werkbank
from steuerung.models import Auftrag, WerkbankAktion
from tests.conftest import arbeitspaket

pytestmark = pytest.mark.django_db


def _seite(client, auftrag_id):
    antwort = client.get(reverse("auftrag_detail", kwargs={"auftrag_id": auftrag_id}))
    assert antwort.status_code == 200
    return antwort.content.decode()


def _knoepfe(html, text):
    """Absendeknöpfe mit genau diesem Text (abgeschaltete Anzeigen zählen nicht)."""
    return re.findall(rf"<button[^>]*>{re.escape(text)}</button>", html)


def _aktion(client, auftrag_id, aktion, daten=None):
    antwort = client.post(
        reverse("auftrag_aktion", kwargs={"auftrag_id": auftrag_id, "aktion": aktion}),
        daten or {},
        follow=True,
    )
    assert antwort.status_code == 200
    return antwort.content.decode()


# --- Abbrechen und Bearbeitung ändern bei laufender Werkbank ---------------------------------


def test_laufende_werkbank_hat_genau_einen_abbrechen_knopf(owner_client, w_ausfuehrung):
    html = _seite(owner_client, w_ausfuehrung.auftrag_id)
    assert len(_knoepfe(html, "Abbrechen")) == 1
    assert len(_knoepfe(html, "Bearbeitung ändern")) == 1
    assert "Abbrechen – nicht möglich" not in html
    # Der eine Weg steht dort, wo er auch bei Chat-Aufträgen steht: unter „Weitere Aktionen“.
    weitere = html.split('<details class="weitere-aktionen">')[1].split("</details>")[0]
    assert len(_knoepfe(weitere, "Abbrechen")) == 1


def test_abbrechen_oben_haelt_die_werkbank_an(owner_client, w_ausfuehrung):
    a = w_ausfuehrung.auftrag
    html = _aktion(owner_client, a.pk, "abbrechen", {"erwartet": w_ausfuehrung.zustand})
    aktion = WerkbankAktion.objects.get(ausfuehrung=w_ausfuehrung)
    assert aktion.art == "abbrechen"
    assert "Abbruch angefordert" in html
    assert "Konflikt" not in html and "geht nur über" not in html
    a.refresh_from_db()
    assert a.zustand != Auftrag.ABGEBROCHEN  # erst nach bestätigtem Halt der Werkbank


def test_bearbeitung_aendern_oben_haelt_die_werkbank_an(owner_client, w_ausfuehrung):
    html = _aktion(owner_client, w_ausfuehrung.auftrag_id, "unklar")
    assert WerkbankAktion.objects.get(ausfuehrung=w_ausfuehrung).art == "bearbeitung_beenden"
    assert "Halt angefordert" in html


def test_nach_dem_halt_ist_abbrechen_abgeschaltet_mit_grund(owner_client, w_ausfuehrung):
    _aktion(owner_client, w_ausfuehrung.auftrag_id, "abbrechen")
    html = _seite(owner_client, w_ausfuehrung.auftrag_id)
    assert _knoepfe(html, "Abbrechen") == []
    assert "Abbrechen – nicht möglich" in html and "schon ein Halt angefordert" in html


def test_chat_auftrag_bricht_weiter_mit_begruendung_ab(owner_client, akteur, projekt):
    a = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, a)
    _aktion(owner_client, a.pk, "abbrechen", {"grund": "nicht mehr nötig"})
    a.refresh_from_db()
    assert a.zustand == Auftrag.ABGEBROCHEN


# --- Was während eines Werkbank-Laufs erlaubt bleibt, steht auch da ------------------------------


def test_termin_bleibt_waehrend_des_werkbank_laufs_aenderbar(owner_client, w_ausfuehrung):
    html = _seite(owner_client, w_ausfuehrung.auftrag_id)
    ziel = reverse(
        "auftrag_aktion", kwargs={"auftrag_id": w_ausfuehrung.auftrag_id, "aktion": "faellig"}
    )
    assert f'action="{ziel}"' in html


def test_verschieben_sagt_vorher_warum_es_bei_laufender_werkbank_nicht_geht(
    owner_client, w_ausfuehrung
):
    html = _seite(owner_client, w_ausfuehrung.auftrag_id)
    assert "Verschieben – nicht möglich" in html
    zeile = html.split("Verschieben – nicht möglich")[1].split("</p>")[0]
    assert "läuft auf einer KI-Werkbank" in zeile
    assert "Bearbeitung ist unklar" not in zeile  # den Knopf gibt es bei einer Werkbank nicht
    assert "Bearbeitung ändern" in zeile


# --- Werkbank-Verwaltung: Projekte nur über „Erlaubte Projekte“ -------------------------------


def test_verwaltung_hat_keinen_zweiten_weg_zum_pausieren(owner_client, akteur, projekt, projekt_b):
    inst, _ = werkbank.instanz_anlegen(akteur, name="Zwei Projekte", projekte=[projekt, projekt_b])
    werkbank.projekt_pausieren(akteur, inst, projekt_b, pausiert=True)
    html = owner_client.get(reverse("verbindungen")).content.decode()
    karte = html.split('<p class="eintragtitel">Zwei Projekte')[1].split("</li>")[0]
    assert "Erlaubte Projekte speichern" in karte
    assert _knoepfe(karte, "Pausieren") == [] and _knoepfe(karte, "Fortsetzen") == []
    assert "pausiert" in karte
