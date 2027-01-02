"""KIPM-52 (Testliste 3/9): Testlauf beginnen und Ergebnis melden.

Wer einen Test ausführt, meldet den Beginn („läuft“) und danach das Ergebnis. KI-PM startet selbst
nichts und prüft nicht, ob die Angaben stimmen; es nimmt ein Ergebnis aber nur an, wenn Befehl,
Stand (Commit) und Ausgang genannt sind. Je Lauf ein Eintrag ``Testlauf``.
"""

from datetime import timedelta

import pytest
from django.utils import timezone

from steuerung import dienst, tests_liste
from steuerung.models import Auftrag, Ereignis, Objektversion, Test, Testlauf
from tests.conftest import am_pc, arbeitspaket

pytestmark = pytest.mark.django_db

ERGEBNIS = {"befehl": "uv run pytest tests/durchgang", "stand": "abc1234"}


def _test(akteur, projekt, zustand=Test.FAELLIG, **mehr) -> Test:
    t = tests_liste.anlegen(
        akteur, projekt, name="Durchgang Rechnung", ausfuehrung="uv run pytest", **am_pc(mehr)
    )
    if zustand != Test.FAELLIG:
        Test.objects.filter(pk=t.pk).update(zustand=zustand, faellig_seit=None, faellig_grund="")
        t.refresh_from_db()
    return t


def _ereignisse(test: Test) -> list[str]:
    return list(
        Ereignis.objects.filter(
            projekt=test.projekt, objekt_typ="Test", objekt_kennung=test.kennung
        )
        .order_by("id")
        .values_list("ereignis", flat=True)
    )


def _versionen(test: Test) -> int:
    return Objektversion.objects.filter(objekt_typ="Test", objekt_id=test.pk).count()


def _aelter(lauf: Testlauf, stunden: float) -> None:
    Testlauf.objects.filter(pk=lauf.pk).update(
        begonnen_am=timezone.now() - timedelta(hours=stunden)
    )


# --- Beginnen ---------------------------------------------------------------------------------


@pytest.mark.parametrize("zustand", [Test.FAELLIG, Test.BESTANDEN, Test.FEHLGESCHLAGEN, Test.NEU])
def test_beginnen_setzt_laeuft_und_legt_einen_lauf_an(akteur, projekt, bindung, zustand):
    t = _test(akteur, projekt, zustand=zustand)
    chat = dienst.Akteur.aus_bindung(bindung, projekt=projekt)
    versionen = _versionen(t)

    lauf = tests_liste.lauf_beginnen(chat, t)

    t.refresh_from_db()
    assert t.zustand == Test.LAEUFT and t.revision == 1  # kein Planwechsel
    assert t.faellig_seit is None and t.faellig_grund == ""  # der Lauf nimmt die Fälligkeit auf
    assert lauf.test == t and lauf.ausgang == Testlauf.LAEUFT and lauf.beendet_am is None
    assert lauf.gemeldet_von == "Chat A" and lauf.bindung == bindung and lauf.benutzer is None
    assert list(t.laeufe.all()) == [lauf]
    assert _ereignisse(t)[-1] == "Testlauf begonnen" and _versionen(t) == versionen + 1
    version = Objektversion.objects.filter(objekt_typ="Test", objekt_id=t.pk).latest("nummer")
    assert version.daten["zustand"] == "laeuft"


def test_beginnen_abgelehnt_wenn_schon_ein_lauf_laeuft_oder_ausser_betrieb(akteur, projekt):
    t = _test(akteur, projekt)
    tests_liste.lauf_beginnen(akteur, t)
    with pytest.raises(dienst.Konflikt, match="T-1 läuft schon"):
        tests_liste.lauf_beginnen(akteur, t)
    assert Testlauf.objects.count() == 1

    weg = _test(akteur, projekt)
    tests_liste.nicht_mehr_gebraucht(akteur, weg, erwartete_revision=1, grund="entfällt")
    with pytest.raises(dienst.Konflikt, match="T-2 wird nicht mehr gebraucht"):
        tests_liste.lauf_beginnen(akteur, weg)
    assert Testlauf.objects.count() == 1


