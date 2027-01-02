"""KIPM-70: Ort je Test (Testserver, PC oder beides) und Läufe auf dem Testserver.

Je Test steht in KI-PM, wo er läuft; ohne Angabe auf dem Testserver, „PC“ nur mit Grund. Einen
Server-Test meldet ein Chat, wenn überhaupt, nur mit der Laufkennung des Testdienstes; das Ergebnis
holt KI-PM selbst ab (``serverlauf_melden``, aufgerufen von ``steuerung/testdienst.py``). Die Regeln stehen in ``steuerung/tests_liste.py``.
"""

import base64
import time
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from steuerung import dienst, tests_liste
from steuerung.models import Ereignis, Objektversion, Test, Testlauf
from tests.conftest import am_pc
from tests.test_mcp import _werkzeug

pytestmark = pytest.mark.django_db

STAND = "abc1234" + "0" * 33
PC_ERGEBNIS = {"befehl": "uv run pytest", "stand": STAND}


def _test(akteur, projekt, **mehr) -> Test:
    mehr.setdefault("name", "Durchgang Rechnung")
    mehr.setdefault("ausfuehrung", "uv run pytest tests/durchgang")
    return tests_liste.anlegen(akteur, projekt, **mehr)


def _kennung(projekt, minuten=0) -> str:
    return f"{projekt.kennung}-{timezone.now() + timedelta(minutes=minuten):%Y%m%d-%H%M%S}"


def _meldung(projekt, test, kennung, **mehr) -> dict:
    """Ein Lauf, wie ihn ``testdienst.py`` nach dem Abholen übergibt."""
    jetzt = timezone.now()
    return {
        "kennung": kennung,
        "test": test.kennung,
        "arbeitsort": "",
        "ausgang": "bestanden",
        "rueckgabe": 0,
        "stand": STAND,
        "ungesichert": False,
        "hinweise": [],
        "befehl": "python tests/alles.py",
        "beginn": jetzt,
        "ende": jetzt + timedelta(minutes=5),
        "grund": "",
        "ausgabe": "ERGEBNIS: GRÜN",
        "uebersprungen": [],
        "uebersprungen_zahl": len(mehr.get("uebersprungen", [])),
    } | mehr


def _laeuft(projekt, test, kennung, **mehr) -> dict:
    offen = {"ausgang": "laeuft", "rueckgabe": None, "ende": None, "ausgabe": ""}
    return _meldung(projekt, test, kennung, **(offen | mehr))


def _ok(client, schluessel, werkzeug, **argumente) -> dict:
    fehler, daten = _werkzeug(client, schluessel, werkzeug, **argumente)
    assert not fehler, (werkzeug, daten)
    return daten


def _nein(client, schluessel, werkzeug, **argumente) -> str:
    fehler, daten = _werkzeug(client, schluessel, werkzeug, **argumente)
    assert fehler, (werkzeug, daten)
    return daten["fehler"]


# --- Kriterium 1: Ort festlegen -----------------------------------------------------------------


@pytest.mark.parametrize("ort", ["server", "beides"])
def test_ort_laesst_sich_festlegen(akteur, projekt, ort):
    t = _test(akteur, projekt, ort=ort)
    assert t.ort == ort and t.ort_grund == ""
    assert tests_liste.ort_jetzt(t) == ort


@pytest.mark.parametrize("grund", ["", "   ", None])
def test_pc_ohne_grund_wird_abgelehnt(akteur, projekt, grund):
    with pytest.raises(dienst.DienstFehler, match="Grund"):
        _test(akteur, projekt, ort="pc", ort_grund=grund)
    assert not Test.objects.exists()

    t = _test(akteur, projekt)
    with pytest.raises(dienst.DienstFehler, match="Grund"):
        tests_liste.aendern(akteur, t, erwartete_revision=1, ort="pc", ort_grund=grund)
    t.refresh_from_db()
    assert t.ort == "" and t.revision == 1


def test_pc_mit_grund_geht_und_der_grund_bleibt_pflicht(akteur, projekt):
    t = _test(akteur, projekt, ort="pc", ort_grund="  braucht das angeschlossene Board ")
    assert t.ort == "pc" and t.ort_grund == "braucht das angeschlossene Board"
    with pytest.raises(dienst.DienstFehler, match="Grund"):
        tests_liste.aendern(akteur, t, erwartete_revision=1, ort_grund="")
    # Von PC auf Server: der alte Grund gilt nicht mehr und verschwindet.
    t = tests_liste.aendern(akteur, t, erwartete_revision=1, ort="server")
    assert t.ort == "server" and t.ort_grund == ""


def test_unbekannter_ort_wird_abgelehnt(akteur, projekt):
    for wert in ("cloud", "Server ", 1, ["server"]):
        with pytest.raises(dienst.DienstFehler, match="Ort"):
            _test(akteur, projekt, ort=wert)


def test_test_von_hand_laeuft_nie_auf_dem_server(akteur, projekt):
    for ort in ("server", "beides"):
        with pytest.raises(dienst.DienstFehler, match="von Hand"):
            _test(akteur, projekt, art=Test.VON_HAND, ort=ort)
    t = _test(akteur, projekt, ort="server")
    with pytest.raises(dienst.DienstFehler, match="von Hand"):
        tests_liste.aendern(akteur, t, erwartete_revision=1, art=Test.VON_HAND)
    # Einem Test von Hand fehlt kein Ort: Fred führt ihn aus.
    assert tests_liste.ort_jetzt(_test(akteur, projekt, art=Test.VON_HAND)) == ""


def test_ohne_ort_laeuft_er_auf_dem_testserver_und_nie_still_am_pc(akteur, projekt, bindung):
    t = _test(akteur, projekt)
    assert t.ort == "" and tests_liste.ort_jetzt(t) == "server"
    chat = dienst.Akteur.aus_bindung(bindung, projekt=projekt)
    with pytest.raises(dienst.DienstFehler, match="Testserver.*ort=pc"):
        tests_liste.lauf_beginnen(chat, t)
    assert not Testlauf.objects.exists()
    # Mit Grund am PC geht er wie bisher.
    t = tests_liste.aendern(akteur, t, erwartete_revision=1, ort="pc", ort_grund="Board")
    lauf = tests_liste.lauf_beginnen(chat, t)
    tests_liste.lauf_ergebnis(chat, t, lauf=lauf, ausgang="bestanden", **PC_ERGEBNIS)
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN
    lauf.refresh_from_db()
    assert lauf.ort == "pc" and lauf.laufkennung == ""


def test_ort_steht_in_version_und_verlauf(akteur, projekt):
    t = _test(akteur, projekt, ort="pc", ort_grund="Windows")
    version = Objektversion.objects.filter(objekt_typ="Test", objekt_id=t.pk).latest("nummer")
    assert version.daten["ort"] == "pc" and version.daten["ort_grund"] == "Windows"


