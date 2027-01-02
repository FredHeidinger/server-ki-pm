"""KIPM-55 (Testliste 6/9): Kasten „Tests“ im Überblick samt Knöpfen für Tests von Hand.

Fred sieht den Stand der Tests dort, wo er ohnehin hinschaut: je Test eine Zeile mit Name,
„gehört zu“, Zustand als Wort und letztem Lauf samt Laufnummer. Zu tun ist nichts; nur ein fälliger
Test von Hand zeigt „bestanden“ und „nicht bestanden“. Was der Kasten zeigt und wann die Knöpfe
erscheinen, regelt allein ``steuerung/tests_liste.py`` (``fuer_ueberblick``, ``von_hand_melden``);
View und Vorlage rufen nur den Dienst.
"""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from steuerung import dienst, tests_liste
from steuerung.models import Ereignis, Test, Testlauf
from tests.conftest import am_pc

pytestmark = pytest.mark.django_db

ERGEBNIS = {"befehl": "uv run pytest tests/durchgang", "stand": "abc1234"}


def _test(akteur, projekt, name="Durchgang Rechnung", zustand=Test.FAELLIG, **mehr) -> Test:
    mehr.setdefault("ausfuehrung", "uv run pytest tests/durchgang")
    t = tests_liste.anlegen(akteur, projekt, name=name, **am_pc(mehr))
    if zustand != Test.FAELLIG:
        Test.objects.filter(pk=t.pk).update(zustand=zustand, faellig_seit=None, faellig_grund="")
        t.refresh_from_db()
    return t


def _von_hand(akteur, projekt, name="Rechnung am Bildschirm prüfen", **mehr) -> Test:
    mehr.setdefault("ausfuehrung", "1. Rechnung öffnen\n2. Summe vergleichen")
    return _test(akteur, projekt, name=name, art=Test.VON_HAND, **mehr)


def _gelaufen(chat, t, ausgang=Testlauf.BESTANDEN, **angaben) -> Testlauf:
    lauf = tests_liste.lauf_beginnen(chat, t)
    return tests_liste.lauf_ergebnis(chat, t, lauf=lauf, ausgang=ausgang, **(ERGEBNIS | angaben))


def _aelter(lauf: Testlauf, stunden: float) -> None:
    Testlauf.objects.filter(pk=lauf.pk).update(
        begonnen_am=timezone.now() - timedelta(hours=stunden)
    )


def _chat(bindung, projekt) -> dienst.Akteur:
    return dienst.Akteur.aus_bindung(bindung, projekt=projekt)


def _zeile(akteur, projekt, test: Test) -> dict:
    daten = tests_liste.fuer_ueberblick(akteur, projekt)
    return next(z for z in daten["tests"] + daten["ausser_betrieb"] if z["kennung"] == test.kennung)


def _ueberblick(projekt) -> str:
    return reverse("projekt_detail", kwargs={"kennung": projekt.kennung})


def _melden_url(projekt, test: Test) -> str:
    return reverse("test_von_hand", kwargs={"kennung": projekt.kennung, "nummer": test.nummer})


def _kasten(client, projekt) -> str:
    html = client.get(_ueberblick(projekt)).content.decode()
    return html.split('id="tests"')[1].split("</section>")[0]


def _tag(zeit) -> str:
    return f"{timezone.localtime(zeit):%d.%m.%Y %H:%M}"


def _ereignisse(test: Test) -> list[str]:
    return list(
        Ereignis.objects.filter(
            projekt=test.projekt, objekt_typ="Test", objekt_kennung=test.kennung
        )
        .order_by("id")
        .values_list("ereignis", flat=True)
    )


# --- Dienst: was der Kasten zeigt --------------------------------------------------------------


def test_projekt_ohne_tests_hat_eine_leere_liste(akteur, projekt):
    assert tests_liste.fuer_ueberblick(akteur, projekt) == {
        "tests": [],
        "ausser_betrieb": [],
        "zaehlung": [],
    }


def test_zeile_nennt_name_gehoert_zu_zustand_und_letzten_lauf_mit_nummer(akteur, projekt, bindung):
    t = _test(
        akteur,
        projekt,
        beschreibung="Von der Eingabe bis zur gedruckten Rechnung.",
        module=["kern"],
        arbeitsorte=["repo"],
        pfadmuster=["src/rechnung/**"],
    )
    lauf = _gelaufen(_chat(bindung, projekt), t)
    z = _zeile(akteur, projekt, t)
    assert z["kennung"] == "T-1" and z["nummer"] == 1 and z["name"] == "Durchgang Rechnung"
    assert z["beschreibung"] == "Von der Eingabe bis zur gedruckten Rechnung."
    assert z["ausfuehrung"] == "uv run pytest tests/durchgang"
    assert z["art"] == "automatisch" and z["von_hand"] is False
    assert z["zustand"] == Test.BESTANDEN and z["zustand_wort"] == "bestanden"
    assert z["gehoert_zu"] == [
        "Modul Kern",
        "Arbeitsort Repository synth-a",
        "Dateien src/rechnung/**",
    ]
    assert z["melden"] is None and z["aenderung"] is None
    letzter = z["letzter_lauf"]
    assert letzter["lauf"] == lauf.pk and letzter["ausgang"] == Testlauf.BESTANDEN
    assert letzter["ausgang_wort"] == "bestanden" and letzter["stand"] == "abc1234"
    assert letzter["befehl"] == "uv run pytest tests/durchgang"
    assert letzter["beendet"] == lauf.beendet_am and letzter["begonnen"] == lauf.begonnen_am
    assert letzter["gemeldet_von"] == "Chat A" and letzter["ohne_ergebnis"] is False
    assert z["laeufe"] == [letzter]


