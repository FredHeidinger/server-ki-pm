"""KIPM-43 (Vereinfachung V8): unbenutzte Wege stilllegen. Nach KIPM-40 gibt es keine Erteilen-Wege
für Vollmacht und W1-Erlaubnis mehr; ihre toten Reste verschwinden. Projektschlüssel bietet die
Oberfläche nicht an, Lieferautomatik-Werkzeuge weisen Werkbank-Aufträge ab (die beiden Tests dazu
sind von Anfang an grün: sie belegen einen schon erreichten Stand)."""

import pytest
from django.urls import reverse

from steuerung import dienst, forms, forms_delegation, lieferungen, views_delegation, werkbank
from steuerung.models import ChatBindung
from tests.conftest import arbeitspaket

pytestmark = pytest.mark.django_db


def test_tote_erteilen_reste_sind_entfernt():
    assert not hasattr(views_delegation, "erteilen")
    assert not hasattr(forms_delegation, "W1ErlaubnisForm")
    assert not hasattr(forms, "VollmachtForm")


def test_verbindungen_baut_kein_w1_formular_mehr(owner_client):
    antwort = owner_client.get(reverse("verbindungen"))
    assert antwort.status_code == 200
    assert "w1_form" not in antwort.context


def test_oberflaeche_legt_nur_pc_zugaenge_an(owner_client):
    owner_client.post(reverse("zugang_neu"), {"programm": "claude"})
    assert list(ChatBindung.objects.values_list("art", flat=True)) == [ChatBindung.ART_PC]


def test_lieferautomatik_weist_werkbank_auftraege_ab(akteur, projekt, w_pbindung):
    a = arbeitspaket(akteur, projekt)
    werkbank.zuweisen(akteur, a, w_pbindung, freigeben=True)
    a.refresh_from_db()
    with pytest.raises(dienst.Konflikt, match="nur für aktive Chat-Aufträge"):
        lieferungen.festlegen(akteur, a, a.revision_nr, bedarf=[], nur_lieferungen=True)