def test_ort_wechsel_macht_nur_faellig_wenn_der_letzte_lauf_woanders_war(akteur, projekt):
    t = _test(akteur, projekt, ort="beides")
    lauf = tests_liste.lauf_beginnen(akteur, t)
    tests_liste.lauf_ergebnis(akteur, t, lauf=lauf, ausgang="bestanden", **PC_ERGEBNIS)

    # Bisher am PC bestanden: „PC“ festzulegen ändert daran nichts.
    t = tests_liste.aendern(akteur, t, erwartete_revision=1, ort="pc", ort_grund="Windows")
    assert t.zustand == Test.BESTANDEN and t.revision == 2
    t = tests_liste.aendern(akteur, t, erwartete_revision=2, ort="beides")
    assert t.zustand == Test.BESTANDEN
    # Auf dem Server lief er noch nie: dort muss er sich erst beweisen.
    t = tests_liste.aendern(akteur, t, erwartete_revision=3, ort="server")
    assert t.zustand == Test.FAELLIG and "Ort" in t.faellig_grund


# --- Kriterium 2: der Ort steht dort, wo ein Chat und Fred ihn lesen ------------------------------


def test_testliste_fuer_chats_nennt_ort_und_serveraufruf(client, akteur, projekt, bindung):
    _test(akteur, projekt, ort="server")
    _test(akteur, projekt, ort="pc", ort_grund="Windows")
    _test(akteur, projekt)
    server, pc, ohne = _ok(client, bindung.klartext, "kipm_tests", fred_sagte=None)["tests"]

    assert server["ort"] == "server"
    assert server["ausfuehrung"].endswith("testen T-1")
    assert "testdienst.py" in server["ausfuehrung"]
    assert "uv run pytest" not in server["ausfuehrung"]
    assert server["befehl_im_test"] == "uv run pytest tests/durchgang"
    assert pc["ort"] == "pc" and pc["ort_grund"] == "Windows"
    assert pc["ausfuehrung"] == "uv run pytest tests/durchgang" and "befehl_im_test" not in pc
    assert ohne["ort"] == "server" and ohne["ausfuehrung"].endswith("testen T-3")
    assert ohne["befehl_im_test"] == "uv run pytest tests/durchgang"


def test_sitzungsstart_nennt_ort_und_serveraufruf(client, akteur, projekt, bindung):
    _test(akteur, projekt, ort="server")
    _test(akteur, projekt, ort="beides")
    _test(akteur, projekt)
    antwort = client.get(
        reverse("api_sitzungsstart"), headers={"Authorization": f"Bearer {bindung.klartext}"}
    ).json()["tests"]
    server, beides, ohne = antwort["liste"]
    assert (server["ort"], beides["ort"], ohne["ort"]) == ("server", "beides", "server")
    assert "testdienst.py" in server["ausfuehrung"] and "uv run" not in server["ausfuehrung"]
    assert "testdienst.py" in beides["ausfuehrung"] and "uv run pytest" in beides["ausfuehrung"]
    assert ohne["ausfuehrung"].endswith("testen T-3")
    hinweis = antwort["hinweis"]
    # Die KI startet und arbeitet weiter; zu melden ist nichts (KIPM-72).
    assert "im Hintergrund" in hinweis and "nicht auf den PC" in hinweis and "Ort" in hinweis
    assert "laufkennung" not in hinweis and "kipm_test_ergebnis" not in hinweis
    # Der Start-Hook schneidet den Hinweis nach 600 Zeichen und die Ausführung nach 200 ab.
    assert len(hinweis) <= 600, len(hinweis)
    assert len(server["ausfuehrung"]) <= 200


def test_hinweis_bleibt_kurz_wenn_nur_pc_tests_anstehen(akteur, projekt):
    _test(akteur, projekt, ort="pc", ort_grund="Windows")
    hinweis = tests_liste.fuer_sitzungsstart(projekt)["hinweis"]
    assert "Testserver" not in hinweis and "kipm_test_beginnen" in hinweis


def test_kasten_zeigt_ort_und_grund(owner_client, akteur, projekt):
    _test(akteur, projekt, name="Auf dem Server", ort="server")
    _test(akteur, projekt, name="Am PC", ort="pc", ort_grund="braucht Windows")
    _test(akteur, projekt, name="Ohne Angabe")
    seite = owner_client.get(
        reverse("projekt_detail", kwargs={"kennung": projekt.kennung})
    ).content.decode()
    assert seite.count("Läuft auf: Testserver") == 2
    assert "Läuft auf: PC (braucht Windows)" in seite
    assert "testdienst.py" in seite


# --- Kriterium 3: ein Server-Test lässt sich nur mit Laufkennung melden --------------------------


def test_server_test_ohne_laufkennung_wird_abgelehnt_und_nennt_den_aufruf(
    client, akteur, projekt, bindung
):
    t = _test(akteur, projekt, ort="server")
    text = _nein(client, bindung.klartext, "kipm_test_beginnen", test="T-1", fred_sagte=None)
    assert "testen T-1" in text and "nicht auf den PC" in text
    # Der Weg für einen Test, den es nur am PC gibt.
    assert "ort=pc" in text
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG and not Testlauf.objects.exists()


def test_server_test_mit_laufkennung_laeuft(client, akteur, projekt, bindung):
    _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    antwort = _ok(
        client,
        bindung.klartext,
        "kipm_test_beginnen",
        test="T-1",
        laufkennung=kennung,
        fred_sagte=None,
    )
    assert antwort["test"]["zustand"] == "laeuft"
    lauf = Testlauf.objects.get()
    assert lauf.laufkennung == kennung and lauf.ort == "server" and lauf.pk == antwort["lauf"]
    assert antwort["test"]["letzter_lauf"]["laufkennung"] == kennung
    assert "abgeholt" in antwort["hinweis"] or "holt" in antwort["hinweis"]


@pytest.mark.parametrize(
    "kennung",
    [
        "anderes-20261229-010203",
        "kaputt",
        "{p}-20261229",
        "{p}-20261229-010203; rm",
        "{p}-x-20261229-010203",
    ],
)
def test_falsche_laufkennung_wird_abgelehnt(akteur, projekt, kennung):
    t = _test(akteur, projekt, ort="server")
    with pytest.raises(dienst.DienstFehler, match="Laufkennung"):
        tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung.format(p=projekt.kennung))
    assert not Testlauf.objects.exists()


def test_dieselbe_laufkennung_legt_keinen_zweiten_lauf_an(akteur, projekt):
    t, anderer = _test(akteur, projekt, ort="server"), _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    erster = tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    assert tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung) == erster
    assert Ereignis.objects.filter(ereignis="Testlauf begonnen").count() == 1
    with pytest.raises(dienst.Konflikt, match="T-1"):
        tests_liste.lauf_beginnen(akteur, anderer, laufkennung=kennung)
    assert Testlauf.objects.count() == 1


def test_pc_test_nimmt_keine_laufkennung(akteur, projekt):
    t = _test(akteur, projekt, ort="pc", ort_grund="Windows")
    with pytest.raises(dienst.DienstFehler, match="PC"):
        tests_liste.lauf_beginnen(akteur, t, laufkennung=_kennung(projekt))