def test_ohne_gehoert_zu_gilt_das_ganze_projekt_und_ohne_lauf_steht_keiner_da(akteur, projekt):
    t = _test(akteur, projekt)
    z = _zeile(akteur, projekt, t)
    assert z["gehoert_zu"] == ["ganzes Projekt"]
    assert z["letzter_lauf"] is None and z["laeufe"] == []
    assert z["zustand"] == Test.FAELLIG and z["zustand_wort"] == "fällig"
    assert z["aenderung"] == {
        "seit": t.faellig_seit,
        "grund": "neu angelegt",
        "erst_nach_lauf": False,
    }
    nur_pfad = _test(akteur, projekt, name="Nur Pfad", pfadmuster=["docs/api/**", "*.proto"])
    assert _zeile(akteur, projekt, nur_pfad)["gehoert_zu"] == [
        "ganzes Projekt",
        "Dateien docs/api/**, *.proto",
    ]


def test_laeuft_ohne_ergebnis_nach_vier_stunden_zeigt_faellig(akteur, projekt, bindung):
    """Für die Anzeige gilt ``zustand_jetzt``, nicht der gespeicherte Zustand."""
    t = _test(akteur, projekt)
    lauf = tests_liste.lauf_beginnen(_chat(bindung, projekt), t)
    z = _zeile(akteur, projekt, t)
    assert z["zustand"] == Test.LAEUFT and z["zustand_wort"] == "läuft"
    assert z["letzter_lauf"]["lauf"] == lauf.pk and z["letzter_lauf"]["ohne_ergebnis"] is False
    assert z["letzter_lauf"]["ausgang_wort"] == "läuft" and z["letzter_lauf"]["beendet"] is None
    _aelter(lauf, dienst.STILL_STUNDEN + 1)
    z = _zeile(akteur, projekt, t)
    assert z["zustand"] == Test.FAELLIG and z["zustand_wort"] == "fällig"
    assert z["letzter_lauf"]["lauf"] == lauf.pk and z["letzter_lauf"]["ohne_ergebnis"] is True
    t.refresh_from_db()
    assert t.zustand == Test.LAEUFT  # gespeichert wird beim Lesen nichts


def test_hoechstens_fuenf_laeufe_neuester_zuerst(akteur, projekt, bindung):
    t = _test(akteur, projekt)
    chat = _chat(bindung, projekt)
    laeufe = [_gelaufen(chat, t, stand=f"stand{i}") for i in range(7)]
    z = _zeile(akteur, projekt, t)
    assert tests_liste.LAEUFE_IM_UEBERBLICK == 5
    assert [x["lauf"] for x in z["laeufe"]] == [x.pk for x in reversed(laeufe)][:5]
    assert z["letzter_lauf"] == z["laeufe"][0] and z["weitere_laeufe"] == 2


def test_reihenfolge_was_fred_braucht_steht_oben_und_die_zaehlung_stimmt(akteur, projekt):
    bestanden = _test(akteur, projekt, name="A", zustand=Test.BESTANDEN)
    laeuft = _test(akteur, projekt, name="B", zustand=Test.LAEUFT)
    faellig = _test(akteur, projekt, name="C")
    kaputt = _test(akteur, projekt, name="D", zustand=Test.FEHLGESCHLAGEN)
    faellig2 = _test(akteur, projekt, name="E")
    weg = _test(akteur, projekt, name="F")
    tests_liste.nicht_mehr_gebraucht(akteur, weg, erwartete_revision=1, grund="Modul entfällt")
    daten = tests_liste.fuer_ueberblick(akteur, projekt)
    assert [z["kennung"] for z in daten["tests"]] == [
        kaputt.kennung,
        faellig.kennung,
        faellig2.kennung,
        laeuft.kennung,
        bestanden.kennung,
    ]
    assert daten["zaehlung"] == [
        ("fehlgeschlagen", 1),
        ("fällig", 2),
        ("läuft", 1),
        ("bestanden", 1),
    ]
    (aus,) = daten["ausser_betrieb"]
    assert aus["kennung"] == weg.kennung and aus["grund"] == "Modul entfällt"
    assert aus["zustand_wort"] == "nicht mehr gebraucht" and aus["melden"] is None


