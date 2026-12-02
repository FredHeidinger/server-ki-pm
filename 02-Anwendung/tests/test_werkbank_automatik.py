"""KIPM-38 (Vereinfachung V1, Freds Entscheidung F1 vom 30.11.2026): freigegebene Aufträge gehen
automatisch an die Werkbank, wenn an der Werkbank-Projektbindung ihres Arbeitsorts die Automatik
eingeschaltet ist, egal wer freigibt (Fred, Chat auf Freds Wort, Stufenregel). Ohne Automatik,
bei mehrdeutigem Ziel, bei W1-, schon zugewiesenen und Menschenschritt-Aufträgen bleibt alles wie
bisher. Bericht: C:\\AIProgramming\\konzepte\\VEREINFACHUNG-GESAMTSYSTEM.md."""

import dataclasses
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from steuerung import dienst, stufenregeln, werkbank
from steuerung.models import (
    Auftrag,
    Ereignis,
    WerkbankAusfuehrung,
    WerkbankProjektbindung,
    WerkbankZuweisung,
)
from tests import werkbank_hilfen as h
from tests.conftest import arbeitspaket

pytestmark = pytest.mark.django_db

ZUGEWIESEN = "Werkbank automatisch zugewiesen"


@pytest.fixture
def automatik(akteur, w_pbindung):
    werkbank.automatik_setzen(akteur, w_pbindung, an=True)
    w_pbindung.refresh_from_db()
    return w_pbindung


@pytest.fixture
def pc(akteur):
    b, schluessel = dienst.bindung_anlegen(akteur, None, name="ChatGPT Desktop (Codex)")
    b.klartext = schluessel
    return b


def _pc_akteur(pc, projekt, **mehr):
    return dataclasses.replace(dienst.Akteur.aus_bindung(pc, projekt), **mehr)


def _zugewiesen_an(a, pb):
    a.refresh_from_db()
    z = WerkbankZuweisung.objects.filter(auftrag=a).first()
    return (
        a.zustand == Auftrag.FREIGEGEBEN
        and a.ausfuehrungsweg == Auftrag.WEG_WERKBANK
        and z is not None
        and z.projektbindung_id == pb.pk
        and bool(z.kontext_sha256)
    )


def _bleibt_chat(a):
    a.refresh_from_db()
    return (
        a.ausfuehrungsweg == Auftrag.WEG_CHAT
        and not WerkbankZuweisung.objects.filter(auftrag=a).exists()
    )


# --- Kriterium 3: Schalter nur für den Owner, mit Verlauf ------------------------------------


def test_automatik_ist_anfangs_aus(w_pbindung):
    assert w_pbindung.automatisch_zuweisen is False


def test_owner_schaltet_automatik_mit_verlauf(akteur, w_pbindung):
    werkbank.automatik_setzen(akteur, w_pbindung, an=True)
    w_pbindung.refresh_from_db()
    assert w_pbindung.automatisch_zuweisen is True
    assert Ereignis.objects.filter(ereignis="Werkbank: automatische Zuweisung an").exists()
    werkbank.automatik_setzen(akteur, w_pbindung, an=False)
    w_pbindung.refresh_from_db()
    assert w_pbindung.automatisch_zuweisen is False
    assert Ereignis.objects.filter(ereignis="Werkbank: automatische Zuweisung aus").exists()


def test_chat_darf_automatik_nicht_schalten(projekt, pc, w_pbindung):
    with pytest.raises(dienst.KeinZugriff):
        werkbank.automatik_setzen(_pc_akteur(pc, projekt), w_pbindung, an=True)
    w_pbindung.refresh_from_db()
    assert w_pbindung.automatisch_zuweisen is False


def test_oberflaeche_schaltet_mit_einem_klick(owner_client, w_instanz, w_pbindung):
    url = reverse("werkbank_pflegen", kwargs={"instanz_id": w_instanz.pk, "wahl": "automatik"})
    antwort = owner_client.post(url, {"bindung": w_pbindung.pk, "an": "1"}, follow=True)
    assert antwort.status_code == 200
    w_pbindung.refresh_from_db()
    assert w_pbindung.automatisch_zuweisen is True
    html = owner_client.get(reverse("verbindungen")).content.decode()
    assert "Automatisch zuweisen:" in html
    assert "Ausschalten" in html