def test_melden_darf_der_chat_des_projekts_und_der_owner(
    akteur, projekt, bindung_b, projekt_b, zweiter_mensch
):
    t = _test(akteur, projekt)
    fremder_chat = dienst.Akteur.aus_bindung(bindung_b, projekt=projekt_b)
    mensch = dienst.Akteur.aus_benutzer(zweiter_mensch)

    with pytest.raises(dienst.KeinZugriff) as fehler:
        tests_liste.lauf_beginnen(fremder_chat, t)
    assert str(fehler.value) == "Nicht gefunden."
    with pytest.raises(dienst.KeinZugriff, match="darf nur der Owner"):
        tests_liste.lauf_beginnen(mensch, t)

    lauf = tests_liste.lauf_beginnen(akteur, t)
    with pytest.raises(dienst.KeinZugriff) as fehler:
        tests_liste.lauf_ergebnis(fremder_chat, t, lauf=lauf, ausgang="bestanden", **ERGEBNIS)
    assert str(fehler.value) == "Nicht gefunden."
    with pytest.raises(dienst.KeinZugriff, match="darf nur der Owner"):
        tests_liste.lauf_ergebnis(mensch, t, lauf=lauf, ausgang="bestanden", **ERGEBNIS)
    t.refresh_from_db()
    assert t.zustand == Test.LAEUFT and Testlauf.objects.get().ausgang == Testlauf.LAEUFT


# --- Ergebnis ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ausgang, zustand, ereignis",
    [
        ("bestanden", Test.BESTANDEN, "Test bestanden"),
        ("fehlgeschlagen", Test.FEHLGESCHLAGEN, "Test fehlgeschlagen"),
    ],
)
def test_ergebnis_schliesst_den_lauf_ab(akteur, projekt, bindung, ausgang, zustand, ereignis):
    t = _test(akteur, projekt)
    chat = dienst.Akteur.aus_bindung(bindung, projekt=projekt)
    begonnen = tests_liste.lauf_beginnen(chat, t)
    versionen = _versionen(t)

    lauf = tests_liste.lauf_ergebnis(
        akteur,  # ein anderer darf abschließen, etwa wenn der Chat beendet ist
        t,
        lauf=begonnen,
        ausgang=ausgang,
        befehl=" uv run pytest tests/durchgang ",
        stand=" abc1234 ",
        ausgabe="12 passed in 3.2s",
    )

    t.refresh_from_db()
    assert t.zustand == zustand and t.revision == 1
    assert lauf.pk == begonnen.pk and lauf.ausgang == ausgang and lauf.beendet_am is not None
    assert lauf.befehl == "uv run pytest tests/durchgang" and lauf.stand == "abc1234"
    assert lauf.ausgabe == "12 passed in 3.2s"
    assert lauf.gemeldet_von == akteur.name and lauf.benutzer == akteur.benutzer
    assert lauf.bindung is None  # gemeldet hat, wer das Ergebnis brachte
    assert Testlauf.objects.count() == 1
    assert _ereignisse(t)[-2:] == ["Testlauf begonnen", ereignis]
    assert _versionen(t) == versionen + 1
    letztes = Ereignis.objects.filter(objekt_typ="Test", objekt_kennung=t.kennung).latest("id")
    assert "abc1234" in letztes.anlass and letztes.version.daten["zustand"] == zustand


@pytest.mark.parametrize(
    "angaben, meldung",
    [
        ({"ausgang": "bestanden", "befehl": " ", "stand": "abc1234"}, "Befehl"),
        ({"ausgang": "bestanden", "befehl": "uv run pytest", "stand": ""}, "Stand"),
        ({"ausgang": "", "befehl": "uv run pytest", "stand": "abc1234"}, "Ausgang"),
        ({"ausgang": "laeuft", "befehl": "uv run pytest", "stand": "abc1234"}, "Ausgang"),
        ({"ausgang": "grün", "befehl": "uv run pytest", "stand": "abc1234"}, "Ausgang"),
        ({"ausgang": "bestanden", "befehl": "uv run pytest", "stand": "x" * 81}, "Stand"),
    ],
)
def test_ergebnis_ohne_befehl_stand_oder_ausgang_abgelehnt(akteur, projekt, angaben, meldung):
    t = _test(akteur, projekt)
    begonnen = tests_liste.lauf_beginnen(akteur, t)
    versionen = _versionen(t)

    with pytest.raises(dienst.DienstFehler, match=meldung):
        tests_liste.lauf_ergebnis(akteur, t, lauf=begonnen, **angaben)

    t.refresh_from_db()
    lauf = Testlauf.objects.get()
    assert t.zustand == Test.LAEUFT and lauf.ausgang == Testlauf.LAEUFT and lauf.beendet_am is None
    assert _versionen(t) == versionen