@pytest.mark.parametrize(
    ("art", "zustand", "knoepfe"),
    [
        (Test.VON_HAND, Test.FAELLIG, True),
        (Test.VON_HAND, Test.BESTANDEN, False),
        (Test.VON_HAND, Test.FEHLGESCHLAGEN, False),
        (Test.VON_HAND, Test.NEU, False),
        (Test.VON_HAND, Test.LAEUFT, False),
        (Test.AUTOMATISCH, Test.FAELLIG, False),
        (Test.AUTOMATISCH, Test.FEHLGESCHLAGEN, False),
        (Test.AUTOMATISCH, Test.BESTANDEN, False),
    ],
)
def test_knoepfe_nur_bei_faelligem_test_von_hand(akteur, projekt, art, zustand, knoepfe):
    t = _test(akteur, projekt, art=art, zustand=zustand)
    melden = _zeile(akteur, projekt, t)["melden"]
    if knoepfe:
        assert melden == {"gesperrt": "", "stand": tests_liste.seitenstand(t)}
    else:
        assert melden is None


def test_knoepfe_auch_wenn_ein_lauf_von_hand_ohne_ergebnis_blieb(akteur, projekt, bindung):
    t = _von_hand(akteur, projekt)
    lauf = tests_liste.lauf_beginnen(_chat(bindung, projekt), t)
    assert _zeile(akteur, projekt, t)["melden"] is None
    _aelter(lauf, dienst.STILL_STUNDEN + 1)
    assert _zeile(akteur, projekt, t)["melden"] == {
        "gesperrt": "",
        "stand": tests_liste.seitenstand(t),
    }


def test_wer_nicht_melden_darf_sieht_die_knoepfe_gesperrt_mit_grund(
    akteur, projekt, zweiter_mensch
):
    t = _von_hand(akteur, projekt)
    mensch = dienst.Akteur.aus_benutzer(zweiter_mensch)
    assert _zeile(mensch, projekt, t)["melden"] == {
        "gesperrt": "Testläufe melden darf nur der Owner.",
        "stand": tests_liste.seitenstand(t),
    }


def test_fremder_chat_sieht_die_liste_nicht(akteur, projekt, projekt_b, bindung_b):
    _test(akteur, projekt)
    with pytest.raises(dienst.KeinZugriff, match="Nicht gefunden"):
        tests_liste.fuer_ueberblick(_chat(bindung_b, projekt_b), projekt)


def test_ueberblick_lesen_schreibt_nichts(akteur, projekt, bindung):
    t = _von_hand(akteur, projekt)
    _gelaufen(_chat(bindung, projekt), t)
    ereignisse, laeufe = Ereignis.objects.count(), Testlauf.objects.count()
    tests_liste.fuer_ueberblick(akteur, projekt)
    assert (Ereignis.objects.count(), Testlauf.objects.count()) == (ereignisse, laeufe)


# --- Dienst: von Hand melden -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ausgang", "zustand", "ereignis"),
    [
        (Testlauf.BESTANDEN, Test.BESTANDEN, "Test bestanden"),
        (Testlauf.FEHLGESCHLAGEN, Test.FEHLGESCHLAGEN, "Test fehlgeschlagen"),
    ],
)
def test_von_hand_melden_ist_beginn_und_ergebnis_in_einem_schritt(
    akteur, projekt, ausgang, zustand, ereignis
):
    t = _von_hand(akteur, projekt)
    lauf = tests_liste.von_hand_melden(
        akteur, t, ausgang=ausgang, gelesen=tests_liste.seitenstand(t)
    )
    t.refresh_from_db()
    assert t.zustand == zustand and t.faellig_seit is None and t.faellig_grund == ""
    assert list(t.laeufe.all()) == [lauf]
    assert lauf.ausgang == ausgang and lauf.befehl == "von Hand" and lauf.stand == ""
    assert lauf.beendet_am is not None and lauf.gemeldet_von == "owner-test"
    assert lauf.benutzer == akteur.benutzer and lauf.bindung is None
    assert _ereignisse(t) == ["Test angelegt", "Testlauf begonnen", ereignis]


def test_von_hand_melden_loest_einen_lauf_ohne_ergebnis_ab(akteur, projekt, bindung):
    t = _von_hand(akteur, projekt)
    alt = tests_liste.lauf_beginnen(_chat(bindung, projekt), t)
    with pytest.raises(dienst.Konflikt, match="T-1 ist nicht fällig"):
        tests_liste.von_hand_melden(
            akteur, t, ausgang="bestanden", gelesen=tests_liste.seitenstand(t)
        )
    _aelter(alt, dienst.STILL_STUNDEN + 1)
    neu = tests_liste.von_hand_melden(
        akteur, t, ausgang="bestanden", gelesen=tests_liste.seitenstand(t)
    )
    alt.refresh_from_db()
    t.refresh_from_db()
    assert neu.pk != alt.pk and alt.ausgang == Testlauf.LAEUFT
    assert neu.ausgang == Testlauf.BESTANDEN and t.zustand == Test.BESTANDEN


