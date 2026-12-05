"""Konzept 21.1: Führende Stelle pro Weg, ohne doppelte Auftragsführung."""

import json

import pytest

from steuerung import akte, mcp, pflegeregeln
from tests import test_mcp
from tests.test_mcp import _rpc, _werkzeug

pytestmark = pytest.mark.django_db
pc_zugang = test_mcp.pc_zugang  # Fixture wiederverwenden

# Was für jeden Chat gilt, steht in den Pflegeregeln; wer auf welchem Weg zur Werkbank führt,
# steht beim Werkzeug kipm_w1_erlaubnisse. Der Projektkontext nennt beides zusammen.
FUER_JEDEN_CHAT = ("nur in KI-PM", "fred_sagte", "keine parallelen Auftragsdateien")
WERKBANKWEGE = ("Fachakte", "technische Pakete", "W2", "W3")
KERNWORTE = FUER_JEDEN_CHAT + WERKBANKWEGE


def test_anweisungen_enthalten_die_regel():
    for wort in (*FUER_JEDEN_CHAT, "Aufgaben", "Issues"):
        assert wort in pflegeregeln.AUSLIEFERUNG, wort
    schild = next(
        w["description"] for w in mcp.werkzeugliste() if w["name"] == "kipm_w1_erlaubnisse"
    )
    for wort in (*WERKBANKWEGE, "Pakete"):
        assert wort in schild, wort
    assert akte.WEGE_ZUR_WERKBANK in schild and akte.WEGE_ZUR_WERKBANK in akte.ARBEIT_NUR_IN_KIPM


def test_regel_kommt_beim_verbindungsaufbau_an(client, pc_zugang):
    antwort = _rpc(client, pc_zugang.klartext, "initialize", {"protocolVersion": "2025-06-18"})
    anweisungen = antwort.json()["result"]["instructions"]
    assert all(w in anweisungen for w in FUER_JEDEN_CHAT)
    werkzeuge = _rpc(client, pc_zugang.klartext, "tools/list").json()["result"]["tools"]
    schild = next(w["description"] for w in werkzeuge if w["name"] == "kipm_w1_erlaubnisse")
    assert all(w in schild for w in WERKBANKWEGE)


def test_projektkontext_nennt_die_regel(client, bindung, projekt):
    fehler, daten = _werkzeug(client, bindung.klartext, "kipm_projektkontext", fred_sagte=None)
    assert not fehler
    text = json.dumps(daten, ensure_ascii=False)
    for wort in KERNWORTE:
        assert wort in text, wort


def test_regel_bleibt_auch_bei_knappem_budget(akteur, projekt):
    k = akte.kontext_erzeugen(akteur, projekt, budget=1500, _speichern=False)
    assert "Arbeitsregel" in k.manifest["abschnitte"]
    assert "Arbeitsregel" not in k.manifest["ausgelassen"]
    assert all(w in "\n".join(k.teile) for w in KERNWORTE)