def test_test_von_hand_durch_einen_menschen_braucht_weder_befehl_noch_stand(
    akteur, projekt, bindung
):
    t = _test(akteur, projekt, art=Test.VON_HAND)
    chat = dienst.Akteur.aus_bindung(bindung, projekt=projekt)
    begonnen = tests_liste.lauf_beginnen(akteur, t)

    # Eine KI nennt auch bei einem Test von Hand, was sie getan hat und auf welchem Stand.
    with pytest.raises(dienst.DienstFehler, match="Befehl"):
        tests_liste.lauf_ergebnis(chat, t, lauf=begonnen, ausgang="bestanden", befehl="", stand="")

    # Fred klickt einen Knopf; die Seite kennt den Lauf.
    lauf = tests_liste.lauf_ergebnis(akteur, t, lauf=begonnen, ausgang="fehlgeschlagen")
    t.refresh_from_db()
    assert t.zustand == Test.FEHLGESCHLAGEN
    assert lauf.befehl == "von Hand" and lauf.stand == "" and lauf.benutzer == akteur.benutzer


def test_ergebnis_nur_fuer_den_laufenden_lauf(akteur, projekt):
    t = _test(akteur, projekt)
    with pytest.raises(dienst.Konflikt, match="T-1 läuft nicht"):
        tests_liste.lauf_ergebnis(akteur, t, ausgang="bestanden", **ERGEBNIS)

    lauf = tests_liste.lauf_beginnen(akteur, t)
    tests_liste.lauf_ergebnis(akteur, t, lauf=lauf, ausgang="bestanden", **ERGEBNIS)
    with pytest.raises(dienst.Konflikt, match="T-1 läuft nicht"):  # kein zweites Ergebnis
        tests_liste.lauf_ergebnis(akteur, t, lauf=lauf, ausgang="fehlgeschlagen", **ERGEBNIS)
    lauf.refresh_from_db()
    t.refresh_from_db()
    assert lauf.ausgang == Testlauf.BESTANDEN and t.zustand == Test.BESTANDEN


def test_ausgabe_wird_gekuerzt_und_geheimnisse_entfernt(akteur, projekt):
    t = _test(akteur, projekt)
    begonnen = tests_liste.lauf_beginnen(akteur, t)
    token = "ghp_" + "a1B2" * 6  # zusammengesetzt: kein Schlüssel als Literal im Repository
    lauf = tests_liste.lauf_ergebnis(
        akteur,
        t,
        lauf=begonnen,
        ausgang="fehlgeschlagen",
        befehl=f"GH_TOKEN={token} uv run pytest",
        stand="abc1234",
        ausgabe="x" * 9000 + f"\nTOKEN {token}\n3 failed, 9 passed",
    )
    assert token not in lauf.befehl and token not in lauf.ausgabe
    assert "[Token entfernt]" in lauf.befehl
    assert len(lauf.ausgabe) <= tests_liste.AUSGABE_LAENGE
    assert lauf.ausgabe.endswith("3 failed, 9 passed")  # das Ende zählt: dort steht das Ergebnis


# --- Änderung während des Laufs, Lauf ohne Ergebnis ---------------------------------------------


@pytest.mark.parametrize("ausgang", ["bestanden", "fehlgeschlagen"])
def test_aenderung_waehrend_des_laufs_macht_den_test_danach_wieder_faellig(
    akteur, projekt, bindung, ausgang
):
    t = _test(akteur, projekt, module=["kern"])
    begonnen = tests_liste.lauf_beginnen(akteur, t)
    auftrag = _erledigen(akteur, projekt, bindung)  # der Lauf prüft diesen Stand nicht mehr
    t.refresh_from_db()
    assert t.zustand == Test.LAEUFT and t.faellig_seit is not None

    lauf = tests_liste.lauf_ergebnis(akteur, t, lauf=begonnen, ausgang=ausgang, **ERGEBNIS)

    t.refresh_from_db()
    assert lauf.ausgang == ausgang  # der Lauf selbst ist festgehalten
    assert t.zustand == Test.FAELLIG and t.faellig_grund == f"{auftrag.nummer} erledigt"
    assert _ereignisse(t)[-1] == f"Test {ausgang}, wieder fällig"


