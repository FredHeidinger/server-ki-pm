"""KIPM-39 (Vereinfachung V6, Freds Entscheidung F3 vom 30.11.2026): Die Freigabe eines
Werkbank-Auftrags erlischt nicht mehr, wenn sich Projektwissen (Profil, Entscheidung, Unterlage)
vor der Abholung ändert. Den Kontext bindet der Snapshot bei der Abholung; während eines Laufs
fordert eine Änderung weiterhin einen Halt an. Verbund- und W1-Rechteänderungen entwerten weiter.
Bericht: C:\\AIProgramming\\konzepte\\VEREINFACHUNG-GESAMTSYSTEM.md."""

import pytest

from steuerung import akte, dienst, werkbank, werkbank_verbund
from steuerung.models import Auftrag, WerkbankAusfuehrung, WerkbankZuweisung
from tests import werkbank_hilfen as h
from tests.conftest import arbeitspaket
from tests.test_werkbank_delegation import erteilen, umfeld, w1_anlegen  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def bereit(akteur, projekt, w_pbindung):
    a = arbeitspaket(akteur, projekt)
    werkbank.zuweisen(akteur, a, w_pbindung, freigeben=True)
    a.refresh_from_db()
    return a


def _abholen(w_instanz, pb, a):
    a.refresh_from_db()
    n = h.uebernahme_nachricht(h.vor_quelle(w_instanz, pb, a))
    return werkbank.operation_ausfuehren(w_instanz, "uebernehmen", n)


def test_geaendertes_wissen_nach_freigabe_laesst_abholen(
    akteur, projekt, w_instanz, w_pbindung, bereit
):
    akte.entscheidung_eintragen(akteur, projekt, entscheidung="Spät geändert", warum="x")
    bereit.refresh_from_db()
    assert bereit.zustand == Auftrag.FREIGEGEBEN
    ausgang = _abholen(w_instanz, w_pbindung, bereit)
    assert ausgang.status == 200, ausgang
    snapshot = WerkbankAusfuehrung.objects.get(auftrag=bereit).snapshot
    assert "Spät geändert" in str(snapshot)


def test_geaendertes_profil_nach_freigabe_laesst_abholen(
    akteur, projekt, w_instanz, w_pbindung, bereit
):
    akte.profil_bearbeiten(
        akteur, projekt, erwartete_revision=projekt.profil_revision, zielgruppe="Neu"
    )
    assert _abholen(w_instanz, w_pbindung, bereit).status == 200


def test_geaenderter_zielordner_nach_freigabe_sperrt_die_abholung(
    akteur, projekt, w_instanz, w_pbindung, bereit
):
    """Der Arbeitsort ist das Ziel, kein Projektwissen: Ändert Fred Ordner oder Repository nach
    der Freigabe, muss er neu freigeben (Befund der Gegenprüfung zu KIPM-39)."""
    ort = projekt.arbeitsorte.first()
    dienst.arbeitsort_aendern(akteur, ort, erwartete_revision=ort.revision, pfad="D:/Anderswo")
    with pytest.raises(werkbank.WerkbankFehler) as fehler:
        _abholen(w_instanz, w_pbindung, bereit)
    assert fehler.value.code == "KONTEXT_VERALTET"


def test_neuer_anzeigename_des_arbeitsorts_laesst_abholen(
    akteur, projekt, w_instanz, w_pbindung, bereit
):
    ort = projekt.arbeitsorte.first()
    dienst.arbeitsort_aendern(akteur, ort, erwartete_revision=ort.revision, name="Neuer Name")
    assert _abholen(w_instanz, w_pbindung, bereit).status == 200


def test_waehrend_des_laufs_haelt_eine_aenderung_weiter_an(akteur, projekt, w_ausfuehrung):
    akte.entscheidung_eintragen(akteur, projekt, entscheidung="Mitten im Lauf", warum="x")
    w_ausfuehrung.refresh_from_db()
    assert w_ausfuehrung.halt_zweck == "kontext_veraltet"


def test_freigabe_vor_kipm39_gilt_weiter_wenn_nichts_geaendert(
    akteur, w_instanz, w_pbindung, bereit
):
    alt = werkbank_verbund.fruehere_freigabebasis(bereit)
    WerkbankZuweisung.objects.filter(auftrag=bereit).update(kontext_sha256=alt)
    assert _abholen(w_instanz, w_pbindung, bereit).status == 200


def test_freigabe_vor_kipm39_mit_geaendertem_wissen_bleibt_veraltet(
    akteur, projekt, w_instanz, w_pbindung, bereit
):
    alt = werkbank_verbund.fruehere_freigabebasis(bereit)
    WerkbankZuweisung.objects.filter(auftrag=bereit).update(kontext_sha256=alt)
    akte.entscheidung_eintragen(akteur, projekt, entscheidung="Danach", warum="x")
    with pytest.raises(werkbank.WerkbankFehler) as fehler:
        _abholen(w_instanz, w_pbindung, bereit)
    assert fehler.value.code == "KONTEXT_VERALTET"


def test_w1_freigabe_bleibt_bei_neuer_unterlage(umfeld):  # noqa: F811
    owner, projekt, _, _ = umfeld
    a = w1_anlegen(umfeld, erteilen(umfeld), freigeben=True)
    vorher = a.zuweisung.kontext_sha256
    akte.text_anlegen(owner, projekt, titel="Neue Anforderung", text="Mehr Text")
    a.refresh_from_db()
    assert a.zustand == Auftrag.FREIGEGEBEN
    assert a.zuweisung.kontext_sha256 == vorher