def test_beides_geht_mit_und_ohne_laufkennung(akteur, projekt):
    t = _test(akteur, projekt, ort="beides")
    assert tests_liste.lauf_beginnen(akteur, t).ort == "pc"
    t2 = _test(akteur, projekt, ort="beides")
    assert tests_liste.lauf_beginnen(akteur, t2, laufkennung=_kennung(projekt)).ort == "server"


def test_ergebnis_eines_serverlaufs_nimmt_ki_pm_von_niemandem_an(client, akteur, projekt, bindung):
    t = _test(akteur, projekt, ort="server")
    lauf = tests_liste.lauf_beginnen(akteur, t, laufkennung=_kennung(projekt))
    text = _nein(
        client,
        bindung.klartext,
        "kipm_test_ergebnis",
        test="T-1",
        lauf=lauf.pk,
        ausgang="bestanden",
        fred_sagte=None,
        **PC_ERGEBNIS,
    )
    assert "holt" in text
    lauf.refresh_from_db()
    assert lauf.ausgang == Testlauf.LAEUFT


# --- Kriterien 4 und 5: abgeholte Ergebnisse -----------------------------------------------------


def test_abgeholtes_ergebnis_steht_beim_test(owner_client, akteur, projekt):
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    uebersprungen = ["test_dpapi: Windows-DPAPI erforderlich"]
    meldung = _meldung(projekt, t, kennung, uebersprungen=uebersprungen)
    assert tests_liste.serverlauf_melden(projekt, meldung) == lauf

    lauf.refresh_from_db(), t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN and lauf.ausgang == Testlauf.BESTANDEN
    assert lauf.rueckgabe == 0 and lauf.stand == STAND and "GRÜN" in lauf.ausgabe
    assert lauf.uebersprungen == uebersprungen
    assert lauf.abgeholt_am is not None and lauf.beendet_am == meldung["ende"]
    assert lauf.gemeldet_von == tests_liste.TESTDIENST

    seite = owner_client.get(
        reverse("projekt_detail", kwargs={"kennung": projekt.kennung})
    ).content.decode()
    assert "vom Testdienst abgeholt" in seite and "Rückgabewert 0" in seite
    assert "1 übersprungen" in seite and "Windows-DPAPI erforderlich" in seite


def test_unveraendert_noch_einmal_abgeholt_aendert_nichts(akteur, projekt):
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    meldung = _meldung(projekt, t, kennung)
    tests_liste.serverlauf_melden(projekt, meldung)
    vorher = (Ereignis.objects.count(), Objektversion.objects.count(), Testlauf.objects.get())
    assert tests_liste.serverlauf_melden(projekt, meldung | {"ausgang": "fehlgeschlagen"}) is None
    assert vorher[:2] == (Ereignis.objects.count(), Objektversion.objects.count())
    assert Testlauf.objects.get().ausgang == Testlauf.BESTANDEN


@pytest.mark.parametrize(
    ("ausgang", "wort"),
    [
        ("fehlgeschlagen", "Rückgabewert 1"),
        ("abgebrochen", "abgebrochen"),
        ("zeitgrenze", "Zeitgrenze"),
        ("speichergrenze", "Speichergrenze"),
        ("platzgrenze", "Platzgrenze"),
        ("dienstfehler", "Testdienst"),
    ],
)
def test_alles_ausser_bestanden_ist_fehlgeschlagen_mit_grund(akteur, projekt, ausgang, wort):
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    rueckgabe = 1 if ausgang == "fehlgeschlagen" else None
    tests_liste.serverlauf_melden(
        projekt, _meldung(projekt, t, kennung, ausgang=ausgang, rueckgabe=rueckgabe)
    )
    lauf.refresh_from_db(), t.refresh_from_db()
    assert t.zustand == Test.FEHLGESCHLAGEN and lauf.ausgang == Testlauf.FEHLGESCHLAGEN
    assert wort in lauf.grund


def test_bestanden_mit_anderem_rueckgabewert_ist_nicht_bestanden(akteur, projekt):
    """Der Testdienst meldet beides; widerspricht es sich, zählt nie das bessere."""
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, kennung, rueckgabe=3))
    t.refresh_from_db()
    assert t.zustand == Test.FEHLGESCHLAGEN


def test_nicht_gemeldeter_serverlauf_geht_nicht_verloren(akteur, projekt):
    """Der PC ging aus, bevor der Chat den Beginn melden konnte: KI-PM findet den Lauf selbst."""
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    lauf = tests_liste.serverlauf_melden(projekt, _laeuft(projekt, t, kennung))
    t.refresh_from_db()
    assert t.zustand == Test.LAEUFT and lauf.laufkennung == kennung
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, kennung))
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN and Testlauf.objects.count() == 1


def test_angeschnittener_schluessel_am_anfang_des_auszugs_faellt_weg(akteur, projekt):
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    rest = "MIIEpAIBAAKCAQEA\n" * 3 + "-----END RSA PRIVATE" + " KEY-----"
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.serverlauf_melden(
        projekt, _meldung(projekt, t, kennung, ausgabe=f"{rest}\nSCHLUSS")
    )
    ausgabe = Testlauf.objects.get().ausgabe
    assert "MIIE" not in ausgabe and ausgabe.endswith("SCHLUSS")


def test_beim_falschen_test_gemeldete_laufkennung_haelt_nichts_auf(owner_client, akteur, projekt):
    """Der Chat startet T-2 und meldet den Beginn bei T-1. Der Testdienst weiß es besser: T-2 bekommt
    sein Ergebnis, T-1 lief nicht, sagt das und bleibt fällig."""
    falsch, richtig = _test(akteur, projekt, ort="server"), _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, falsch, laufkennung=kennung)
    meldung = _meldung(projekt, richtig, kennung)
    assert tests_liste.serverlauf_melden(projekt, meldung)
    falsch.refresh_from_db(), richtig.refresh_from_db()
    assert richtig.zustand == Test.BESTANDEN
    assert richtig.laeufe.get().laufkennung == kennung
    assert falsch.zustand == Test.FAELLIG
    assert "lief T-2, nicht T-1" in falsch.laeufe.get().grund
    seite = owner_client.get(reverse("projekt_detail", kwargs={"kennung": projekt.kennung}))
    assert "lief T-2, nicht T-1" in seite.content.decode()
    # Noch einmal abgeholt ändert nichts, und T-1 darf neu beginnen.
    assert tests_liste.serverlauf_melden(projekt, meldung) is None
    tests_liste.lauf_beginnen(akteur, falsch, laufkennung=_kennung(projekt, 5))