def test_laeuft_ohne_ergebnis_nach_vier_stunden_wird_als_faellig_ausgewiesen(akteur, projekt):
    t = _test(akteur, projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t)
    t.refresh_from_db()  # der Dienst arbeitet am Stand der Datenbank, nicht an diesem Objekt
    assert tests_liste.zustand_jetzt(t) == Test.LAEUFT

    _aelter(lauf, dienst.STILL_STUNDEN - 0.1)
    assert tests_liste.zustand_jetzt(t) == Test.LAEUFT
    _aelter(lauf, dienst.STILL_STUNDEN + 0.1)
    ereignisse, versionen = Ereignis.objects.count(), _versionen(t)

    assert tests_liste.zustand_jetzt(t) == Test.FAELLIG

    t.refresh_from_db()
    lauf.refresh_from_db()
    assert t.zustand == Test.LAEUFT and lauf.ausgang == Testlauf.LAEUFT  # nichts gespeichert
    assert Ereignis.objects.count() == ereignisse and _versionen(t) == versionen
    # Andere Zustände weist die Anzeige unverändert aus.
    andere = _test(akteur, projekt, zustand=Test.BESTANDEN)
    assert tests_liste.zustand_jetzt(andere) == Test.BESTANDEN


def test_nach_vier_stunden_ohne_ergebnis_darf_ein_neuer_lauf_beginnen(akteur, projekt):
    t = _test(akteur, projekt)
    alt = tests_liste.lauf_beginnen(akteur, t)
    _aelter(alt, dienst.STILL_STUNDEN + 1)

    neu = tests_liste.lauf_beginnen(akteur, t)

    alt.refresh_from_db()
    t.refresh_from_db()
    assert neu.pk != alt.pk and alt.ausgang == Testlauf.LAEUFT and alt.beendet_am is None
    assert tests_liste.zustand_jetzt(t) == Test.LAEUFT
    # Ein spätes Ergebnis für den abgelösten Lauf wird nicht dem neuen zugeschrieben.
    with pytest.raises(dienst.Konflikt, match="abgelöst"):
        tests_liste.lauf_ergebnis(akteur, t, lauf=alt, ausgang="bestanden", **ERGEBNIS)
    fertig = tests_liste.lauf_ergebnis(akteur, t, lauf=neu.pk, ausgang="bestanden", **ERGEBNIS)
    assert fertig.pk == neu.pk and fertig.ausgang == Testlauf.BESTANDEN


def test_spaetes_ergebnis_ohne_neuen_lauf_wird_angenommen(akteur, projekt):
    t = _test(akteur, projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t)
    _aelter(lauf, dienst.STILL_STUNDEN + 3)
    tests_liste.lauf_ergebnis(akteur, t, lauf=lauf.pk, ausgang="bestanden", **ERGEBNIS)
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN and tests_liste.zustand_jetzt(t) == Test.BESTANDEN


def test_ausser_betrieb_waehrend_des_laufs_bleibt_ausser_betrieb(akteur, projekt):
    t = _test(akteur, projekt)
    begonnen = tests_liste.lauf_beginnen(akteur, t)
    tests_liste.nicht_mehr_gebraucht(akteur, t, erwartete_revision=1, grund="entfällt")

    lauf = tests_liste.lauf_ergebnis(akteur, t, lauf=begonnen, ausgang="bestanden", **ERGEBNIS)

    t.refresh_from_db()
    assert lauf.ausgang == Testlauf.BESTANDEN and t.zustand == Test.NICHT_MEHR_GEBRAUCHT


# --- Jedes Ergebnis nennt seinen Lauf -------------------------------------------------------------


def test_ergebnis_ohne_laufnummer_abgelehnt(akteur, projekt):
    t = _test(akteur, projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t)
    anderer = _test(akteur, projekt)
    fremd = tests_liste.lauf_beginnen(akteur, anderer)

    with pytest.raises(dienst.DienstFehler, match="Der Lauf fehlt"):
        tests_liste.lauf_ergebnis(akteur, t, ausgang="bestanden", **ERGEBNIS)
    with pytest.raises(dienst.DienstFehler, match="Der Lauf fehlt"):
        tests_liste.lauf_ergebnis(akteur, t, lauf=None, ausgang="bestanden", **ERGEBNIS)
    for unbekannt in (fremd, fremd.pk, "abc", 999999):  # Lauf eines anderen Tests, Unsinn
        with pytest.raises(dienst.KeinZugriff) as fehler:
            tests_liste.lauf_ergebnis(akteur, t, lauf=unbekannt, ausgang="bestanden", **ERGEBNIS)
        assert str(fehler.value) == "Nicht gefunden."

    lauf.refresh_from_db()
    fremd.refresh_from_db()
    t.refresh_from_db()
    assert lauf.ausgang == Testlauf.LAEUFT and fremd.ausgang == Testlauf.LAEUFT
    assert t.zustand == Test.LAEUFT


