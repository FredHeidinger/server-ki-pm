"""KIPM-48 (E-421): Die Werkbank meldet ihre Schreibregeln, KI-PM prüft den Schreibumfang beim
Freigeben.

Erwartungen aus dem Auftrag, vor dem Code geschrieben:

1. ``POST /api/werkbank/v1/schreibregeln/`` unter ``kipm-werkbank/2`` speichert den vollständigen
   Regelstand an der Projektbindung; eine gleiche Meldung ändert nichts und schreibt kein Ereignis,
   eine geänderte schreibt genau eines. Fremde Bindung: 404, falsche Nachricht: 400, Fassung 1: 426.
2. Ein Auftrag, der an diese Werkbank geht (Zuweisung oder Automatik), lässt sich mit Datei im
   Repo-Stamm, Glob, gesperrtem Teil oder gesperrtem Bereich nicht freigeben; die Meldung nennt
   Pfad und Regel (Prüfpunkt ``WERKBANK_SCHREIBREGEL``).
3. Chat-Aufträge ohne Werkbank und Bindungen ohne gemeldete Regeln bleiben wie bisher freigebbar.
"""

import json

import pytest

from steuerung import akte, dienst, wissensgraph
from steuerung import werkbank_schreibregeln as schreibregeln
from steuerung.models import Ereignis, WerkbankProjektbindung
from tests import werkbank_hilfen as h
from tests.conftest import arbeitspaket

pytestmark = pytest.mark.django_db

V2 = "kipm-werkbank/2"
PFAD = h.BASIS + "schreibregeln/"

REGELN = {
    "werkbank_version": "2026.12.1",
    "max_bereiche": 6,
    "stammdateien": False,
    "globs": False,
    "nur_einfache_zeichen": True,
    "verbotene_teile": [".git", ".claude", ".codex", ".ssh", ".mcp.json", ".credentials.json"],
    "verbotene_praefixe": [".env"],
    "gesperrt": [{"pfad": "ki-werkbank/", "grund": "Arbeitsdaten der Werkbank"}],
}


def _melden(client, instanz, pb_id, regeln=None, vertrag=V2, **extra):
    koerper = {
        "art": "schreibregeln",
        "schema_version": 1,
        "projektbindung_id": pb_id,
        "regeln": REGELN if regeln is None else regeln,
        **extra,
    }
    return client.post(
        PFAD,
        data=json.dumps(koerper),
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {instanz.klartext}",
        HTTP_X_KIPM_VERTRAG=vertrag,
    )


def _ereignisse(projekt):
    return Ereignis.objects.filter(projekt=projekt, ereignis="Werkbank-Schreibregeln gemeldet")


def _automatisch(pb):
    pb.automatisch_zuweisen = True
    pb.bereit = True
    pb.save()
    return pb


# --- Meldung ------------------------------------------------------------------------------


def test_meldung_speichert_und_gleiche_meldung_aendert_nichts(
    client, projekt, w_instanz, w_pbindung
):
    r = _melden(client, w_instanz, w_pbindung.pk)
    assert r.status_code == 200, r.content
    assert r.json()["geaendert"] is True
    w_pbindung.refresh_from_db()
    assert w_pbindung.schreibregeln == REGELN and w_pbindung.schreibregeln_am is not None
    assert _ereignisse(projekt).count() == 1
    revision = type(projekt).objects.get(pk=projekt.pk).inhalt_revision

    r = _melden(client, w_instanz, w_pbindung.pk)
    assert r.status_code == 200 and r.json()["geaendert"] is False
    assert _ereignisse(projekt).count() == 1
    assert type(projekt).objects.get(pk=projekt.pk).inhalt_revision == revision

    r = _melden(client, w_instanz, w_pbindung.pk, regeln={**REGELN, "max_bereiche": 4})
    assert r.json()["geaendert"] is True and _ereignisse(projekt).count() == 2


def test_fremde_bindung_nicht_gefunden(client, akteur, projekt, projekt_b, w_instanz, w_pbindung):
    from steuerung import werkbank

    fremd, schluessel = werkbank.instanz_anlegen(akteur, name="Andere", projekte=[projekt_b])
    fremd.klartext = schluessel
    r = _melden(client, fremd, w_pbindung.pk)
    assert r.status_code == 404 and r.json()["fehler"]["code"] == "NICHT_GEFUNDEN"
    w_pbindung.refresh_from_db()
    assert not w_pbindung.schreibregeln


@pytest.mark.parametrize(
    "regeln",
    [
        {**REGELN, "unbekannt": 1},
        {k: v for k, v in REGELN.items() if k != "globs"},
        {**REGELN, "max_bereiche": 0},
        {**REGELN, "max_bereiche": "6"},
        {**REGELN, "stammdateien": "nein"},
        {**REGELN, "verbotene_teile": "x"},
        {**REGELN, "gesperrt": [{"pfad": "/abs/", "grund": "x"}]},
        {**REGELN, "gesperrt": [{"pfad": "a/"}]},
        {**REGELN, "verbotene_teile": ["x" * 201]},
    ],
)
def test_falsche_nachricht_abgewiesen(client, w_instanz, w_pbindung, regeln):
    r = _melden(client, w_instanz, w_pbindung.pk, regeln=regeln)
    assert r.status_code == 400 and r.json()["fehler"]["code"] == "UNGUELTIGE_NACHRICHT"
    w_pbindung.refresh_from_db()
    assert not w_pbindung.schreibregeln