def test_noch_einmal_beim_falschen_test_gemeldet_blockiert_nichts(akteur, projekt):
    """Den richtigen Test gibt es (noch) nicht; der Chat meldet dieselbe Kennung wieder falsch."""
    t, dritter = _test(akteur, projekt, ort="server"), _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    meldung = _meldung(projekt, t, kennung) | {"test": "T-3"}
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    with pytest.raises(dienst.DienstFehler, match="T-3"):
        tests_liste.serverlauf_melden(projekt, meldung)
    with pytest.raises(dienst.Konflikt, match="lief T-3, nicht T-1"):
        tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.lauf_beginnen(akteur, dritter, laufkennung=kennung)
    with pytest.raises(dienst.DienstFehler, match="T-3"):
        tests_liste.serverlauf_melden(projekt, meldung)
    richtig = _test(akteur, projekt, ort="server")
    assert tests_liste.serverlauf_melden(projekt, meldung).test == richtig
    t.refresh_from_db(), dritter.refresh_from_db()
    assert (t.zustand, dritter.zustand) == (Test.FAELLIG, Test.FAELLIG)


def test_zwei_vertauschte_laufkennungen_verlieren_kein_ergebnis(akteur, projekt):
    eins, zwei = _test(akteur, projekt, ort="server"), _test(akteur, projekt, ort="server")
    a, x = _kennung(projekt), _kennung(projekt, 1)
    tests_liste.lauf_beginnen(akteur, zwei, laufkennung=a)
    tests_liste.lauf_beginnen(akteur, eins, laufkennung=x)
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, eins, a, beginn=_vor(2)))
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, zwei, x, beginn=_vor(1)))
    assert eins.laeufe.get(laufkennung=a).ausgang == Testlauf.BESTANDEN
    assert zwei.laeufe.get(laufkennung=x).ausgang == Testlauf.BESTANDEN
    # Als letzter Lauf gilt nie einer, unter dem der Test gar nicht lief.
    assert tests_liste.letzter_lauf(eins).laufkennung == a


@pytest.mark.parametrize("geaendert", [None, 9000])
def test_ort_nachtragen_ist_keine_aenderung_am_geprueften(akteur, projekt, geaendert):
    """Der Lauf startet, erst danach steht der Ort in KI-PM: Er zählt."""
    t = _test(akteur, projekt, ort="beides")
    pc = tests_liste.lauf_beginnen(akteur, t)
    tests_liste.lauf_ergebnis(akteur, t, lauf=pc, ausgang="bestanden", **PC_ERGEBNIS)
    Testlauf.objects.filter(pk=pc.pk).update(begonnen_am=_vor(8000))
    Test.objects.filter(pk=t.pk).update(
        angelegt_am=_vor(9000), geaendert_am=geaendert and _vor(geaendert)
    )
    t = tests_liste.aendern(akteur, t, erwartete_revision=1, ort="server")
    assert t.zustand == Test.FAELLIG, "am neuen Ort lief er noch nie"
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, kennung, beginn=_vor(3)))
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN


def test_neue_ausfuehrung_nach_dem_start_macht_wieder_faellig(akteur, projekt):
    t = _test(akteur, projekt, ort="server")
    Test.objects.filter(pk=t.pk).update(faellig_seit=_vor(90), geaendert_am=_vor(90))
    t = tests_liste.aendern(akteur, t, erwartete_revision=1, ausfuehrung="python anders.py")
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, kennung, beginn=_vor(3)))
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG


@pytest.mark.parametrize("zuerst", ["alter", "neuer"])
def test_den_zustand_bestimmt_der_zuletzt_begonnene_lauf(akteur, projekt, zuerst):
    """Der spätere Lauf wird zuerst gemeldet, der frühere danach."""
    t = _test(akteur, projekt, ort="server")
    Test.objects.filter(pk=t.pk).update(faellig_seit=_vor(90), geaendert_am=_vor(90))
    alt, neu = _kennung(projekt), _kennung(projekt, 1)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=neu)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=alt)
    meldungen = [
        _meldung(projekt, t, alt, beginn=_vor(20)),
        _meldung(projekt, t, neu, beginn=_vor(10), ausgang="fehlgeschlagen", rueckgabe=1),
    ]
    for meldung in meldungen if zuerst == "alter" else reversed(meldungen):
        tests_liste.serverlauf_melden(projekt, meldung)
    t.refresh_from_db()
    assert t.zustand == Test.FEHLGESCHLAGEN
    assert tests_liste.letzter_lauf(t).laufkennung == neu


def test_aenderung_nach_dem_pc_lauf_geht_durch_einen_aelteren_serverlauf_nicht_verloren(
    akteur, projekt
):
    """Gemeldet wird der Serverlauf erst nach der Änderung, begonnen hat er vor dem PC-Lauf."""
    t = _test(akteur, projekt, ort="beides")
    pc = tests_liste.lauf_beginnen(akteur, t)
    tests_liste.lauf_ergebnis(akteur, t, lauf=pc, ausgang="bestanden", **PC_ERGEBNIS)
    Testlauf.objects.filter(pk=pc.pk).update(begonnen_am=_vor(20))
    t.refresh_from_db()
    t = tests_liste.aendern(akteur, t, erwartete_revision=1, ausfuehrung="python anders.py")
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, kennung, beginn=_vor(30)))
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG


def test_nur_gemeldeter_aelterer_serverlauf_haelt_den_test_nicht_auf_laeuft(akteur, projekt):
    """Verschwindet er beim Testdienst, bliebe der Test sonst für immer auf „läuft“."""
    t = _test(akteur, projekt, ort="beides")
    pc = tests_liste.lauf_beginnen(akteur, t)
    tests_liste.lauf_ergebnis(akteur, t, lauf=pc, ausgang="bestanden", **PC_ERGEBNIS)
    Testlauf.objects.filter(pk=pc.pk).update(begonnen_am=_vor(20))
    Test.objects.filter(pk=t.pk).update(geaendert_am=_vor(90))
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    laeuft = {"ausgang": "laeuft", "rueckgabe": None, "ende": None, "beginn": _vor(30)}
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, kennung) | laeuft)
    t.refresh_from_db()
    assert tests_liste.zustand_jetzt(t) == Test.BESTANDEN


def test_aenderung_waehrend_eines_pc_laufs_ueberlebt_eine_falsche_meldung(akteur, projekt):
    """Der PC-Lauf gilt schon als ohne Ergebnis, ein Chat meldet beim falschen Test einen
    Serverlauf. Danach kommt das PC-Ergebnis doch noch: Die Änderung hat es nicht geprüft."""
    t, zwei = (_test(akteur, projekt, ort="beides") for _ in range(2))
    pc = tests_liste.lauf_beginnen(akteur, t)
    Testlauf.objects.filter(pk=pc.pk).update(begonnen_am=_vor(300))
    Test.objects.filter(pk=t.pk).update(
        angelegt_am=_vor(400), geaendert_am=_vor(240), faellig_seit=_vor(240)
    )
    t.refresh_from_db()
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, zwei, kennung))
    tests_liste.lauf_ergebnis(akteur, t, lauf=pc, ausgang="bestanden", **PC_ERGEBNIS)
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG


def test_aenderung_waehrend_eines_pc_laufs_ueberlebt_einen_aelteren_serverlauf(akteur, projekt):
    """Wie oben, nur gehört der Serverlauf hierher und begann vor dem PC-Lauf."""
    t = _test(akteur, projekt, ort="beides")
    pc = tests_liste.lauf_beginnen(akteur, t)
    Testlauf.objects.filter(pk=pc.pk).update(begonnen_am=_vor(300))
    Test.objects.filter(pk=t.pk).update(
        angelegt_am=_vor(400), geaendert_am=_vor(240), faellig_seit=_vor(240)
    )
    t.refresh_from_db()
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.serverlauf_melden(projekt, _laeuft(projekt, t, kennung, beginn=_vor(310)))
    tests_liste.lauf_ergebnis(akteur, t, lauf=pc, ausgang="bestanden", **PC_ERGEBNIS)
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG


def test_am_neuen_ort_nur_gescheitert_heisst_nicht_bestanden(akteur, projekt):
    """Der Serverlauf begann vor dem PC-Lauf, gemeldet wird er erst nach dem Wechsel des Orts."""
    t = _test(akteur, projekt, ort="beides")
    pc = tests_liste.lauf_beginnen(akteur, t)
    tests_liste.lauf_ergebnis(akteur, t, lauf=pc, ausgang="bestanden", **PC_ERGEBNIS)
    Testlauf.objects.filter(pk=pc.pk).update(begonnen_am=_vor(20))
    Test.objects.filter(pk=t.pk).update(angelegt_am=_vor(90), geaendert_am=_vor(90))
    t = tests_liste.aendern(akteur, t, erwartete_revision=1, ort="server")
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    rot = {"ausgang": "fehlgeschlagen", "rueckgabe": 1, "beginn": _vor(40)}
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, kennung) | rot)
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG and "Ort" in t.faellig_grund


def test_wechselnde_angaben_zu_einer_laufkennung_halten_nichts_auf(akteur, projekt):
    """Ein gestörter Testserver nennt denselben Lauf einmal bei T-2, dann bei T-1 und wieder bei
    T-2: T-1 darf nicht auf „läuft“ stehen bleiben."""
    t, zwei = (_test(akteur, projekt, ort="server") for _ in range(2))
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.serverlauf_melden(projekt, _laeuft(projekt, zwei, kennung))
    for genannt in (t, zwei):
        with pytest.raises(dienst.DienstFehler, match="wechselnd"):
            tests_liste.serverlauf_melden(projekt, _laeuft(projekt, genannt, kennung))
    t.refresh_from_db(), zwei.refresh_from_db()
    assert (t.zustand, zwei.zustand) == (Test.FAELLIG, Test.FAELLIG)


def test_nachgetragener_beginn_liegt_nie_in_der_zukunft(akteur, projekt):
    t = _test(akteur, projekt, ort="server")
    lauf = tests_liste.serverlauf_melden(
        projekt, _meldung(projekt, t, _kennung(projekt), beginn=_vor(-5))
    )
    assert lauf.begonnen_am <= timezone.now()


def test_falsch_gemeldeter_lauf_macht_den_richtigen_nicht_noch_einmal_faellig(akteur, projekt):
    """Der richtige Lauf desselben Tests ist schon unterwegs; er entscheidet."""
    t = _test(akteur, projekt, ort="server")
    _test(akteur, projekt, ort="server")
    falsch, richtig = _kennung(projekt), _kennung(projekt, 1)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=falsch)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=richtig)
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, falsch) | {"test": "T-2"})
    t.refresh_from_db()
    assert t.zustand == Test.LAEUFT
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, richtig, beginn=timezone.now()))
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN


@pytest.mark.parametrize("ausgang", ["bestanden", "fehlgeschlagen"])
def test_falsch_gemeldeter_beginn_laesst_das_vorige_ergebnis_gelten(akteur, projekt, ausgang):
    """Seit dem letzten Lauf hat sich nichts geändert; ein neuer kostet womöglich zwei Stunden."""
    t, zwei = (_test(akteur, projekt, ort="server") for _ in range(2))
    Test.objects.filter(pk=t.pk).update(angelegt_am=_vor(90), geaendert_am=_vor(90))
    vorher = _meldung(projekt, t, _kennung(projekt, -30), beginn=_vor(30), ausgang=ausgang)
    tests_liste.serverlauf_melden(projekt, vorher)
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, zwei, kennung))
    t.refresh_from_db()
    assert t.zustand == ausgang and t.faellig_seit is None


def test_beginn_liegt_nie_nach_der_meldung(akteur, projekt):
    """Geht die Uhr des Testservers vor, kennt KI-PM trotzdem die Zeit der Meldung."""
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, kennung, beginn=_vor(-5)))
    assert Testlauf.objects.get().begonnen_am == lauf.begonnen_am


def test_abgebrochene_ausgabe_eines_schluessels_bleibt_draussen(akteur, projekt):
    """Die Zeitgrenze beendet den Lauf mitten im Schlüssel, oder ein Werkzeug kürzt ihn."""
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    zeilen = "\n".join(["E   MIIEpAIBAAKCAQEAx1y2z3", "  AbCdEf+/12345=", "KURZ"])
    offen = "-----BEGIN RSA PRIVATE" + f" KEY-----\n{zeilen}\n"
    in_einer_zeile = "-----BEGIN PRIVATE" + " KEY-----\\nMIIEvQIBADANBgkq…"
    tests_liste.serverlauf_melden(
        projekt,
        _meldung(
            projekt,
            t,
            kennung,
            ausgang="zeitgrenze",
            rueckgabe=None,
            ausgabe=f"davor\n{offen}... (gekürzt)\nschluessel = '{in_einer_zeile}'\nEnde der Ausgabe",
            grund=offen,
            uebersprungen=[f"test_a: {offen}"],
        ),
    )
    lauf = Testlauf.objects.get()
    alles = lauf.ausgabe + lauf.grund + str(lauf.uebersprungen)
    assert "MIIE" not in alles and "AbCdEf" not in alles
    assert lauf.ausgabe.startswith("davor") and lauf.ausgabe.endswith("Ende der Ausgabe")


@pytest.mark.parametrize("vor", ["", "E   ", "E         - ", "E         + ", "    > ", "+ ", "- "])
def test_schluessel_im_vergleich_eines_testprogramms_bleibt_draussen(vor):
    """pytest und unittest setzen vor jede Zeile Zeichen, auch mehrere, und kürzen das Ende weg."""
    zeilen = [
        "-----BEGIN RSA PRIVATE" + " KEY-----",
        "Proc-Type: 4,ENCRYPTED",
        "DEK-Info: AES-128-CBC,0A1B2C",
        "",
        "MIIEpAIBAAKCAQEAx1y2z3",
        "AbCdEf+/12345=",
    ]
    text = "".join(f"{vor}{zeile}\n" for zeile in zeilen)
    text += "E         ...Full output truncated (20 lines hidden)\nEnde"
    sauber = tests_liste.ohne_schluessel(f"davor\n{text}")
    assert "MIIE" not in sauber and "AbCdEf" not in sauber and "0A1B2C" not in sauber
    assert sauber.startswith("davor") and sauber.endswith("(20 lines hidden)\nEnde")


