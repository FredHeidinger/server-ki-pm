"""KIPM-72: Auf dem Testserver läuft nur, was in KI-PM angelegt ist. Die KI legt den Test zuerst an,
startet ihn mit seiner Nummer, und KI-PM trägt das Ergebnis ohne Zutun ein.

KI-PM legt selbst keine Tests an. In einem Projekt mit freigegebenem Auftrag legt eine KI Tests ohne
Freds einzelnes Ja an; er sieht jeden und schaltet ihn im Überblick ab.
"""

import json
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from steuerung import dienst, mcp, pflegeregeln, testdienst, tests_liste
from steuerung.models import Auftrag, Ereignis, Test, Testlauf
from tests.conftest import arbeitspaket
from tests.test_mcp import _werkzeug

pytestmark = pytest.mark.django_db

STAND = "c" * 40
ERKANNT = "automatisch erkannt"  # dasselbe Wort schickt 05-Testdienst/pc/testdienst.py


def _zeit(zeit) -> str:
    return f"{zeit.astimezone(tz=None):%Y-%m-%dT%H:%M:%S%z}"


def _lauf(nummer=1, **mehr) -> dict:
    """Ein Lauf, wie ihn der Testserver nennt."""
    beginn = timezone.now() - timedelta(minutes=60 - nummer)
    return {
        "kennung": f"synth-a-20270102-{nummer:06}",
        "test": "T-1",
        "arbeitsort": "repo",
        "ausgang": "bestanden",
        "rueckgabe": 0,
        "stand": STAND,
        "baum": "d" * 40,
        "ungesichert": False,
        "befehl": ["automatisch erkannt"],
        "beginn": _zeit(beginn),
        "ende": _zeit(beginn + timedelta(seconds=30)),
        "grund": "",
        "uebersprungen": [],
        "uebersprungen_zahl": 0,
        "hinweise": [],
        "protokoll": "ERGEBNIS: GRÜN\n",
    } | mehr


def _eintragen(*laeufe, projekt="synth-a") -> dict:
    return testdienst.eintragen(json.dumps({"fassung": 1, "laeufe": {projekt: list(laeufe)}}))


def _test(akteur, projekt, **mehr) -> Test:
    mehr.setdefault("name", "Durchgang")
    mehr.setdefault("ausfuehrung", "uv run pytest")
    return tests_liste.anlegen(akteur, projekt, **mehr)


def _erkannter(akteur, projekt) -> Test:
    """„Alle Tests“ dieses Ordners, angelegt vor den Läufen aus ``_lauf``."""
    t = _test(akteur, projekt, name="Alle Tests", ausfuehrung=ERKANNT, arbeitsorte=["repo"])
    Test.objects.update(geaendert_am=timezone.now() - timedelta(hours=2))
    return t


def _kasten(client, projekt) -> str:
    html = client.get(reverse("projekt_detail", kwargs={"kennung": projekt.kennung}))
    return html.content.decode().split('id="tests"')[1].split("</section>")[0]


# --- Auf dem Testserver läuft nur, was hier angelegt ist ------------------------------------------


def test_angelegt_gestartet_eingetragen(client, akteur, projekt, bindung):
    t = _erkannter(akteur, projekt)
    fehler, daten = _werkzeug(client, bindung.klartext, "kipm_tests", fred_sagte=None)
    assert not fehler
    (eintrag,) = daten["tests"]
    assert eintrag["ausfuehrung"].endswith("testdienst.py testen T-1")
    assert eintrag["befehl_im_test"] == ERKANNT

    wartet = _lauf(ausgang="laeuft", rueckgabe=None, ende=None, protokoll="")
    assert _eintragen(wartet)["eingetragen"] == 1
    t.refresh_from_db()
    assert tests_liste.zustand_jetzt(t) == Test.LAEUFT
    assert _eintragen(_lauf()) == {"eingetragen": 1, "uebergangen": {}}
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN and t.laeufe.get().ausgang == "bestanden"


