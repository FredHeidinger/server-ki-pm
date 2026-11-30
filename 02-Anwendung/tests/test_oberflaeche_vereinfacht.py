"""KIPM-41 (Abschnitt 6 aus C:\\AIProgramming\\konzepte\\VEREINFACHUNG-GESAMTSYSTEM.md): Fred findet
Werkbank-Einstellungen, Zugänge und den Stand eines Auftrags ohne Suchen und versteht die
Begriffe. Erwartungen aus dem Bericht, nicht aus dem Code abgeleitet."""

import pytest
from django.urls import reverse

from steuerung import werkbank
from tests.conftest import arbeitspaket

pytestmark = pytest.mark.django_db


def _html(client, name, **kw):
    antwort = client.get(reverse(name, kwargs=kw))
    assert antwort.status_code == 200
    return antwort.content.decode()


# --- Verbindungen ----------------------------------------------------------------------------


def test_zugangsliste_steht_vor_github_und_werkbaenken(owner_client, w_instanz):
    html = _html(owner_client, "verbindungen")
    assert html.index("Verbundene Programme") < html.index("GitHub verbinden")
    assert html.index("Verbundene Programme") < html.index("KI-Werkbänke")


def test_erlaubte_projekte_sind_sichtbar_nicht_zugeklappt(owner_client, w_instanz, projekt):
    html = _html(owner_client, "verbindungen")
    assert "<summary>Erlaubte Projekte</summary>" not in html
    karte = html.split(f'<p class="eintragtitel">{w_instanz.name}')[1].split("</li>")[0]
    assert "Erlaubte Projekte" in karte
    assert f'value="{projekt.pk}" checked' in karte
    assert "Erlaubte Projekte speichern" in karte


def test_fehlender_arbeitsort_verweist_mit_link_auf_die_projekteinstellungen(
    owner_client, akteur, projekt_b
):
    werkbank.instanz_anlegen(akteur, name="Zweite Werkbank", projekte=[projekt_b])
    projekt_b.arbeitsorte.update(bestaetigt=False)
    html = _html(owner_client, "verbindungen")
    ziel = reverse("projekt_einstellungen", kwargs={"kennung": projekt_b.kennung})
    karte = html.split('<p class="eintragtitel">Zweite Werkbank')[1].split("</li>")[0]
    assert f'href="{ziel}' in karte


def test_w1_formular_nennt_das_programm_nicht_einen_chat(owner_client, w_instanz):
    html = _html(owner_client, "verbindungen")
    assert "Verbundener Chat" not in html
    assert "Programm (Zugang)" in html
    assert "alle Claude-Sitzungen auf diesem PC" in html


def test_w1_text_behauptet_nicht_mehr_start_und_integration_fehlen(owner_client):
    html = _html(owner_client, "verbindungen")
    assert "Start und Integration sind noch nicht verfügbar" not in html


def test_pruefseite_heisst_wie_die_verbindungsseite(owner_client, bindung):
    html = _html(owner_client, "zugang_pruefen", bindung_id=bindung.pk)
    assert "› " in html and "Konto &amp; KI verbinden" in html
    assert "← KI verbinden" not in html


# --- Auftragsseite ---------------------------------------------------------------------------


def test_ausfuehrung_steht_nach_auftrag_und_ergebnis(owner_client, akteur, projekt, w_pbindung):
    a = arbeitspaket(akteur, projekt)
    werkbank.zuweisen(akteur, a, w_pbindung, freigeben=True)
    html = _html(owner_client, "auftrag_detail", auftrag_id=a.pk)
    assert html.index('id="auftrag"') < html.index('id="werkbank"')
    assert html.index('id="ergebnis"') < html.index('id="werkbank"')


def test_technische_angaben_der_ausfuehrung_sind_eingeklappt(
    owner_client, akteur, projekt, w_pbindung
):
    a = arbeitspaket(akteur, projekt)
    werkbank.zuweisen(akteur, a, w_pbindung, freigeben=True)
    html = _html(owner_client, "auftrag_detail", auftrag_id=a.pk)
    technik = html.split("<summary>Technische Angaben</summary>")[1].split("</details>")[0]
    assert "Zuweisungsfassung" in technik
    vor_technik = html.split("<summary>Technische Angaben</summary>")[0]
    assert "Zuweisungsfassung" not in vor_technik.split('id="werkbank"')[1]


def test_arbeitsort_und_schreibumfang_sind_erklaert(owner_client, akteur, projekt):
    a = arbeitspaket(akteur, projekt)
    html = _html(owner_client, "auftrag_detail", auftrag_id=a.pk)
    assert "Ordner, in dem gearbeitet wird" in html
    assert "Dateien, die geändert werden dürfen" in html