def test_schluessel_im_vergleich_von_unittest_bleibt_draussen():
    kopf = "- -----BEGIN PRIVATE" + " KEY-----\n"
    text = f"{kopf}- MIIEvQIBADANBg\n?       ^^^ ++ -\n+ MIIEvQIBADANxx\nEnde der Ausgabe"
    sauber = tests_liste.ohne_schluessel(text)
    assert "MIIE" not in sauber and sauber.endswith("\nEnde der Ausgabe")


def test_schluessel_in_einem_angezeigten_woerterbuch_bleibt_draussen():
    """So zeigt pytest mehrzeilige Texte in Listen und Wörterbüchern."""
    kopf = "-----BEGIN PRIVATE" + " KEY-----"
    text = f"E   +     'k': '{kopf}\\n'\nE   +          'MIIEvQIBADANBg\\n'\n"
    text += "E   +          'AbCdEf+/12=\\n',\nE   ...gekürzt\nEnde der Ausgabe"
    sauber = tests_liste.ohne_schluessel(text)
    assert "MIIE" not in sauber and "AbCdEf" not in sauber
    assert sauber.endswith("...gekürzt\nEnde der Ausgabe")


@pytest.mark.parametrize(
    "zeilen",
    [
        ["E   + MIIEpAIBAAKCAQEAx1y2z3", "E   + AbCdEf0123456789AbCdEf..."],  # pytest kürzt so
        ["E   +          'MIIEpAIBAAKCAQEAx1y2z3\\r\\n'", "E   +          'AbCdEf+/12=\\r\\n'"],
        [
            "E   +   b'MIIEpAIBAAKCAQEAx1y2z3\\nAbCdEf+/12'",
            "E   +   b'AbCdEf0123456789AbCdEf\\nxy'",
        ],
        [
            "E   +          'Proc-Type: 4,ENCRYPTED\\n'",
            "E   +          'DEK-Info: AES-128-CBC,0A1B2C\\n'",
            "E   +          '\\n'",
            "E   +          'MIIEpAIBAAKCAQEAx1y2z3\\n'...",
        ],
    ],
    ids=["gekuerzt", "windows", "bytes", "verschluesselt"],
)
def test_schluesselzeilen_in_jeder_darstellung_bleiben_draussen(zeilen):
    kopf = "E   + -----BEGIN RSA PRIVATE" + " KEY-----"
    ende = "E   \nE   ...Full output truncated (20 lines hidden)\nEnde der Ausgabe"
    sauber = tests_liste.ohne_schluessel("\n".join(["davor", kopf, *zeilen, ende]))
    assert "MIIE" not in sauber and "AbCdEf" not in sauber
    assert sauber.startswith("davor") and sauber.endswith("(20 lines hidden)\nEnde der Ausgabe")


@pytest.mark.parametrize(
    "davor, zeilen",
    [
        (
            "web-1  | ",
            ["web-1  | Proc-Type: 4,ENCRYPTED", "web-1  |", "web-1  | {}", "web-1  | AAEC"],
        ),
        ("12:00:01 INFO ", ["12:00:01 INFO {}", "12:00:02 INFO {}"]),
        ('    s = "', ['        "{}\\n" +', '        "{}\\n" + \\']),
        ("E   + ", ["E   + {}", "E   + {}…"]),
        (
            "[09:59:59Z] ",
            ["[10:00:00Z] DEK-Info: AAEC", "[10:00:01Z]", "[10:00:02Z] {}", "[10:00:03Z] AAEC"],
        ),
        ("9 INFO ", ["9 INFO {}", "9 WARN Platte ist voll", "10 INFO {}", "9 INFO AAEC"]),
    ],
    ids=["container", "uhrzeit", "quelltext", "auslassung", "uhrzeit_kopfzeilen", "unterbrochen"],
)
def test_schluesselzeilen_mit_vorsatz_bleiben_draussen(davor, zeilen):
    stueck = base64.b64encode(bytes(range(48))).decode()  # so lang ist eine Schlüsselzeile
    kopf = davor + "-----BEGIN RSA PRIVATE" + " KEY-----"
    text = "\n".join(
        ["Beginn: 1", kopf, *(z.format(stueck) for z in zeilen), "Abbruch: Zeitgrenze"]
    )
    sauber = tests_liste.ohne_schluessel(text)
    assert "AAEC" not in sauber
    assert sauber.startswith("Beginn: 1\n" + davor) and sauber.endswith("\nAbbruch: Zeitgrenze")
    assert ("Platte ist voll" in sauber) == ("Platte ist voll" in text)


@pytest.mark.parametrize(
    "zeile",
    [
        'File "C:/Users/FredHeidinger/AppData/Local/Programs/Python/Python313/Lib/ssl.py", line 7',
        "/home/runner/work/Projekt1/Projekt1/Anwendung/steuerung/Testdienst2: nicht gefunden",
        "Prüfsumme " + "3b5d5c3712955042" * 4 + " stimmt",
        "web-1  | GET /status 200",
    ],
)
def test_gewoehnliche_lange_zeile_nach_schluesselanfang_bleibt(zeile):
    kopf = "web-1  | -----BEGIN PRIVATE" + " KEY-----"
    assert tests_liste.ohne_schluessel(f"{kopf}\n{zeile}").endswith("\n" + zeile)


def test_kurze_schlusszeile_faellt_auch_weg_wenn_vor_dem_anfang_text_stand():
    stueck = base64.b64encode(bytes(range(48))).decode()
    kopf = "web-1  | Schlüssel: -----BEGIN PRIVATE" + " KEY-----"
    text = "\n".join(
        [kopf, f"web-1  | {stueck}", "web-1  | AbCdEf0123456789", "web-1  | GET /status 200"]
    )
    sauber = tests_liste.ohne_schluessel(text)
    assert "AAEC" not in sauber and "AbCdEf" not in sauber
    assert sauber.startswith("web-1  | Schlüssel: [") and sauber.endswith(
        "\nweb-1  | GET /status 200"
    )


@pytest.mark.parametrize(
    "zeile, bleibt",
    [
        (
            "FAILED tests/test_pem.py::test_lesen[2] - ValueError: leer",
            "test_lesen[2] - ValueError",
        ),
        (
            "E   AssertionError: assert 'sha256-47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU=' == ''",
            "E   AssertionError: assert 'sha256-",
        ),
        (
            " FAIL  web/src/pages/Auftragsverwaltung/AuftragsverwaltungSchritt2.test.tsx > speichert",
            ".test.tsx > speichert",
        ),
    ],
    ids=["gleicher_anfang", "pruefsumme", "langer_pfad"],
)
def test_zeile_verschwindet_nie_samt_testnamen(zeile, bleibt):
    """Was wie ein Schlüssel aussieht, wird ersetzt. Der Rest der Zeile sagt, was rot war."""
    kopf = "FAILED tests/test_pem.py::test_lesen[1] - ValueError: -----BEGIN PRIVATE" + " KEY-----"
    sauber = tests_liste.ohne_schluessel(f"{kopf}\n{zeile}\nEnde der Ausgabe")
    assert bleibt in sauber.split("\n")[1]


def test_erwaehnter_schluesselanfang_nimmt_keine_fehlerzeilen_mit():
    """Wo nur der Anfang genannt wird, folgt gewöhnliche Ausgabe. Lange Pfade darin sind kein Schlüssel."""
    kopf = "-----BEGIN PRIVATE" + " KEY-----"
    danach = [
        "steuerung/testdienst.py:206: ValueError",
        "=== short test summary info ===",
        f"FAILED tests/api/anmeldung/test_rechte.py::test_schluessel - ValueError: {kopf} fehlt",
        "FAILED tests/api/anmeldung/test_rechte.py::test_abmelden - assert 1 == 2",
        "ERROR tests/api/anmeldung/test_sitzung0123456789.py::test_beginn",
    ]
    sauber = tests_liste.ohne_schluessel("\n".join([f"E   ValueError: {kopf} fehlt", "", *danach]))
    for zeile in (danach[0], danach[1], danach[3], danach[4]):
        assert zeile in sauber.split("\n")


def test_riesiger_stand_einer_aenderung_kostet_keine_zeit(akteur, projekt):
    _test(akteur, projekt)
    boese = "abc " + ("-----BEGIN PRIVATE" + " KEY-----") * 60_000
    beginn = time.monotonic()
    with pytest.raises(dienst.DienstFehler, match="Stand ist zu lang"):
        tests_liste.aenderung_melden(akteur, projekt, dateien=["src/a.py"], stand=boese)
    assert time.monotonic() - beginn < 2


def test_ergebnis_mit_riesiger_ausgabe_kostet_keine_zeit(akteur, projekt):
    """Was ein Chat schickt, wird gesucht, während sonst niemand schreiben kann."""
    t = _test(akteur, projekt, **am_pc({}))
    kopf = "-----BEGIN PRIVATE" + " KEY-----"
    for boese in (kopf * 60_000, f"{kopf}\n{' ' * 7900}!", f"{kopf}\n{'- ' * 3900}!"):
        lauf = tests_liste.lauf_beginnen(akteur, t)
        beginn = time.monotonic()
        tests_liste.lauf_ergebnis(
            akteur, t, lauf=lauf, ausgang="bestanden", ausgabe=boese, **PC_ERGEBNIS
        )
        assert time.monotonic() - beginn < 2
    lauf = tests_liste.lauf_beginnen(akteur, t)
    beginn = time.monotonic()
    lauf = tests_liste.lauf_ergebnis(
        akteur,
        t,
        lauf=lauf,
        ausgang="bestanden",
        befehl=kopf * 60_000,
        stand="abc " + kopf * 60_000,
    )
    assert time.monotonic() - beginn < 2
    assert lauf.stand.startswith("abc [") and "PRIVATE" not in lauf.stand + lauf.befehl


def test_beim_falschen_test_gemeldet_und_der_richtige_fehlt_in_der_liste(akteur, projekt):
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    with pytest.raises(dienst.DienstFehler, match="T-9"):
        tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, kennung) | {"test": "T-9"})
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG and "lief T-9, nicht T-1" in t.laeufe.get().grund


def _vor(minuten):
    return timezone.now() - timedelta(minutes=minuten)


def test_lauf_von_vor_der_aenderung_macht_nicht_bestanden(akteur, projekt):
    """Der Lauf begann vor der Änderung, KI-PM erfährt erst danach von ihm: Er prüft sie nicht."""
    t = _test(akteur, projekt, ort="server")
    tests_liste.serverlauf_melden(
        projekt, _meldung(projekt, t, _kennung(projekt), beginn=_vor(60), ende=_vor(50))
    )
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG and t.faellig_seit is not None
    assert "Änderung" in t.faellig_grund and t.laeufe.get().ausgang == Testlauf.BESTANDEN


def test_spaetere_aenderung_an_einem_faelligen_test_zaehlt_auch(akteur, projekt):
    """Fällig seit der ersten Änderung; zwischen Start und Meldung kommt eine zweite dazu."""
    t = _test(akteur, projekt, ort="server")
    Test.objects.filter(pk=t.pk).update(faellig_seit=_vor(90), geaendert_am=_vor(90))
    tests_liste.aenderung_melden(akteur, projekt, dateien=["src/neu.py"], stand="def5678")
    t.refresh_from_db()
    assert t.faellig_seit < _vor(89), "fällig bleibt er seit der ersten Änderung"
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.serverlauf_melden(
        projekt, _meldung(projekt, t, kennung, beginn=_vor(60), ende=_vor(50))
    )
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG


def test_aenderung_aus_der_zeit_vor_dem_update_zaehlt_auch(akteur, projekt):
    """Bei vorhandenen Tests ist der Zeitpunkt der letzten Änderung leer; dann gilt faellig_seit."""
    t = _test(akteur, projekt, ort="server")
    Test.objects.filter(pk=t.pk).update(geaendert_am=None)
    tests_liste.serverlauf_melden(
        projekt, _meldung(projekt, t, _kennung(projekt), beginn=_vor(60), ende=_vor(50))
    )
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG


def test_beginn_kommt_vom_testdienst(akteur, projekt):
    """Die Meldung des Chats kommt später als der Start; sonst läge das Ende vor dem Beginn."""
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    beginn = _vor(3)
    tests_liste.serverlauf_melden(projekt, _laeuft(projekt, t, kennung, beginn=beginn))
    lauf.refresh_from_db()
    assert lauf.begonnen_am == beginn and lauf.ausgang == Testlauf.LAEUFT


def test_lauf_eines_tests_ausser_betrieb_wird_noch_abgeschlossen(akteur, projekt):
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    t.refresh_from_db()
    tests_liste.nicht_mehr_gebraucht(akteur, t, erwartete_revision=1, grund="überholt")
    assert tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, kennung))
    lauf.refresh_from_db(), t.refresh_from_db()
    assert lauf.ausgang == Testlauf.BESTANDEN and t.zustand == Test.NICHT_MEHR_GEBRAUCHT


def test_nachgetragen_wird_je_tag_nur_begrenzt(akteur, projekt, monkeypatch):
    """Ein gestörter Testserver soll die Datenbank nicht mit erfundenen Läufen füllen."""
    monkeypatch.setattr(tests_liste, "NACHTRAGEN_JE_TAG", 2)
    t = _test(akteur, projekt, ort="server")
    for i in (1, 2):
        assert tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, _kennung(projekt, i)))
    with pytest.raises(dienst.DienstFehler, match="heute"):
        tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, _kennung(projekt, 3)))
    # Ein gemeldeter Lauf zählt nicht dazu.
    tests_liste.lauf_beginnen(akteur, t, laufkennung=_kennung(projekt, 4))
    assert tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, _kennung(projekt, 4)))