@pytest.mark.parametrize("test", ["", "alle"])
def test_ein_lauf_ohne_testnummer_steht_nirgends(akteur, projekt, test):
    """Solche Läufe startet der Startbefehl nicht mehr; frühere kennt der Testserver noch. KI-PM legt
    dafür nichts an, und es ist auch nichts zu melden."""
    assert _eintragen(_lauf(test=test)) == {"eingetragen": 0, "uebergangen": {}}
    assert not Test.objects.exists() and not Testlauf.objects.exists()
    # Auch der automatisch erkannte Test bekommt ihn nicht.
    _erkannter(akteur, projekt)
    assert _eintragen(_lauf(test=test)) == {"eingetragen": 0, "uebergangen": {}}
    assert Test.objects.count() == 1 and not Testlauf.objects.exists()


@pytest.mark.parametrize("test", ["", "alle"])
def test_als_lauf_eines_tests_gemeldet_endet_er_mit_der_auskunft(akteur, projekt, test):
    t = _test(akteur, projekt, ort="server")
    tests_liste.lauf_beginnen(akteur, t, laufkennung=_lauf()["kennung"])
    _eintragen(_lauf(test=test))
    lauf = t.laeufe.get()
    assert lauf.ausgang == "fehlgeschlagen" and "ohne Testnummer" in lauf.grund
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG


def test_automatisch_erkannt_gilt_fuer_genau_einen_ordner(akteur, projekt):
    """Sonst überdeckte das grüne Ergebnis des einen Ordners das rote des anderen."""
    dienst.arbeitsort_anlegen(akteur, projekt, kennung="web", name="Weboberfläche")
    for orte in ([], ["repo", "web"]):
        with pytest.raises(dienst.DienstFehler, match="genau einen Arbeitsort"):
            _test(akteur, projekt, ausfuehrung=ERKANNT, arbeitsorte=orte)
    t = _test(akteur, projekt, ausfuehrung=ERKANNT, arbeitsorte=["repo"])
    for orte in ([], ["repo", "web"]):
        with pytest.raises(dienst.DienstFehler, match="genau einen Arbeitsort"):
            tests_liste.aendern(akteur, t, erwartete_revision=1, arbeitsorte=orte)
    eigener = _test(akteur, projekt)
    with pytest.raises(dienst.DienstFehler, match="genau einen Arbeitsort"):
        tests_liste.aendern(akteur, eigener, erwartete_revision=1, ausfuehrung=ERKANNT)
    neu = tests_liste.aendern(
        akteur, t, erwartete_revision=1, arbeitsorte=["web"], name="Alle im Web"
    )
    assert [o.kennung for o in neu.arbeitsorte.all()] == ["web"]


def test_vom_chat_gemeldeter_beginn_gilt(akteur, projekt):
    t = _erkannter(akteur, projekt)
    tests_liste.lauf_beginnen(akteur, t, laufkennung=_lauf()["kennung"])
    assert _eintragen(_lauf())["eingetragen"] == 1
    assert t.laeufe.get().ausgang == "bestanden"


def test_hinweise_und_ungesicherter_stand_stehen_beim_lauf(
    client, owner_client, akteur, projekt, bindung
):
    _erkannter(akteur, projekt)
    hinweis = "2 Werte in der Kopie durch erfundene ersetzt: tests/daten.py"
    _eintragen(_lauf(ungesichert=True, hinweise=[hinweis, "<b>x</b>"]))
    kasten = _kasten(owner_client, projekt)
    assert hinweis in kasten and "<b>x</b>" not in kasten
    assert f"Stand {STAND[:10]} mit Änderungen ohne Commit" in kasten
    fehler, daten = _werkzeug(client, bindung.klartext, "kipm_tests", test="T-1", fred_sagte=None)
    assert not fehler
    (lauf,) = daten["test"]["laeufe"]
    assert lauf["ungesichert"] is True and lauf["hinweise"][0] == hinweis
    assert "mit Änderungen ohne Commit" in Ereignis.objects.get(ereignis="Test bestanden").anlass


def test_schon_waehrend_des_laufs_steht_da_was_geprueft_wird(
    client, owner_client, akteur, projekt, bindung
):
    _erkannter(akteur, projekt)
    _eintragen(_lauf(ausgang="laeuft", rueckgabe=None, ende=None, ungesichert=True))
    assert "mit Änderungen ohne Commit" in _kasten(owner_client, projekt)
    daten = _werkzeug(client, bindung.klartext, "kipm_tests", test="T-1", fred_sagte=None)[1]
    (lauf,) = daten["test"]["laeufe"]
    assert (lauf["ausgang"], lauf["ungesichert"], lauf["stand"]) == ("laeuft", True, STAND)
    _eintragen(_lauf(ausgang="fehlgeschlagen", rueckgabe=1, ungesichert=True))
    (kurz,) = tests_liste.fuer_planung(projekt)["liste"]
    assert (kurz["letzter_lauf"]["stand"], kurz["letzter_lauf"]["ungesichert"]) == (STAND, True)