# --- Kriterium 1: jede Freigabe weist automatisch zu -----------------------------------------


def test_owner_freigabe_weist_automatisch_zu(akteur, projekt, automatik):
    a = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, a)
    assert _zugewiesen_an(a, automatik)
    assert Ereignis.objects.filter(ereignis=ZUGEWIESEN, objekt_kennung=a.nummer).exists()


def test_oberflaechen_freigabe_weist_automatisch_zu(owner_client, akteur, projekt, automatik):
    a = arbeitspaket(akteur, projekt)
    url = reverse("auftrag_aktion", kwargs={"auftrag_id": a.pk, "aktion": "freigeben"})
    owner_client.post(url, follow=True)
    assert _zugewiesen_an(a, automatik)


def test_chat_freigabe_auf_freds_wort_weist_zu(akteur, projekt, pc, automatik):
    a = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(_pc_akteur(pc, projekt, fred_sagte="ja, freigeben"), a)
    assert _zugewiesen_an(a, automatik)


def test_stufenregel_freigabe_weist_zu(akteur, projekt, pc, automatik):
    stufenregeln.erteilen(
        akteur,
        projekt,
        zugang=pc,
        stufe_a=True,
        stufe_b=False,
        gueltig_bis=timezone.now() + timedelta(days=7),
    )
    a = arbeitspaket(akteur, projekt)
    stufenregeln.freigeben(
        _pc_akteur(pc, projekt), projekt, auftrag=a.nummer, revision=a.revision_nr
    )
    assert _zugewiesen_an(a, automatik)


def test_automatisch_zugewiesener_auftrag_ist_fuer_die_werkbank_abholbar(
    akteur, projekt, w_instanz, automatik
):
    a = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, a)
    a.refresh_from_db()
    n = h.uebernahme_nachricht(h.vor_quelle(w_instanz, automatik, a))
    ausgang = werkbank.operation_ausfuehren(w_instanz, "uebernehmen", n)
    assert ausgang.status == 200, ausgang
    assert WerkbankAusfuehrung.objects.filter(auftrag=a).count() == 1


def test_chat_kann_automatisch_zugewiesenen_auftrag_nicht_uebernehmen(
    akteur, projekt, pc, automatik
):
    a = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, a)
    a.refresh_from_db()
    with pytest.raises(dienst.Konflikt, match="Werkbank"):
        dienst.auftrag_uebernehmen(_pc_akteur(pc, projekt), a, a.revision_nr)


# --- Kriterium 2: sonst bleibt alles wie bisher ----------------------------------------------


def test_ohne_automatik_bleibt_es_ein_chat_auftrag(akteur, projekt, w_pbindung):
    """Altverträglich, darum von Anfang an grün: ohne Schalter ändert sich nichts."""
    a = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, a)
    assert _bleibt_chat(a)


def test_anderer_arbeitsort_bleibt_chat(akteur, projekt, automatik):
    ort2 = dienst.arbeitsort_anlegen(akteur, projekt, kennung="zweiter", name="Zweiter Ort")
    a = arbeitspaket(akteur, projekt)
    dienst.arbeitsort_setzen(akteur, a, ort2)
    a.refresh_from_db()
    dienst.auftrag_freigeben(akteur, a)
    assert _bleibt_chat(a)


def test_mehrere_passende_werkbaenke_bleibt_chat(akteur, projekt, automatik):
    zweite, _ = werkbank.instanz_anlegen(akteur, name="Zweite Werkbank", projekte=[projekt])
    pb2 = WerkbankProjektbindung.objects.get(instanz=zweite, projekt=projekt)
    werkbank.automatik_setzen(akteur, pb2, an=True)
    a = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, a)
    assert _bleibt_chat(a)


def test_pausiertes_oder_abgeschaltetes_ziel_bleibt_chat(akteur, projekt, w_instanz, automatik):
    werkbank.instanz_aktiv_setzen(akteur, w_instanz, False)
    a = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, a)
    assert _bleibt_chat(a)