def test_falsche_huelle_und_fassung(client, w_instanz, w_pbindung):
    assert _melden(client, w_instanz, w_pbindung.pk, extra=1).status_code == 400
    assert _melden(client, w_instanz, "1").status_code == 400
    assert _melden(client, w_instanz, w_pbindung.pk, vertrag="kipm-werkbank/1").status_code == 426
    r = client.get(PFAD, HTTP_AUTHORIZATION=f"Bearer {w_instanz.klartext}", HTTP_X_KIPM_VERTRAG=V2)
    assert r.status_code == 405


# --- Regeln anwenden ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pfad", "teil"),
    [
        ("PLAYBOOK.md", "Repo-Stamm"),
        ("src/**", "Platzhalter"),
        ("src/*.py", "Platzhalter"),
        (".claude/settings.json", ".claude"),
        ("config/.env.local", ".env"),
        ("a b/datei.py", "Zeichen"),
        ("ki-werkbank/kipm/x.json", "Arbeitsdaten der Werkbank"),
        ("../raus/", "Zeichen"),
    ],
)
def test_verstoesse_nennen_pfad_und_regel(pfad, teil):
    verstoesse = schreibregeln.verstoesse([pfad], REGELN)
    assert len(verstoesse) == 1
    assert verstoesse[0][0] == pfad and teil in verstoesse[0][1]


def test_erlaubte_pfade_und_hoechstzahl():
    assert schreibregeln.verstoesse(["src/", "docs/anleitung.md", "tests/"], REGELN) == []
    zu_viele = [f"ordner{i}/" for i in range(7)]
    (verstoss,) = schreibregeln.verstoesse(zu_viele, REGELN)
    assert "höchstens 6" in verstoss[1]
    assert schreibregeln.verstoesse(["PLAYBOOK.md"], {**REGELN, "stammdateien": True}) == []


def test_werkbank_auftrag_mit_stammdatei_nicht_freigebbar(akteur, projekt, w_pbindung):
    _automatisch(w_pbindung)
    WerkbankProjektbindung.objects.filter(pk=w_pbindung.pk).update(schreibregeln=REGELN)
    auftrag = arbeitspaket(akteur, projekt, umfang="PLAYBOOK.md\nsrc/")
    punkte = [p for p in dienst.freigabepruefung(auftrag) if p.code == "WERKBANK_SCHREIBREGEL"]
    assert len(punkte) == 1 and not punkte[0].erfuellt
    assert "PLAYBOOK.md" in punkte[0].text and "Repo-Stamm" in punkte[0].text
    with pytest.raises(dienst.DienstFehler, match="PLAYBOOK.md"):
        dienst.auftrag_freigeben(akteur, auftrag)


def test_hinweis_nennt_eingeordnete_entscheidung(akteur, projekt, w_pbindung):
    _automatisch(w_pbindung)
    WerkbankProjektbindung.objects.filter(pk=w_pbindung.pk).update(schreibregeln=REGELN)
    regel = akte.entscheidung_eintragen(
        akteur, projekt, entscheidung="Keine Stammdateien für die Werkbank."
    )
    wissensgraph.kante_setzen(
        akteur,
        projekt,
        quelle=regel.nummer,
        art="gilt_fuer",
        arbeitsort=projekt.arbeitsorte.first(),
        pfad="/",
        anlass="zuschnitt",
    )
    auftrag = arbeitspaket(akteur, projekt, umfang="PLAYBOOK.md")
    (punkt,) = [p for p in dienst.freigabepruefung(auftrag) if p.code == "WERKBANK_SCHREIBREGEL"]
    assert regel.nummer in punkt.hinweis and "kipm_was_gilt" in punkt.hinweis


def test_passender_werkbank_auftrag_freigebbar(akteur, projekt, w_pbindung):
    _automatisch(w_pbindung)
    WerkbankProjektbindung.objects.filter(pk=w_pbindung.pk).update(schreibregeln=REGELN)
    auftrag = arbeitspaket(akteur, projekt, umfang="src/auth/\ntests/")
    (punkt,) = [p for p in dienst.freigabepruefung(auftrag) if p.code == "WERKBANK_SCHREIBREGEL"]
    assert punkt.erfuellt
    dienst.auftrag_freigeben(akteur, auftrag)


def test_ohne_werkbank_oder_ohne_regeln_wie_bisher(akteur, projekt, w_pbindung):
    # Bindung mit Regeln, aber ohne Automatik und ohne Zuweisung: ein Chat-Auftrag.
    WerkbankProjektbindung.objects.filter(pk=w_pbindung.pk).update(schreibregeln=REGELN)
    chat = arbeitspaket(akteur, projekt, titel="Chat", umfang="PLAYBOOK.md")
    assert not [p for p in dienst.freigabepruefung(chat) if p.code == "WERKBANK_SCHREIBREGEL"]
    dienst.auftrag_freigeben(akteur, chat)
    # Automatik an, aber keine Regeln gemeldet: keine Prüfung.
    WerkbankProjektbindung.objects.filter(pk=w_pbindung.pk).update(schreibregeln={})
    _automatisch(WerkbankProjektbindung.objects.get(pk=w_pbindung.pk))
    ohne = arbeitspaket(akteur, projekt, titel="Ohne Regeln", umfang="README.md")
    assert not [p for p in dienst.freigabepruefung(ohne) if p.code == "WERKBANK_SCHREIBREGEL"]


def test_was_gilt_zeigt_gemeldete_regeln(client, akteur, projekt, w_instanz, w_pbindung):
    _melden(client, w_instanz, w_pbindung.pk)
    stand = wissensgraph.was_gilt(akteur, projekt, arbeitsort=projekt.arbeitsorte.first())
    assert stand["werkbank"]["schreibregeln"] == REGELN
    assert stand["werkbank"]["schreibregeln_gemeldet"]