def test_hinweise_werden_bereinigt_und_begrenzt(akteur, projekt):
    _erkannter(akteur, projekt)
    token = "ghp_" + "a" * 36
    _eintragen(_lauf(hinweise=[f"Datei {token}", "x" * 5000, *["mehr"] * 500]))
    hinweise = Testlauf.objects.get().hinweise
    assert token not in hinweise[0] and len(hinweise[1]) <= 500 and len(hinweise) <= 100


@pytest.mark.parametrize("kaputt", [{"hinweise": "text"}, {"ungesichert": "ja"}])
def test_unlesbare_angaben_werden_genannt(projekt, kaputt):
    assert _eintragen(_lauf(**kaputt))["uebergangen"] == {
        "synth-a": ["synth-a-20270102-000001: Angaben nicht lesbar"]
    }


def test_gefragt_wird_fuer_jedes_aktive_projekt(akteur, projekt, projekt_b, capsys):
    dienst.projekt_registrieren(akteur, kennung="Mit_Unterstrich", name="Passt nicht zum Dienst")
    assert testdienst.projekte() == ["synth-a", "synth-b"]
    projekt_b.aktiv = False
    projekt_b.save()
    call_command("testdienst", "projekte")
    assert capsys.readouterr().out.split() == ["synth-a"]


def test_ausbleibende_ergebnisse_fallen_auch_ohne_gemeldeten_beginn_auf(
    akteur, projekt, projekt_b, settings, tmp_path
):
    settings.KIPM_TESTDIENST_STAND = tmp_path / "stand.json"
    _test(akteur, projekt)
    _test(akteur, projekt_b, ort="pc", ort_grund="Windows")
    assert testdienst.warnung(projekt) == ""  # nicht eingerichtet, nichts offen
    alt = (timezone.now() - timedelta(hours=1)).isoformat()
    settings.KIPM_TESTDIENST_STAND.write_text(json.dumps({"letzter_abruf": alt}), "utf-8")
    assert "nicht mehr Ergebnisse abgeholt" in testdienst.warnung(projekt)
    assert testdienst.warnung(projekt_b) == ""  # seine Tests laufen nur am PC


# --- Ohne Angabe läuft ein Test auf dem Testserver ------------------------------------------------


def test_ohne_ort_gilt_der_testserver(akteur, projekt):
    t = _test(akteur, projekt)
    assert t.ort == "" and tests_liste.ort_jetzt(t) == "server"
    assert tests_liste.aufruf(t).endswith("testdienst.py testen T-1")
    with pytest.raises(dienst.DienstFehler, match="Testserver.*ort=pc"):
        tests_liste.lauf_beginnen(akteur, t)
    assert _eintragen(_lauf(test="T-1")) == {"eingetragen": 1, "uebergangen": {}}


def test_vom_pc_auf_den_ueblichen_ort_macht_faellig(akteur, projekt):
    """Ohne Angabe heißt Testserver; was am PC bestand, ist dort nicht geprüft."""
    t = _test(akteur, projekt, ort="pc", ort_grund="braucht das Board")
    lauf = tests_liste.lauf_beginnen(akteur, t)
    tests_liste.lauf_ergebnis(akteur, t, lauf=lauf, ausgang="bestanden", befehl="x", stand=STAND)
    t = tests_liste.aendern(akteur, t, erwartete_revision=1, ort="", ort_grund="")
    assert tests_liste.ort_jetzt(t) == "server" and t.zustand == Test.FAELLIG


def test_von_hand_bestanden_gilt_nicht_fuer_den_testserver(akteur, projekt):
    """Umgekehrt bleibt das Ergebnis stehen (tests/test_testliste_faellig.py)."""
    t = _test(akteur, projekt, art=Test.VON_HAND, ausfuehrung="Seite ansehen")
    lauf = tests_liste.lauf_beginnen(akteur, t)
    tests_liste.lauf_ergebnis(akteur, t, lauf=lauf, ausgang="bestanden", befehl="x", stand="")
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN
    t = tests_liste.aendern(akteur, t, erwartete_revision=1, art=Test.AUTOMATISCH)
    assert t.zustand == Test.FAELLIG and t.faellig_grund == "Art geändert"