@pytest.mark.parametrize(
    ("art", "zustand", "meldung"),
    [
        (Test.AUTOMATISCH, Test.FAELLIG, "T-1 ist kein Test von Hand"),
        (Test.VON_HAND, Test.BESTANDEN, "T-1 ist nicht fällig"),
        (Test.VON_HAND, Test.FEHLGESCHLAGEN, "T-1 ist nicht fällig"),
        (Test.VON_HAND, Test.NICHT_MEHR_GEBRAUCHT, "T-1 ist nicht fällig"),
    ],
)
def test_von_hand_melden_nur_bei_faelligem_test_von_hand(akteur, projekt, art, zustand, meldung):
    t = _test(akteur, projekt, art=art, zustand=zustand)
    with pytest.raises(dienst.Konflikt, match=meldung):
        tests_liste.von_hand_melden(
            akteur, t, ausgang="bestanden", gelesen=tests_liste.seitenstand(t)
        )
    t.refresh_from_db()
    assert t.zustand == zustand and not t.laeufe.exists()


def test_zweiter_klick_meldet_nicht_noch_einmal(akteur, projekt):
    t = _von_hand(akteur, projekt)
    tests_liste.von_hand_melden(akteur, t, ausgang="bestanden", gelesen=tests_liste.seitenstand(t))
    with pytest.raises(dienst.Konflikt, match="T-1 ist nicht fällig"):
        tests_liste.von_hand_melden(
            akteur, t, ausgang="fehlgeschlagen", gelesen=tests_liste.seitenstand(t)
        )
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN and t.laeufe.count() == 1


def test_unbekannter_ausgang_laesst_keinen_begonnenen_lauf_zurueck(akteur, projekt):
    """Beginn und Ergebnis sind ein Schritt: scheitert das Ergebnis, gibt es auch keinen Beginn."""
    t = _von_hand(akteur, projekt)
    ereignisse = _ereignisse(t)
    for ausgang in ("", "vielleicht", None):
        with pytest.raises(dienst.DienstFehler, match="Der Ausgang fehlt oder ist unbekannt"):
            tests_liste.von_hand_melden(
                akteur, t, ausgang=ausgang, gelesen=tests_liste.seitenstand(t)
            )
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG and t.faellig_seit is not None
    assert not t.laeufe.exists() and _ereignisse(t) == ereignisse


def test_aenderung_waehrend_eines_laufs_steht_als_solche_da(akteur, projekt, bindung):
    """Kommt während eines Laufs eine Änderung, ist der Test erst nach dem Lauf wieder fällig."""
    t = _test(akteur, projekt, zustand=Test.BESTANDEN)
    assert _zeile(akteur, projekt, t)["aenderung"] is None
    lauf = tests_liste.lauf_beginnen(_chat(bindung, projekt), t)
    tests_liste.aendern(akteur, t, erwartete_revision=1, ausfuehrung="uv run pytest neu")
    t.refresh_from_db()
    z = _zeile(akteur, projekt, t)
    assert z["zustand"] == Test.LAEUFT
    assert z["aenderung"] == {
        "seit": t.faellig_seit,
        "grund": "Ausführung geändert",
        "erst_nach_lauf": True,
    }
    # Bleibt der Lauf ohne Ergebnis, gilt der Test für die Anzeige als fällig: ab der Änderung.
    _aelter(lauf, dienst.STILL_STUNDEN + 1)
    z = _zeile(akteur, projekt, t)
    assert z["zustand"] == Test.FAELLIG and z["aenderung"]["erst_nach_lauf"] is False


def test_veraltete_seite_wird_abgelehnt(akteur, projekt):
    """Wurden die Schritte inzwischen geändert, zählt ein Klick auf der alten Seite nicht."""
    t = _von_hand(akteur, projekt)
    alt = tests_liste.seitenstand(t)
    tests_liste.aendern(akteur, t, erwartete_revision=1, ausfuehrung="1. Ganz andere Schritte")
    t.refresh_from_db()
    assert tests_liste.seitenstand(t) != alt
    for gelesen in (alt, "", "abc", None):
        with pytest.raises(dienst.Konflikt, match="T-1: Die Seite ist veraltet"):
            tests_liste.von_hand_melden(akteur, t, ausgang="bestanden", gelesen=gelesen)
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG and not t.laeufe.exists()
    tests_liste.von_hand_melden(akteur, t, ausgang="bestanden", gelesen=tests_liste.seitenstand(t))
    t.refresh_from_db()
    assert t.zustand == Test.BESTANDEN


