"""KIPM-63: Die Auftragsliste eines Projekts erinnert an die Testliste.

Befund aus dem Lesetest von KIPM-61: Ein Chat, der nur ``kipm_auftraege`` las und keinen Auftrag
anlegte, bekam keinen Hinweis zur Testliste. Mit Projekt trägt die Antwort deshalb das Feld
``tests`` (fehlende Testliste oder anstehende Tests mit Ausführung); über alle Projekte bleibt es
weg. Die Regel steht in ``steuerung/tests_liste.py`` (``fuer_auftragsliste``); ``api.py`` reicht nur
durch, und die Sicht schreibt weiter nichts.
"""

from datetime import timedelta

import pytest
from django.core import serializers
from django.utils import timezone

from steuerung import dienst, tests_liste
from steuerung.models import Auftrag, Ereignis, Revision, Test, Testlauf
from tests.conftest import am_pc, arbeitspaket
from tests.test_mcp import _werkzeug

pytestmark = pytest.mark.django_db

FELDER = {"vorhanden", "hinweis", "liste", "weitere"}
OHNE_LISTE = "Dieses Projekt hat noch keine Testliste"
LAUF = {"befehl": "uv run pytest tests/durchgang", "stand": "abc1234"}


@pytest.fixture
def pc_zugang(akteur):
    b, schluessel = dienst.bindung_anlegen(akteur, None, name="Claude Code auf Freds PC")
    b.klartext = schluessel
    return b


def _auftraege(client, schluessel, **argumente) -> dict:
    fehler, daten = _werkzeug(client, schluessel, "kipm_auftraege", fred_sagte=None, **argumente)
    assert not fehler, daten
    return daten


def _test(akteur, projekt, name, zustand=Test.FAELLIG, **mehr) -> Test:
    mehr.setdefault("ausfuehrung", "uv run pytest tests/durchgang")
    t = tests_liste.anlegen(akteur, projekt, name=name, **am_pc(mehr))
    if zustand != Test.FAELLIG:
        Test.objects.filter(pk=t.pk).update(zustand=zustand, faellig_seit=None, faellig_grund="")
        t.refresh_from_db()
    return t


def _fehlgeschlagen(akteur, test: Test) -> Testlauf:
    lauf = tests_liste.lauf_beginnen(akteur, test)
    return tests_liste.lauf_ergebnis(akteur, test, lauf=lauf, ausgang="fehlgeschlagen", **LAUF)


def test_auftragsliste_ohne_testliste_nennt_die_fehlende_liste(client, akteur, projekt, bindung):
    arbeitspaket(akteur, projekt)

    daten = _auftraege(client, bindung.klartext)

    assert daten["projekt"] == projekt.kennung and len(daten["auftraege"]) == 1
    assert set(daten["tests"]) == FELDER
    assert daten["tests"]["vorhanden"] == 0 and daten["tests"]["liste"] == []
    assert OHNE_LISTE in daten["tests"]["hinweis"]
    assert "kipm_test_anlegen" in daten["tests"]["hinweis"]


def test_auftragsliste_nennt_anstehende_tests_mit_ausfuehrung(
    client, akteur, projekt, bindung, pc_zugang
):
    faellig = _test(akteur, projekt, "Durchgang Rechnung", module=["kern"])
    _test(akteur, projekt, "Bestanden", Test.BESTANDEN)
    rot = _test(akteur, projekt, "Verbindung Bank", ausfuehrung="uv run pytest tests/bank")
    lauf = _fehlgeschlagen(akteur, rot)
    weg = _test(akteur, projekt, "Alt")
    tests_liste.nicht_mehr_gebraucht(akteur, weg, erwartete_revision=1, grund="Entfällt.")

    daten = _auftraege(client, bindung.klartext)["tests"]

    assert set(daten) == FELDER and daten["vorhanden"] == 3 and daten["weitere"] == 0
    # Was ansteht: der fehlgeschlagene zuerst, dann der fällige; bestanden und außer Betrieb nicht.
    assert [e["kennung"] for e in daten["liste"]] == [rot.kennung, faellig.kennung]
    rot_json, faellig_json = daten["liste"]
    assert rot_json["zustand"] == "fehlgeschlagen" and rot_json["letzter_lauf"]["lauf"] == lauf.pk
    assert rot_json["ausfuehrung"] == "uv run pytest tests/bank"
    assert faellig_json["zustand"] == "faellig" and faellig_json["module"] == ["kern"]
    assert faellig_json["ausfuehrung"] == "uv run pytest tests/durchgang"
    # Die Aufforderung, sie auszuführen (am PC auch zu melden) und zum Fehlschlag ein Issue.
    for wort in ("Fällige ausführen", "kipm_test_beginnen", "kipm_test_ergebnis", "Issue"):
        assert wort in daten["hinweis"], wort
    assert OHNE_LISTE not in daten["hinweis"]
    # Die Regel steht im Dienst der Testliste; die Schnittstelle reicht sie nur durch.
    assert daten == tests_liste.fuer_auftragsliste(projekt)
    # Der PC-Zugang mit genanntem Projekt bekommt dasselbe.
    assert _auftraege(client, pc_zugang.klartext, projekt=projekt.kennung)["tests"] == daten


def test_auftragsliste_ohne_anstehendes_hat_keinen_hinweis(client, akteur, projekt, bindung):
    _test(akteur, projekt, "Bestanden", Test.BESTANDEN)

    daten = _auftraege(client, bindung.klartext)["tests"]

    assert daten == {"vorhanden": 1, "hinweis": "", "liste": [], "weitere": 0}


def test_auftragsliste_ueber_alle_projekte_ohne_feld_tests(client, akteur, projekt, pc_zugang):
    arbeitspaket(akteur, projekt)
    _test(akteur, projekt, "Durchgang")

    daten = _auftraege(client, pc_zugang.klartext)

    assert daten["projekt"] == "alle" and len(daten["auftraege"]) == 1
    assert "tests" not in daten


def test_auftragsliste_schreibt_nichts(client, akteur, projekt, bindung, pc_zugang):
    """Kein Ereignis, keine geänderte Revision, kein gespeicherter Zustand: mit und ohne Projekt."""
    auftrag = arbeitspaket(akteur, projekt)
    _fehlgeschlagen(akteur, _test(akteur, projekt, "Verbindung Bank"))
    still = _test(akteur, projekt, "Ohne Ergebnis")
    alt = tests_liste.lauf_beginnen(akteur, still)
    Testlauf.objects.filter(pk=alt.pk).update(
        begonnen_am=timezone.now() - timedelta(hours=dienst.STILL_STUNDEN + 1)
    )

    def abbild():
        return {
            m._meta.label: serializers.serialize("json", m.objects.order_by("pk"))
            for m in (Auftrag, Revision, Test, Testlauf, Ereignis)
        }

    vorher, ereignisse, revision = abbild(), Ereignis.objects.count(), auftrag.revision_nr

    mit = _auftraege(client, bindung.klartext)
    ohne = _auftraege(client, pc_zugang.klartext)

    # „Läuft“ ohne Ergebnis nach vier Stunden steht als fällig in der Antwort, nicht in der Datenbank.
    assert [e["zustand"] for e in mit["tests"]["liste"]] == ["fehlgeschlagen", "faellig"]
    assert "tests" not in ohne
    assert abbild() == vorher and Ereignis.objects.count() == ereignisse
    still.refresh_from_db()
    auftrag.refresh_from_db()
    assert still.zustand == Test.LAEUFT and still.revision == 1 and auftrag.revision_nr == revision