def test_spaetes_ergebnis_trifft_nie_den_lauf_eines_anderen(akteur, projekt, bindung):
    """Chat A beginnt, eine Änderung kommt, A meldet vier Stunden nichts. B beginnt neu und prüft
    die Änderung mit. Meldet A jetzt sein altes „bestanden“, darf es nicht B's Lauf abschließen:
    der Test stünde sonst auf bestanden, obwohl niemand die Änderung geprüft hat."""
    t = _test(akteur, projekt, module=["kern"])
    chat = dienst.Akteur.aus_bindung(bindung, projekt=projekt)
    alt = tests_liste.lauf_beginnen(chat, t)
    _erledigen(akteur, projekt, bindung)
    _aelter(alt, dienst.STILL_STUNDEN + 1)
    neu = tests_liste.lauf_beginnen(akteur, t)

    with pytest.raises(dienst.DienstFehler, match="Der Lauf fehlt"):
        tests_liste.lauf_ergebnis(chat, t, ausgang="bestanden", **ERGEBNIS)
    with pytest.raises(dienst.Konflikt, match="abgelöst"):
        tests_liste.lauf_ergebnis(chat, t, lauf=alt, ausgang="bestanden", **ERGEBNIS)

    t.refresh_from_db()
    neu.refresh_from_db()
    assert t.zustand == Test.LAEUFT and neu.ausgang == Testlauf.LAEUFT
    assert neu.gemeldet_von == akteur.name and neu.beendet_am is None
    fertig = tests_liste.lauf_ergebnis(akteur, t, lauf=neu, ausgang="bestanden", **ERGEBNIS)
    t.refresh_from_db()
    assert fertig.pk == neu.pk and t.zustand == Test.BESTANDEN


def test_stand_wird_von_geheimnissen_befreit(akteur, projekt):
    t = _test(akteur, projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t)
    token = "ghp_" + "a1B2" * 6  # zusammengesetzt: kein Schlüssel als Literal im Repository

    fertig = tests_liste.lauf_ergebnis(
        akteur, t, lauf=lauf, ausgang="bestanden", befehl="uv run pytest", stand=token
    )

    letztes = Ereignis.objects.filter(objekt_typ="Test", objekt_kennung=t.kennung).latest("id")
    assert token not in fertig.stand and token not in letztes.anlass
    # Ein voller Commit bleibt, wie er ist.
    commit = "0123456789abcdef" * 2 + "01234567"
    t2 = _test(akteur, projekt)
    lauf2 = tests_liste.lauf_beginnen(akteur, t2)
    fertig2 = tests_liste.lauf_ergebnis(
        akteur, t2, lauf=lauf2, ausgang="bestanden", befehl="uv run pytest", stand=commit
    )
    assert fertig2.stand == commit


# --- Der auslösende Auftrag bleibt unverändert ---------------------------------------------------


def _erledigen(akteur, projekt, bindung) -> Auftrag:
    auftrag = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, auftrag)
    auftrag.refresh_from_db()
    chat = dienst.Akteur.aus_bindung(bindung)
    dienst.auftrag_uebernehmen(chat, auftrag, auftrag.revision_nr)
    dienst.ergebnis_einreichen(
        chat,
        auftrag,
        auftrag.revision_nr,
        zusammenfassung="Umgesetzt.",
        dateien="src/auth/login.py@abc1234",
        pruefungen="pytest: grün",
    )
    auftrag.refresh_from_db()
    return auftrag


def test_fehlgeschlagener_lauf_laesst_den_ausloesenden_auftrag_unveraendert(
    akteur, projekt, bindung
):
    t = _test(akteur, projekt, zustand=Test.BESTANDEN, module=["kern"])
    auftrag = _erledigen(akteur, projekt, bindung)
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG
    vorher = (auftrag.zustand, auftrag.revision_nr, auftrag.abgenommene_revision)
    meldungen, auftragsereignisse = (
        auftrag.meldungen.count(),
        Ereignis.objects.filter(objekt_typ="Auftrag").count(),
    )

    lauf = tests_liste.lauf_beginnen(akteur, t)
    tests_liste.lauf_ergebnis(akteur, t, lauf=lauf, ausgang="fehlgeschlagen", **ERGEBNIS)

    t.refresh_from_db()
    auftrag.refresh_from_db()
    assert t.zustand == Test.FEHLGESCHLAGEN
    assert (auftrag.zustand, auftrag.revision_nr, auftrag.abgenommene_revision) == vorher
    assert auftrag.zustand == Auftrag.ERLEDIGT
    assert auftrag.meldungen.count() == meldungen
    assert Ereignis.objects.filter(objekt_typ="Auftrag").count() == auftragsereignisse
    assert not Auftrag.objects.filter(typ=Auftrag.TYP_ISSUE).exists()  # kein automatisches Issue