def test_alte_seite_zaehlt_nach_neuer_faelligkeit_nicht(akteur, projekt):
    """Zwei offene Fenster: Im einen ist gemeldet, danach wird der Test durch eine neue Änderung
    wieder fällig (die Revision bleibt dabei gleich). Der Klick im alten Fenster bezöge sich auf
    eine Prüfung vor dieser Änderung und zählt nicht."""
    t = _von_hand(akteur, projekt)
    altes_fenster = tests_liste.seitenstand(t)
    tests_liste.von_hand_melden(akteur, t, ausgang="bestanden", gelesen=altes_fenster)
    Test.objects.filter(pk=t.pk).update(
        zustand=Test.FAELLIG, faellig_seit=timezone.now(), faellig_grund="SYN-7 erledigt"
    )
    t.refresh_from_db()
    assert t.revision == 1 and tests_liste.zustand_jetzt(t) == Test.FAELLIG
    with pytest.raises(dienst.Konflikt, match="T-1: Die Seite ist veraltet"):
        tests_liste.von_hand_melden(akteur, t, ausgang="fehlgeschlagen", gelesen=altes_fenster)
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG and t.laeufe.count() == 1
    tests_liste.von_hand_melden(
        akteur, t, ausgang="fehlgeschlagen", gelesen=tests_liste.seitenstand(t)
    )
    t.refresh_from_db()
    assert t.zustand == Test.FEHLGESCHLAGEN and t.laeufe.count() == 2


def test_alte_seite_zaehlt_nach_einem_fremden_lauf_nicht(akteur, projekt, bindung):
    """Hat inzwischen jemand anders einen Lauf begonnen, der ohne Ergebnis blieb, zeigt die alte
    Seite nicht mehr den letzten Lauf."""
    t = _von_hand(akteur, projekt)
    alt = tests_liste.seitenstand(t)
    lauf = tests_liste.lauf_beginnen(_chat(bindung, projekt), t)
    _aelter(lauf, dienst.STILL_STUNDEN + 1)
    with pytest.raises(dienst.Konflikt, match="T-1: Die Seite ist veraltet"):
        tests_liste.von_hand_melden(akteur, t, ausgang="bestanden", gelesen=alt)
    assert t.laeufe.count() == 1


def test_alte_seite_zaehlt_nicht_wenn_der_alte_lauf_spaet_sein_ergebnis_bekam(
    akteur, projekt, bindung
):
    """Die Seite zeigt den Test als fällig, weil ein Lauf der KI ohne Ergebnis blieb. Meldet die KI
    ihn doch noch und macht eine neue Änderung den Test wieder fällig, bleiben Revision und
    letzter Lauf gleich; der Klick auf der alten Seite zählt trotzdem nicht."""
    chat = _chat(bindung, projekt)
    t = _von_hand(akteur, projekt)
    lauf = tests_liste.lauf_beginnen(chat, t)
    _aelter(lauf, dienst.STILL_STUNDEN + 1)
    alt = _zeile(akteur, projekt, t)["melden"]["stand"]
    tests_liste.lauf_ergebnis(chat, t, lauf=lauf, ausgang="bestanden", **ERGEBNIS)
    Test.objects.filter(pk=t.pk).update(
        zustand=Test.FAELLIG, faellig_seit=timezone.now(), faellig_grund="SYN-8 erledigt"
    )
    t.refresh_from_db()
    assert t.revision == 1 and tests_liste.letzter_lauf(t).pk == lauf.pk
    with pytest.raises(dienst.Konflikt, match="T-1: Die Seite ist veraltet"):
        tests_liste.von_hand_melden(akteur, t, ausgang="bestanden", gelesen=alt)
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG and t.laeufe.count() == 1
    neu = _zeile(akteur, projekt, t)["melden"]["stand"]
    assert neu == tests_liste.seitenstand(t) != alt
    tests_liste.von_hand_melden(akteur, t, ausgang="bestanden", gelesen=neu)
    assert t.laeufe.count() == 2


def test_stand_der_seite_gilt_auch_nach_mehreren_laeufen(akteur, projekt):
    """Nach mehreren Runden nennt die Zeile weiter den Stand, den das Melden erwartet: den des
    letzten Laufs, nicht den des ältesten angezeigten. Die Seite der Runde davor zählt nicht mehr,
    auch wenn beide Läufe gleich ausgingen (dann unterscheidet nur die Laufnummer)."""
    t = _von_hand(akteur, projekt)
    for runde in (1, 2, 3):
        stand = _zeile(akteur, projekt, t)["melden"]["stand"]
        assert stand == tests_liste.seitenstand(t)
        lauf = tests_liste.von_hand_melden(akteur, t, ausgang="bestanden", gelesen=stand)
        Test.objects.filter(pk=t.pk).update(
            zustand=Test.FAELLIG, faellig_seit=timezone.now(), faellig_grund=f"Runde {runde}"
        )
        t.refresh_from_db()
        with pytest.raises(dienst.Konflikt, match="T-1: Die Seite ist veraltet"):
            tests_liste.von_hand_melden(akteur, t, ausgang="bestanden", gelesen=stand)
        assert t.laeufe.count() == runde
    zeile = _zeile(akteur, projekt, t)
    assert t.laeufe.count() == 3 and zeile["letzter_lauf"]["lauf"] == lauf.pk
    assert zeile["melden"]["stand"] == tests_liste.seitenstand(t)


def test_von_hand_meldet_nur_der_owner(
    akteur, projekt, bindung, bindung_b, projekt_b, zweiter_mensch
):
    t = _von_hand(akteur, projekt)
    for wer, meldung in (
        (dienst.Akteur.aus_benutzer(zweiter_mensch), "darf nur der Owner"),
        (_chat(bindung, projekt), "Von Hand meldet ein Mensch"),
        (_chat(bindung_b, projekt_b), "Nicht gefunden"),
    ):
        with pytest.raises(dienst.KeinZugriff, match=meldung):
            tests_liste.von_hand_melden(
                wer, t, ausgang="bestanden", gelesen=tests_liste.seitenstand(t)
            )
    t.refresh_from_db()
    assert t.zustand == Test.FAELLIG and not t.laeufe.exists()


# --- Seite: der Kasten im Überblick ------------------------------------------------------------


def test_kasten_ohne_tests_erklaert_sich(owner_client, projekt):
    kasten = _kasten(owner_client, projekt)
    assert ">Tests</h2>" in kasten
    assert "Noch keine Tests." in kasten and "legt die KI ihn hier zuerst an" in kasten
    assert "<details" not in kasten and "<form" not in kasten


def test_kasten_steht_zwischen_version_und_meilensteinen(owner_client, akteur, projekt):
    _test(akteur, projekt)
    html = owner_client.get(_ueberblick(projekt)).content.decode()
    rechts = html.split('class="spalte-rechts"')[1]
    stellen = [rechts.index(f'id="{i}"') for i in ("version", "tests", "meilensteine")]
    assert stellen == sorted(stellen)
    assert 'id="tests"' not in html.split('class="spalte-rechts"')[0]


def test_zeile_zeigt_name_gehoert_zu_zustand_als_wort_und_letzten_lauf(
    owner_client, akteur, projekt, bindung
):
    t = _test(akteur, projekt, module=["kern"], beschreibung="Von Eingabe bis Druck.")
    lauf = _gelaufen(_chat(bindung, projekt), t)
    kasten = _kasten(owner_client, projekt)
    kopf = kasten.split("<summary")[1].split("</summary>")[0]
    assert '<span class="nr">T-1</span>' in kopf and "Durchgang Rechnung" in kopf
    assert '<span class="status test-bestanden">bestanden</span>' in kopf
    assert "Gehört zu: Modul Kern" in kopf
    assert f"Lauf {lauf.pk}: bestanden am {_tag(lauf.beendet_am)}, Stand abc1234" in kopf
    # Aufgeklappt: Beschreibung, Ausführung und die letzten Läufe.
    inhalt = kasten.split("</summary>")[1].split("</details>")[0]
    assert "Von Eingabe bis Druck." in inhalt and "uv run pytest tests/durchgang" in inhalt
    assert "Letzte Läufe" in inhalt and f"Lauf {lauf.pk}" in inhalt and "Chat A" in inhalt
    assert "automatisch" in inhalt
    assert "1 bestanden" in kasten.split("<ul")[0]


@pytest.mark.parametrize(
    ("zustand", "wort"),
    [
        (Test.FAELLIG, "fällig"),
        (Test.FEHLGESCHLAGEN, "fehlgeschlagen"),
        (Test.LAEUFT, "läuft"),
        (Test.BESTANDEN, "bestanden"),
        (Test.NEU, "neu"),
    ],
)
def test_zustand_steht_als_wort_da(owner_client, akteur, projekt, zustand, wort):
    _test(akteur, projekt, zustand=zustand)
    assert f'<span class="status test-{zustand}">{wort}</span>' in _kasten(owner_client, projekt)


def test_zeile_ohne_lauf_laufend_und_ohne_ergebnis(owner_client, akteur, projekt, bindung):
    t = _test(akteur, projekt)
    kasten = _kasten(owner_client, projekt)
    assert "noch nie gelaufen" in kasten and "fällig seit" in kasten
    assert "neu angelegt" in kasten
    lauf = tests_liste.lauf_beginnen(_chat(bindung, projekt), t)
    kasten = _kasten(owner_client, projekt)
    assert f"Lauf {lauf.pk} läuft seit {_tag(lauf.begonnen_am)}" in kasten
    assert '<span class="status test-laeuft">läuft</span>' in kasten
    _aelter(lauf, dienst.STILL_STUNDEN + 1)
    lauf.refresh_from_db()
    kasten = _kasten(owner_client, projekt)
    assert f"Lauf {lauf.pk} begonnen am {_tag(lauf.begonnen_am)}, ohne Ergebnis" in kasten
    assert '<span class="status test-faellig">fällig</span>' in kasten


def _aufgeklappt(kasten: str) -> str:
    """Der aufklappbare Teil des ersten Tests, ohne seine Zeile."""
    return kasten.split("</summary>")[1].split("</details>")[0]


def test_aufgeklappt_steht_seit_wann_und_wodurch_der_test_faellig_ist(
    owner_client, akteur, projekt, bindung
):
    t = _test(akteur, projekt)
    inhalt = _aufgeklappt(_kasten(owner_client, projekt))
    assert f"<dt>Fällig seit</dt><dd>{_tag(t.faellig_seit)}: neu angelegt</dd>" in inhalt
    assert "Neue Änderung" not in inhalt and "danach wieder fällig" not in inhalt
    # Bestanden: weder das eine noch das andere.
    _gelaufen(_chat(bindung, projekt), t)
    kasten = _kasten(owner_client, projekt)
    assert "Fällig seit" not in kasten and "fällig seit" not in kasten
    assert "Neue Änderung" not in kasten
    # Änderung während eines Laufs: der Test läuft und ist erst danach wieder fällig.
    tests_liste.lauf_beginnen(_chat(bindung, projekt), t)
    tests_liste.aendern(akteur, t, erwartete_revision=1, ausfuehrung="uv run pytest neu")
    t.refresh_from_db()
    kasten = _kasten(owner_client, projekt)
    assert (
        f"<dt>Neue Änderung</dt><dd>{_tag(t.faellig_seit)}: Ausführung geändert "
        "(danach wieder fällig)</dd>"
    ) in _aufgeklappt(kasten)
    assert "Fällig seit" not in kasten and "fällig seit" not in kasten
    assert '<span class="status test-laeuft">läuft</span>' in kasten


@pytest.mark.parametrize(
    ("laeufe", "satz"),
    [(5, None), (6, "und 1 älterer Lauf"), (8, "und 3 ältere Läufe")],
)
def test_aeltere_laeufe_werden_gezaehlt(owner_client, akteur, projekt, bindung, laeufe, satz):
    t = _test(akteur, projekt)
    for i in range(laeufe):
        _gelaufen(_chat(bindung, projekt), t, stand=f"stand{i}")
    inhalt = _aufgeklappt(_kasten(owner_client, projekt))
    assert inhalt.count("gemeldet von Chat A") == 5
    if satz is None:
        assert "älter" not in inhalt
    else:
        assert f">{satz}</p>" in inhalt


def test_knoepfe_stehen_nur_beim_faelligen_test_von_hand(owner_client, akteur, projekt):
    hand = _von_hand(akteur, projekt)
    _von_hand(akteur, projekt, name="Hand, schon bestanden", zustand=Test.BESTANDEN)
    _test(akteur, projekt, name="Automatisch fällig")
    _test(akteur, projekt, name="Automatisch kaputt", zustand=Test.FEHLGESCHLAGEN)
    kasten = _kasten(owner_client, projekt)
    assert kasten.count("/von-hand/") == 1
    form = kasten.split(f'action="{_melden_url(projekt, hand)}"')[1].split("</form>")[0]
    assert "csrfmiddlewaretoken" in form
    stand = tests_liste.seitenstand(hand)
    assert f'<input type="hidden" name="stand" value="{stand}">' in form
    assert '<button type="submit" name="ausgang" value="bestanden"' in form
    assert '<button type="submit" name="ausgang" value="fehlgeschlagen"' in form
    assert ">bestanden</button>" in form and ">nicht bestanden</button>" in form
    assert "disabled" not in form
    # Die Knöpfe stehen in der Zeile, nicht im aufklappbaren Teil: ein Klick genügt.
    assert all("/von-hand/" not in d.split("</details>")[0] for d in kasten.split("<details")[1:])
    assert "1. Rechnung öffnen" in kasten


def test_klick_auf_bestanden_meldet_den_lauf_mit_nummer(owner_client, akteur, projekt):
    t = _von_hand(akteur, projekt)
    antwort = owner_client.post(
        _melden_url(projekt, t),
        {"ausgang": "bestanden", "stand": tests_liste.seitenstand(t)},
        follow=True,
    )
    assert antwort.redirect_chain == [(_ueberblick(projekt) + "#tests", 302)]
    t.refresh_from_db()
    (lauf,) = t.laeufe.all()
    assert t.zustand == Test.BESTANDEN and lauf.ausgang == Testlauf.BESTANDEN
    html = antwort.content.decode()
    assert f"T-1: Lauf {lauf.pk} ist als bestanden gemeldet." in html
    kasten = html.split('id="tests"')[1].split("</section>")[0]
    assert "/von-hand/" not in kasten
    assert f"Lauf {lauf.pk}: bestanden am {_tag(lauf.beendet_am)}, von Hand" in kasten


def test_klick_auf_nicht_bestanden_meldet_fehlgeschlagen(owner_client, akteur, projekt):
    t = _von_hand(akteur, projekt)
    antwort = owner_client.post(
        _melden_url(projekt, t),
        {"ausgang": "fehlgeschlagen", "stand": tests_liste.seitenstand(t)},
        follow=True,
    )
    t.refresh_from_db()
    (lauf,) = t.laeufe.all()
    assert t.zustand == Test.FEHLGESCHLAGEN and lauf.ausgang == Testlauf.FEHLGESCHLAGEN
    html = antwort.content.decode()
    assert f"T-1: Lauf {lauf.pk} ist als fehlgeschlagen gemeldet." in html
    assert '<span class="status test-fehlgeschlagen">fehlgeschlagen</span>' in html


def test_abgelehnte_meldung_sagt_warum_und_aendert_nichts(owner_client, akteur, projekt):
    automatisch = _test(akteur, projekt)  # hat keine Knöpfe
    hand = _von_hand(akteur, projekt)
    stand = tests_liste.seitenstand(hand)
    for test, daten, meldung in (
        (automatisch, {"ausgang": "bestanden", "stand": "1-0"}, "T-1 ist kein Test von Hand"),
        (hand, {"ausgang": "bestanden"}, "T-2: Die Seite ist veraltet"),
        (hand, {"ausgang": "bestanden", "stand": "9-9"}, "T-2: Die Seite ist veraltet"),
        (hand, {"stand": stand}, "Der Ausgang fehlt oder ist unbekannt"),
        (hand, {"ausgang": "vielleicht", "stand": stand}, "Der Ausgang fehlt oder ist unbekannt"),
    ):
        antwort = owner_client.post(_melden_url(projekt, test), daten, follow=True)
        assert antwort.redirect_chain == [(_ueberblick(projekt) + "#tests", 302)]
        assert meldung in antwort.content.decode(), meldung
    assert not Testlauf.objects.exists()


def test_melden_nur_per_post_angemeldet_und_im_eigenen_projekt(
    client, owner_client, akteur, projekt, projekt_b
):
    t = _von_hand(akteur, projekt)
    assert owner_client.get(_melden_url(projekt, t)).status_code == 405
    daten = {"ausgang": "bestanden", "stand": tests_liste.seitenstand(t)}
    assert owner_client.post(_melden_url(projekt_b, t), daten).status_code == 404
    unbekannt = reverse("test_von_hand", kwargs={"kennung": projekt.kennung, "nummer": 99})
    assert owner_client.post(unbekannt, daten).status_code == 404
    owner_client.logout()
    antwort = client.post(_melden_url(projekt, t), daten)
    assert antwort.status_code == 302 and "/anmelden" in antwort["Location"]
    assert not Testlauf.objects.exists()


def test_wer_nicht_melden_darf_sieht_abgeschaltete_knoepfe_mit_grund(
    client, akteur, projekt, zweiter_mensch
):
    t = _von_hand(akteur, projekt)
    client.force_login(zweiter_mensch)
    kasten = _kasten(client, projekt)
    form = kasten.split("<form")[1].split("</form>")[0]
    assert form.count("disabled") == 2 and "Testläufe melden darf nur der Owner." in kasten
    antwort = client.post(
        _melden_url(projekt, t),
        {"ausgang": "bestanden", "stand": tests_liste.seitenstand(t)},
        follow=True,
    )
    assert "Testläufe melden darf nur der Owner." in antwort.content.decode()
    assert not Testlauf.objects.exists()


def test_nicht_mehr_gebraucht_steht_eingeklappt_darunter(owner_client, akteur, projekt, bindung):
    bleibt = _test(akteur, projekt, name="Bleibt")
    weg = _test(
        akteur, projekt, name="Alter Durchgang", beschreibung="War für Modul X.", module=["kern"]
    )
    lauf = _gelaufen(_chat(bindung, projekt), weg)
    tests_liste.nicht_mehr_gebraucht(akteur, weg, erwartete_revision=1, grund="Modul X entfällt")
    kasten = _kasten(owner_client, projekt)
    oben, unten = kasten.split('<details class="tests-archiv">')
    assert bleibt.name in oben and weg.name not in oben
    assert "<details open" not in kasten
    assert "<summary>Nicht mehr gebraucht (1)</summary>" in unten
    # Alles zu einem solchen Test steht ohne weiteren Klick da: kein Aufklappen im Aufgeklappten.
    assert "<details" not in unten
    for text in (
        "Alter Durchgang",
        "nicht mehr gebraucht",
        "Modul X entfällt",
        "War für Modul X.",
        "<dt>Gehört zu</dt><dd>Modul Kern</dd>",
        "<dt>Art</dt><dd>automatisch</dd>",
        "uv run pytest tests/durchgang",
        f"Lauf {lauf.pk}",
    ):
        assert text in unten, text
    assert "<form" not in unten


def test_nur_nicht_mehr_gebrauchte_tests(owner_client, akteur, projekt):
    weg = _test(akteur, projekt)
    tests_liste.nicht_mehr_gebraucht(akteur, weg, erwartete_revision=1, grund="überholt")
    kasten = _kasten(owner_client, projekt)
    assert "Kein Test in Betrieb." in kasten and "Nicht mehr gebraucht (1)" in kasten


def test_nutzertexte_werden_nicht_als_html_ausgegeben(owner_client, akteur, projekt):
    _von_hand(
        akteur,
        projekt,
        name="<b>fett</b>",
        beschreibung="<script>alert(1)</script>",
        ausfuehrung="<img src=x>",
    )
    kasten = _kasten(owner_client, projekt)
    assert "<b>fett</b>" not in kasten and "&lt;b&gt;fett&lt;/b&gt;" in kasten
    assert "<script>" not in kasten and "<img" not in kasten


def test_ueberblick_bleibt_ohne_javascript_bedienbar(owner_client, akteur, projekt):
    _von_hand(akteur, projekt)
    kasten = _kasten(owner_client, projekt)
    assert "<script" not in kasten and "onclick" not in kasten