@pytest.mark.parametrize(
    "wort", ["Automatisch erkannt", "automatisch  erkannt", "AUTOMATISCH ERKANNT"]
)
def test_automatisch_erkannt_gilt_in_jeder_schreibweise(akteur, projekt, wort):
    """Sonst führte der Testserver die Worte als Befehl aus."""
    assert _test(akteur, projekt, ausfuehrung=wort, arbeitsorte=["repo"]).ausfuehrung == ERKANNT


def test_ein_test_von_hand_nimmt_keine_laufkennung(akteur, projekt):
    """Sonst stünde er auf „läuft“, und Freds Knöpfe wären weg."""
    t = _test(akteur, projekt, art=Test.VON_HAND, ausfuehrung="Seite ansehen")
    with pytest.raises(dienst.DienstFehler, match="von Hand"):
        tests_liste.lauf_beginnen(akteur, t, laufkennung=_lauf()["kennung"])
    assert not t.laeufe.exists()


def test_lauf_mit_ungesicherten_aenderungen_steht_nicht_fuer_den_commit(akteur, projekt):
    """Der Commit allein wurde so nie geprüft: Wird auf ihm eine Änderung gemeldet, ist der Test
    fällig. Ohne ungesicherte Änderungen behält er sein Ergebnis."""
    _erkannter(akteur, projekt)
    _eintragen(_lauf(1))
    aenderung = {"dateien": ["src/a.py"], "stand": STAND}
    assert tests_liste.aenderung_melden(akteur, projekt, **aenderung) == []
    _eintragen(_lauf(2, ungesichert=True))
    assert len(tests_liste.aenderung_melden(akteur, projekt, **aenderung)) == 1


def test_erinnerungen_nennen_den_einen_weg(akteur, projekt):
    ohne = tests_liste.fuer_sitzungsstart(projekt)["hinweis"]
    assert ohne.startswith("Dieses Projekt hat noch keine Testliste")
    assert "läuft nur, was hier angelegt ist" in ohne and len(ohne) <= 600
    assert ohne.index("kipm_test_anlegen") < ohne.index("testdienst.py testen T-")
    _test(akteur, projekt)
    hinweis = tests_liste.fuer_sitzungsstart(projekt)["hinweis"]
    assert "Testserver" in hinweis and "nicht auf den PC" in hinweis and len(hinweis) <= 600
    assert "laufkennung" not in hinweis  # den Beginn meldet niemand mehr


def test_jeder_verbundene_chat_liest_erst_anlegen_dann_starten():
    """Fred: „in der KIPM-Verbindung muss ja festgeschrieben sein …, dass … diese in KIPM angelegt
    werden“."""
    fuer_alle = pflegeregeln.AUSLIEFERUNG
    assert "Testserver" in fuer_alle and "nur, was in der Testliste steht" in fuer_alle
    assert "zuerst an (kipm_test_anlegen)" in fuer_alle
    schild = {w["name"]: w["description"] for w in mcp.werkzeugliste()}
    assert "nur, was hier steht" in schild["kipm_tests"]
    assert ERKANNT in schild["kipm_test_anlegen"] and "zuerst" in schild["kipm_test_anlegen"]


# --- Anlegen ohne einzelnes Ja --------------------------------------------------------------------


def _anlegen(client, bindung, **mehr):
    angaben = {"name": "Neuer Test", "ausfuehrung": "uv run pytest tests/neu.py"} | mehr
    return _werkzeug(client, bindung.klartext, "kipm_test_anlegen", fred_sagte=None, **angaben)


def test_mit_freigegebenem_auftrag_legt_die_ki_tests_an(client, projekt, bindung, freigegeben):
    fehler, daten = _anlegen(client, bindung)
    assert not fehler, daten
    e = Ereignis.objects.get(ereignis="Test angelegt")
    assert e.akteur_name == "Chat A" and freigegeben.nummer in e.anlass
    assert "Fred sagte" not in e.anlass
    # Auch in Arbeit trägt der Auftrag; erledigt oder zurück im Entwurf nicht mehr.
    Auftrag.objects.update(zustand=Auftrag.IN_ARBEIT)
    assert not _anlegen(client, bindung, name="Zweiter")[0]
    for zustand in (Auftrag.ENTWURF, Auftrag.ERLEDIGT, Auftrag.BLOCKIERT, Auftrag.ABGEBROCHEN):
        Auftrag.objects.update(zustand=zustand)
        fehler, daten = _anlegen(client, bindung, name=f"Mit {zustand}")
        assert fehler and "Frag Fred" in daten["fehler"], zustand
    assert Test.objects.count() == 2