@pytest.mark.parametrize(
    ("zahl", "text"),
    [(12, "12 übersprungen"), (None, "Zahl der Übersprungenen unbekannt"), (0, "")],
)
def test_kasten_nennt_die_zahl_der_uebersprungenen(owner_client, akteur, projekt, zahl, text):
    """pytest fasst gleiche Gründe zu einem Eintrag zusammen; gezählt werden Tests, nicht Einträge."""
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    liste = ["tests/a.py (12 Tests): Windows"] if zahl else []
    tests_liste.serverlauf_melden(
        projekt, _meldung(projekt, t, kennung, uebersprungen=liste, uebersprungen_zahl=zahl)
    )
    seite = owner_client.get(reverse("projekt_detail", kwargs={"kennung": projekt.kennung}))
    inhalt = seite.content.decode()
    assert text in inhalt if text else "bersprungen" not in inhalt


def test_aelterer_lauf_wird_nachgetragen_und_aendert_den_zustand_nicht(akteur, projekt):
    hand, pc = _test(akteur, projekt, art=Test.VON_HAND), _test(akteur, projekt, **am_pc({}))
    for t in (hand, pc):
        with pytest.raises(dienst.DienstFehler, match="nicht für den Testserver"):
            tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, _kennung(projekt)))
    t = _test(akteur, projekt, ort="server")
    neu = _kennung(projekt)
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, neu))
    alt = timezone.now() - timedelta(days=3)
    aelter = _meldung(projekt, t, _kennung(projekt, -4000), beginn=alt, ende=alt)
    lauf = tests_liste.serverlauf_melden(projekt, aelter | {"ausgang": "fehlgeschlagen"})
    assert lauf.ausgang == Testlauf.FEHLGESCHLAGEN and lauf.begonnen_am == alt
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN and tests_liste.letzter_lauf(t).laufkennung == neu


def test_serverlauf_waehrend_eines_offenen_pc_laufs_kommt_danach(akteur, projekt):
    """Sonst fände das Ergebnis vom PC seinen Lauf nicht mehr."""
    t = _test(akteur, projekt, ort="beides")
    pc = tests_liste.lauf_beginnen(akteur, t)
    meldung = _meldung(projekt, t, _kennung(projekt))
    assert tests_liste.serverlauf_melden(projekt, meldung) is None
    tests_liste.lauf_ergebnis(akteur, t, lauf=pc, ausgang="bestanden", **PC_ERGEBNIS)
    assert tests_liste.serverlauf_melden(projekt, meldung) is not None


def test_aenderung_waehrend_des_laufs_macht_danach_wieder_faellig(akteur, projekt):
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.aenderung_melden(akteur, projekt, dateien=["src/neu.py"], stand="def5678")
    tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, kennung))
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG
    assert Testlauf.objects.get().ausgang == Testlauf.BESTANDEN


def test_unbekannter_test_und_test_ausser_betrieb_aendern_nichts(akteur, projekt):
    t = _test(akteur, projekt, ort="server")
    fremd = _meldung(projekt, t, _kennung(projekt)) | {"test": "T-99"}
    with pytest.raises(dienst.DienstFehler, match="T-99"):
        tests_liste.serverlauf_melden(projekt, fremd)
    assert not Testlauf.objects.exists()
    # Ein Lauf eines Tests außer Betrieb steht im Verlauf, mehr nicht.
    t = tests_liste.nicht_mehr_gebraucht(akteur, t, erwartete_revision=1, grund="überholt")
    assert tests_liste.serverlauf_melden(projekt, _meldung(projekt, t, _kennung(projekt)))
    t.refresh_from_db()
    assert t.zustand == Test.NICHT_MEHR_GEBRAUCHT and t.faellig_seit is None
    assert t.laeufe.get().ausgang == Testlauf.BESTANDEN


def test_serverlauf_wird_nicht_durch_zeit_faellig_solange_der_dienst_ihn_kennt(akteur, projekt):
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    lauf = tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    Testlauf.objects.filter(pk=lauf.pk).update(begonnen_am=timezone.now() - timedelta(hours=9))
    t.refresh_from_db()
    assert tests_liste.zustand_jetzt(t) == Test.LAEUFT
    tests_liste.serverlaeufe_abgleichen(projekt, {kennung})
    assert tests_liste.zustand_jetzt(t) == Test.LAEUFT

    # Der Testdienst antwortet, kennt den Lauf aber nicht (mehr): Es kommt kein Ergebnis.
    tests_liste.serverlaeufe_abgleichen(projekt, set())
    assert tests_liste.zustand_jetzt(t) == Test.FAELLIG
    neu = tests_liste.lauf_beginnen(akteur, t, laufkennung=_kennung(projekt, 1))
    assert neu.pk != lauf.pk


def test_wieder_aufgetauchter_lauf_gilt_weiter(akteur, projekt):
    t = _test(akteur, projekt, ort="server")
    kennung = _kennung(projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=kennung)
    tests_liste.serverlaeufe_abgleichen(projekt, set())
    tests_liste.serverlaeufe_abgleichen(projekt, {kennung})
    t.refresh_from_db()
    assert tests_liste.zustand_jetzt(t) == Test.LAEUFT


def test_pc_laeufe_gelten_weiter_nach_vier_stunden_als_ohne_ergebnis(akteur, projekt):
    t = _test(akteur, projekt, ort="pc", ort_grund="Windows")
    lauf = tests_liste.lauf_beginnen(akteur, t)
    Testlauf.objects.filter(pk=lauf.pk).update(begonnen_am=timezone.now() - timedelta(hours=9))
    tests_liste.serverlaeufe_abgleichen(projekt, set())
    t.refresh_from_db()
    assert tests_liste.zustand_jetzt(t) == Test.FAELLIG
    lauf.refresh_from_db()
    assert lauf.dienst_fehlt_seit is None


def test_geheimnisse_aus_dem_protokoll_bleiben_draussen(akteur, projekt):
    t = _test(akteur, projekt, ort="server")
    token = "ghp_" + "a" * 36
    kennung = _kennung(projekt)
    tests_liste.serverlauf_melden(
        projekt,
        _meldung(
            projekt,
            t,
            kennung,
            ausgabe="x" * 9000 + f"\nToken {token}\nSCHLUSS",
            uebersprungen=[f"test_a: {token}"],
        ),
    )
    lauf = Testlauf.objects.get()
    assert token not in lauf.ausgabe + str(lauf.uebersprungen)
    assert len(lauf.ausgabe) <= tests_liste.AUSGABE_LAENGE and lauf.ausgabe.endswith("SCHLUSS")


def test_anzeige_kuerzt_einen_vollen_commit(akteur, projekt, bindung):
    t = _test(akteur, projekt, **am_pc({}))
    lauf = tests_liste.lauf_beginnen(akteur, t)
    for stand, gezeigt in (
        ("a1b2c3d4" * 5, "a1b2c3d4a1"),
        ("v2.1 mit Nachtrag", "v2.1 mit Nachtrag"),
    ):
        Testlauf.objects.filter(pk=lauf.pk).update(stand=stand)
        zeile = tests_liste.fuer_ueberblick(akteur, projekt)["tests"][0]
        assert zeile["letzter_lauf"]["stand"] == gezeigt