def test_menschenschritt_bleibt_chat(akteur, projekt, automatik):
    a = arbeitspaket(akteur, projekt)
    Auftrag.objects.filter(pk=a.pk).update(nur_mensch=True)
    a.refresh_from_db()
    dienst.auftrag_freigeben(akteur, a)
    assert _bleibt_chat(a)


def test_schon_zugewiesener_auftrag_behaelt_sein_ziel(akteur, projekt, w_pbindung, automatik):
    a = arbeitspaket(akteur, projekt)
    werkbank.zuweisen(akteur, a, w_pbindung)
    dienst.auftrag_freigeben(akteur, a)
    z = WerkbankZuweisung.objects.get(auftrag=a)
    assert z.version == 1
    assert not Ereignis.objects.filter(ereignis=ZUGEWIESEN, objekt_kennung=a.nummer).exists()


def test_gescheiterte_freigabe_weist_nicht_zu(akteur, projekt, automatik):
    wunsch = dienst.wunsch_erfassen(akteur, projekt, titel="Ungeplant", beschreibung="offen")
    with pytest.raises(dienst.Konflikt):
        dienst.auftrag_freigeben(akteur, wunsch)
    assert _bleibt_chat(wunsch)


def test_w1_auftrag_wird_nicht_automatisch_zugewiesen(akteur, projekt, automatik):
    a = arbeitspaket(akteur, projekt)
    a.chat_delegation_id = 4711  # nur gelesen, nicht gespeichert
    assert werkbank.automatik_ziel(a) is None


# --- Nachholen (02.12.2026, Freds Frage „warum holt sich die Werkbank keine Nexus-Aufträge?“) -------
# NEX-712/714/724 waren freigegeben, bevor die Automatik an war; die Zuweisung geschah nur im Moment
# der Freigabe, danach nie mehr. Erwartung: der Abgleich der Werkbank holt die Zuweisung für
# freigegebene, nie übernommene Chat-Aufträge ihres Ziels nach -- genau einmal, mit Kontextbindung
# und Verlauf; übernommene, W1-, Menschenschritt- und fremd zielende Aufträge bleiben unberührt.

NACHGEHOLT = "Werkbank automatisch zugewiesen (nachgeholt)"


def test_abgleich_holt_die_zuweisung_frueher_freigegebener_auftraege_nach(
    akteur, projekt, w_instanz, w_pbindung
):
    a = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, a)
    assert _bleibt_chat(a)  # Automatik war bei der Freigabe noch aus
    werkbank.automatik_setzen(akteur, w_pbindung, an=True)
    werkbank.abgleich_seite(w_instanz)
    assert _zugewiesen_an(a, w_pbindung)
    assert Ereignis.objects.filter(ereignis=NACHGEHOLT, objekt_kennung=a.nummer).count() == 1
    werkbank.abgleich_seite(w_instanz)
    assert WerkbankZuweisung.objects.filter(auftrag=a).count() == 1
    assert Ereignis.objects.filter(ereignis=NACHGEHOLT, objekt_kennung=a.nummer).count() == 1


def test_nachholen_laesst_uebernommene_und_menschenschritt_auftraege_in_ruhe(
    akteur, projekt, pc, w_instanz, w_pbindung
):
    uebernommen = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, uebernommen)
    Auftrag.objects.filter(pk=uebernommen.pk).update(
        zustand=Auftrag.IN_ARBEIT, bearbeiter_bindung=pc
    )
    mensch = arbeitspaket(akteur, projekt, titel="Zweiter Auftrag", umfang="docs/**")
    dienst.auftrag_freigeben(akteur, mensch)
    Auftrag.objects.filter(pk=mensch.pk).update(nur_mensch=True)
    werkbank.automatik_setzen(akteur, w_pbindung, an=True)
    werkbank.abgleich_seite(w_instanz)
    assert _bleibt_chat(uebernommen)
    assert _bleibt_chat(mensch)


def test_ohne_automatik_holt_der_abgleich_nichts_nach(akteur, projekt, w_instanz, w_pbindung):
    a = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, a)
    werkbank.abgleich_seite(w_instanz)
    assert _bleibt_chat(a)