def test_ohne_freigegebenen_auftrag_bleibt_freds_ja_noetig(
    client, akteur, projekt, projekt_b, bindung
):
    arbeitspaket(akteur, projekt)  # nur ein Entwurf
    fremd = arbeitspaket(akteur, projekt_b)
    dienst.auftrag_freigeben(akteur, fremd)  # freigegeben, aber in einem anderen Projekt
    fehler, daten = _anlegen(client, bindung)
    assert fehler and "Frag Fred" in daten["fehler"] and not Test.objects.exists()
    assert not _werkzeug(client, bindung.klartext, "kipm_test_anlegen", name="N", ausfuehrung="x")[
        0
    ]


@pytest.mark.parametrize(
    "angaben",
    [
        {"art": "hand"},
        {"ort": "pc", "ort_grund": "Windows"},
        {"ort": "beides"},
    ],
)
def test_arbeit_fuer_fred_und_tests_am_pc_brauchen_sein_ja(
    client, projekt, bindung, freigegeben, angaben
):
    fehler, daten = _anlegen(client, bindung, **angaben)
    assert fehler and "Frag Fred" in daten["fehler"] and not Test.objects.exists()


def test_aendern_und_abschalten_brauchen_weiter_ein_ja(client, projekt, bindung, freigegeben):
    _anlegen(client, bindung)
    for mehr in ({"name": "Anders"}, {"nicht_mehr_gebraucht": True, "grund": "weg"}):
        angaben = {"test": "T-1", "revision": 1, "fred_sagte": None} | mehr
        fehler, daten = _werkzeug(client, bindung.klartext, "kipm_test_aendern", **angaben)
        assert fehler and "Frag Fred" in daten["fehler"]
    assert Test.objects.get().revision == 1


def test_wiederholung_wirkt_auch_nach_dem_ende_des_auftrags_nur_einmal(
    client, projekt, bindung, freigegeben
):
    erst = _anlegen(client, bindung, anfrage_kennung="a-1")[1]
    Auftrag.objects.update(zustand=Auftrag.ERLEDIGT)
    fehler, daten = _anlegen(client, bindung, anfrage_kennung="a-1")
    assert not fehler and daten["test"]["kennung"] == erst["test"]["kennung"]
    assert Test.objects.count() == 1


# --- Fred schaltet ab -----------------------------------------------------------------------------


def _abschalten(client, projekt, test, **felder):
    url = reverse("test_abschalten", kwargs={"kennung": projekt.kennung, "nummer": test.nummer})
    return client.post(url, {"revision": test.revision, "grund": "doppelt"} | felder, follow=True)


def test_fred_schaltet_einen_test_im_ueberblick_ab(owner_client, akteur, projekt):
    t = _test(akteur, projekt)
    assert "Test abschalten" in _kasten(owner_client, projekt)
    _abschalten(owner_client, projekt, t)
    t.refresh_from_db()
    assert t.zustand == Test.NICHT_MEHR_GEBRAUCHT and t.grund == "doppelt"
    kasten = _kasten(owner_client, projekt)
    assert "Nicht mehr gebraucht (1)" in kasten and "Test abschalten" not in kasten


def test_abschalten_verlangt_grund_und_aktuelle_seite(owner_client, akteur, projekt):
    t = _test(akteur, projekt)
    assert "Grund fehlt" in _abschalten(owner_client, projekt, t, grund=" ").content.decode()
    tests_liste.aendern(akteur, t, erwartete_revision=1, name="Neuer Name")
    for revision in (1, "x", ""):
        _abschalten(owner_client, projekt, t, revision=revision)
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG


def test_abschalten_darf_nur_der_owner(client, akteur, projekt, zweiter_mensch):
    t = _test(akteur, projekt)
    client.force_login(zweiter_mensch)
    assert "disabled" in _kasten(client, projekt)
    _abschalten(client, projekt, t)
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG
