"""Testliste auf der Auftragstafel und unter „Wartet auf dich“ (KIPM-56).

Die Sonderspalte „Tests“ steht zwischen „In Arbeit“ und „Blockiert“ und zeigt nur, was
Aufmerksamkeit braucht: fehlgeschlagen, fällig, läuft. Fehlgeschlagene Tests und fällige Tests von
Hand stehen zusätzlich unter „Wartet auf dich“. Die Auswahl steht in ``steuerung/tests_liste.py``
(``fuer_tafel``, ``wartet_auf_dich``); ``akte.wartet_liste`` und damit der Sitzungsstart der Chats
bleiben, wie sie sind.
"""

import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from steuerung import akte, dienst, tests_liste
from steuerung.models import Auftrag, Ereignis, Test, Testlauf
from tests.conftest import am_pc, arbeitspaket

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


def _chat(bindung, projekt) -> dienst.Akteur:
    return dienst.Akteur.aus_bindung(bindung, projekt=projekt)


def _gelaufen(chat, t, ausgang=Testlauf.BESTANDEN) -> Testlauf:
    lauf = tests_liste.lauf_beginnen(chat, t)
    return tests_liste.lauf_ergebnis(chat, t, lauf=lauf, ausgang=ausgang, **ERGEBNIS)


def _aelter(lauf: Testlauf, stunden: float) -> None:
    Testlauf.objects.filter(pk=lauf.pk).update(
        begonnen_am=timezone.now() - timedelta(hours=stunden)
    )


@pytest.fixture
def liste(akteur, projekt, bindung) -> dict:
    """Je Zustand ein Test: T-1 bestanden, T-2 fehlgeschlagen, T-3 fällig (automatisch), T-4 läuft,
    T-5 fällig von Hand, T-6 nicht mehr gebraucht, T-7 neu."""
    chat = _chat(bindung, projekt)
    gut = _test(akteur, projekt, "Guter Durchgang")
    _gelaufen(chat, gut)
    kaputt = _test(akteur, projekt, "Kaputter Durchgang", module=["kern"])
    lauf_kaputt = _gelaufen(chat, kaputt, Testlauf.FEHLGESCHLAGEN)
    faellig = _test(akteur, projekt, "Fälliger Durchgang")
    laeuft = _test(akteur, projekt, "Laufender Durchgang")
    lauf_laeuft = tests_liste.lauf_beginnen(chat, laeuft)
    hand = _von_hand(akteur, projekt)
    alt = _test(akteur, projekt, "Alter Export")
    tests_liste.nicht_mehr_gebraucht(akteur, alt, erwartete_revision=1, grund="Export entfernt")
    neu = _test(akteur, projekt, "Neuer Durchgang", zustand=Test.NEU)
    return {
        "gut": gut,
        "kaputt": kaputt,
        "lauf_kaputt": lauf_kaputt,
        "faellig": faellig,
        "laeuft": laeuft,
        "lauf_laeuft": lauf_laeuft,
        "hand": hand,
        "alt": alt,
        "neu": neu,
        "chat": chat,
    }


def _tafel(projekt, zusatz="") -> str:
    return reverse("projekt_auftraege", kwargs={"kennung": projekt.kennung}) + zusatz


def _ueberblick(projekt) -> str:
    return reverse("projekt_detail", kwargs={"kennung": projekt.kennung})


def _html(client, url) -> str:
    antwort = client.get(url)
    assert antwort.status_code == 200
    return antwort.content.decode("utf-8")


def _spalte(html: str, name: str) -> str:
    return html.split(f'id="spalte-{name}"')[1].split("</section>")[0]


def _ohne_token(html: str) -> str:
    """Das Formular-Token wechselt mit jedem Abruf; für einen Vergleich zählt es nicht."""
    return re.sub(r'(name="csrfmiddlewaretoken" value=")[^"]+', r"", html)


def _wartet(html: str) -> str:
    return html.split('id="wartet"')[1].split("</section>")[0]


# --- Dienst: die Spalte --------------------------------------------------------------------------


def test_tafel_zeigt_genau_fehlgeschlagen_faellig_und_laeuft(projekt, liste):
    """Dringendes zuerst (fehlgeschlagen, fällig, läuft), darin nach Nummer; bestandene, neue und
    nicht mehr gebrauchte Tests stehen nicht in der Spalte."""
    karten = tests_liste.fuer_tafel(projekt)
    assert [(k["kennung"], k["zustand"]) for k in karten] == [
        ("T-2", Test.FEHLGESCHLAGEN),
        ("T-3", Test.FAELLIG),
        ("T-5", Test.FAELLIG),
        ("T-4", Test.LAEUFT),
    ]


def test_tafel_ohne_testliste_hat_keine_spalte(akteur, projekt, bindung):
    """``None`` heißt: keine Testliste, die Spalte entfällt. Mit Testliste, aber ohne Auffälliges
    ist die Spalte leer; ein nicht mehr gebrauchter Test allein ist keine Testliste."""
    assert tests_liste.fuer_tafel(projekt) is None
    alt = _test(akteur, projekt, "Alter Export")
    tests_liste.nicht_mehr_gebraucht(akteur, alt, erwartete_revision=1, grund="Export entfernt")
    assert tests_liste.fuer_tafel(projekt) is None
    _gelaufen(_chat(bindung, projekt), _test(akteur, projekt))
    assert tests_liste.fuer_tafel(projekt) == []


def test_karte_nennt_name_zustand_als_wort_art_und_letzten_lauf(projekt, liste):
    kaputt, _, hand, laeuft = tests_liste.fuer_tafel(projekt)
    assert kaputt["nummer"] == 2 and kaputt["name"] == "Kaputter Durchgang"
    assert kaputt["zustand_wort"] == "fehlgeschlagen" and kaputt["von_hand"] is False
    assert kaputt["gehoert_zu"] == ["Modul Kern"]
    assert kaputt["letzter_lauf"]["lauf"] == liste["lauf_kaputt"].pk
    assert kaputt["letzter_lauf"]["ausgang"] == Testlauf.FEHLGESCHLAGEN
    assert kaputt["letzter_lauf"]["stand"] == "abc1234"
    assert hand["zustand_wort"] == "fällig" and hand["von_hand"] is True
    assert hand["letzter_lauf"] is None and hand["gehoert_zu"] == ["ganzes Projekt"]
    assert laeuft["zustand_wort"] == "läuft"
    assert laeuft["letzter_lauf"]["lauf"] == liste["lauf_laeuft"].pk


def test_tafel_zeigt_den_zustand_fuer_die_anzeige(projekt, liste):
    """Ein Lauf, der vier Stunden ohne Ergebnis blieb, steht als fällig da (``zustand_jetzt``),
    gespeichert bleibt „läuft“."""
    _aelter(liste["lauf_laeuft"], dienst.STILL_STUNDEN + 1)
    karte = next(k for k in tests_liste.fuer_tafel(projekt) if k["kennung"] == "T-4")
    assert karte["zustand"] == Test.FAELLIG and karte["zustand_wort"] == "fällig"
    assert karte["letzter_lauf"]["ohne_ergebnis"] is True
    liste["laeuft"].refresh_from_db()
    assert liste["laeuft"].zustand == Test.LAEUFT
    assert [k["kennung"] for k in tests_liste.fuer_tafel(projekt)] == ["T-2", "T-3", "T-4", "T-5"]


def test_tafel_mit_modulauswahl(akteur, projekt, liste):
    """Wie bei den Aufträgen: Ein Modul umfasst seine Untermodule, „ohne“ heißt nur, was für das
    ganze Projekt gilt. Das Modul eines Arbeitsorts zählt mit."""
    kern = projekt.module.get(kennung="kern")
    unter = dienst.modul_anlegen(
        akteur, projekt, kennung="kernunter", name="Kernunter", eltern=kern
    )
    web = dienst.modul_anlegen(akteur, projekt, kennung="web", name="Web")
    dienst.arbeitsort_anlegen(akteur, projekt, kennung="webrepo", name="Web-Repository", modul=web)
    tief = _test(akteur, projekt, "Tiefer Durchgang", module=["kernunter"])
    am_ort = _test(akteur, projekt, "Durchgang am Ort", arbeitsorte=["webrepo"])
    # Der Arbeitsort „repo“ hat kein Modul: Er macht einen Test mit Modul nicht projektweit, und
    # ein Test nur an diesem Ort gehört zu keinem Modul.
    gemischt = _test(akteur, projekt, "Gemischt", module=["kern"], arbeitsorte=["repo"])
    nur_ort = _test(akteur, projekt, "Nur am Ort", arbeitsorte=["repo"])

    def kennungen(**wahl):
        return [k["kennung"] for k in tests_liste.fuer_tafel(projekt, **wahl)]

    assert kennungen(modul=kern) == ["T-2", tief.kennung, gemischt.kennung]
    assert kennungen(modul=unter) == [tief.kennung]
    assert kennungen(modul=web) == [am_ort.kennung]
    assert kennungen(ohne_modul=True) == ["T-3", "T-5", nur_ort.kennung, "T-4"]
    alle = ["T-3", "T-5", tief.kennung, am_ort.kennung, gemischt.kennung, nur_ort.kennung]
    assert kennungen() == ["T-2", *alle, "T-4"]


def test_tafel_und_wartet_lesen_ohne_zu_schreiben(projekt, liste):
    _aelter(liste["lauf_laeuft"], dienst.STILL_STUNDEN + 1)
    vorher = (Ereignis.objects.count(), Testlauf.objects.count())
    stand = list(Test.objects.order_by("pk").values_list("zustand", "revision", "faellig_seit"))
    tests_liste.fuer_tafel(projekt)
    tests_liste.wartet_auf_dich(projekt)
    assert (Ereignis.objects.count(), Testlauf.objects.count()) == vorher
    assert (
        list(Test.objects.order_by("pk").values_list("zustand", "revision", "faellig_seit"))
        == stand
    )


# --- Dienst: „Wartet auf dich“ -------------------------------------------------------------------


def test_wartet_nennt_fehlgeschlagene_tests_und_faellige_von_hand(projekt, liste):
    """Nicht dabei: ein fälliger automatischer Test (den führt die KI aus), ein laufender, ein
    bestandener, ein neuer und ein nicht mehr gebrauchter."""
    wartet = tests_liste.wartet_auf_dich(projekt)
    assert [(w["kennung"], w["zustand"], w["von_hand"]) for w in wartet] == [
        ("T-2", Test.FEHLGESCHLAGEN, False),
        ("T-5", Test.FAELLIG, True),
    ]
    assert wartet[0]["letzter_lauf"]["lauf"] == liste["lauf_kaputt"].pk
    assert wartet[0]["seit"] == liste["lauf_kaputt"].beendet_am
    liste["hand"].refresh_from_db()
    assert wartet[1]["seit"] == liste["hand"].faellig_seit and wartet[1]["letzter_lauf"] is None


def test_wartet_nennt_auch_den_von_hand_fehlgeschlagenen_test(akteur, projekt, liste):
    hand = liste["hand"]
    lauf = tests_liste.von_hand_melden(
        akteur, hand, ausgang="fehlgeschlagen", gelesen=tests_liste.seitenstand(hand)
    )
    wartet = tests_liste.wartet_auf_dich(projekt)
    assert [(w["kennung"], w["zustand"]) for w in wartet] == [
        ("T-2", Test.FEHLGESCHLAGEN),
        ("T-5", Test.FEHLGESCHLAGEN),
    ]
    assert wartet[1]["letzter_lauf"]["lauf"] == lauf.pk


def test_wartet_nennt_den_test_von_hand_dessen_lauf_liegenblieb(akteur, projekt, bindung):
    """Ein Test von Hand, dessen Lauf vier Stunden ohne Ergebnis blieb, gilt wieder als fällig
    und wartet damit auf Fred; ``seit`` ist dann der Beginn dieses Laufs."""
    hand = _von_hand(akteur, projekt)
    lauf = tests_liste.lauf_beginnen(_chat(bindung, projekt), hand)
    assert tests_liste.wartet_auf_dich(projekt) == []
    _aelter(lauf, dienst.STILL_STUNDEN + 1)
    lauf.refresh_from_db()
    (w,) = tests_liste.wartet_auf_dich(projekt)
    assert (w["kennung"], w["zustand"], w["seit"]) == ("T-1", Test.FAELLIG, lauf.begonnen_am)


def test_bestandener_test_wartet_nicht_mehr(akteur, projekt, liste):
    hand = liste["hand"]
    tests_liste.von_hand_melden(
        akteur, hand, ausgang="bestanden", gelesen=tests_liste.seitenstand(hand)
    )
    assert [w["kennung"] for w in tests_liste.wartet_auf_dich(projekt)] == ["T-2"]


def test_sitzungsstart_und_wartet_liste_der_chats_bleiben_unveraendert(projekt, liste):
    """``akte.wartet_liste`` speist den Sitzungsstart der Chats: Tests stehen dort nicht (dafür
    gibt es das Feld ``tests``), sonst änderte sich der Vertrag."""
    assert akte.wartet_liste(projekt) == []
    assert all(isinstance(x, Auftrag) for x in dienst.wartet_auf_dich(projekt))
    start = tests_liste.fuer_sitzungsstart(projekt)
    assert [t["kennung"] for t in start["liste"]] == ["T-2", "T-3", "T-5"]


# --- Seite: die Tafel ----------------------------------------------------------------------------


def test_projekt_ohne_testliste_hat_die_sechs_spalten_wie_bisher(owner_client, projekt):
    html = _html(owner_client, _tafel(projekt))
    assert 'id="spalte-tests"' not in html and html.count('class="spaltenkarten"') == 6


def test_spalte_tests_steht_zwischen_in_arbeit_und_blockiert(
    owner_client, akteur, projekt, bindung
):
    """Hat das Projekt eine Testliste, steht die Spalte da, auch wenn nichts ansteht."""
    _gelaufen(_chat(bindung, projekt), _test(akteur, projekt))
    html = _html(owner_client, _tafel(projekt))
    namen = ("issues", "entwurf", "freigegeben", "arbeit", "tests", "blockiert", "erledigt")
    stellen = [html.index(f'id="spalte-{n}"') for n in namen]
    assert stellen == sorted(stellen)
    spalte = _spalte(html, "tests")
    assert spalte.startswith('>Tests <span class="anzahl">0</span>') and "leer" in spalte
    assert "ist-leer" in html.split('id="spalte-tests"')[0].rsplit("<section", 1)[1]


def test_spalte_zeigt_die_karten_mit_zustand_als_wort_und_laufnummer(owner_client, projekt, liste):
    html = _html(owner_client, _tafel(projekt))
    spalte = _spalte(html, "tests")
    assert '<span class="anzahl">4</span>' in spalte
    for name in ("Kaputter Durchgang", "Fälliger Durchgang", "Laufender Durchgang"):
        assert name in spalte
    assert "Rechnung am Bildschirm prüfen" in spalte
    for name in ("Guter Durchgang", "Alter Export", "Neuer Durchgang"):
        assert name not in html
    stellen = [spalte.index(f">T-{n}</span>") for n in (2, 3, 5, 4)]
    assert stellen == sorted(stellen)
    assert '<span class="status test-fehlgeschlagen">fehlgeschlagen</span>' in spalte
    assert spalte.count('<span class="status test-faellig">fällig</span>') == 2
    assert '<span class="status test-laeuft">läuft</span>' in spalte
    assert f"Lauf {liste['lauf_kaputt'].pk}: fehlgeschlagen am " in spalte and "abc1234" in spalte
    assert f"Lauf {liste['lauf_laeuft'].pk} läuft seit " in spalte
    assert spalte.count("noch nie gelaufen") == 2
    assert "von Hand" in spalte.split(">T-5</span>")[1].split("</article>")[0]
    assert "von Hand" not in spalte.split(">T-3</span>")[1].split("</article>")[0]
    assert "Modul Kern" in spalte.split(">T-2</span>")[1].split("</article>")[0]


def test_karte_fuehrt_zum_test_im_ueberblick(owner_client, projekt, liste):
    spalte = _spalte(_html(owner_client, _tafel(projekt)), "tests")
    for nummer in (2, 3, 4, 5):
        assert f'href="{_ueberblick(projekt)}#test-{nummer}"' in spalte
    ziel = _html(owner_client, _ueberblick(projekt))
    for nummer in (2, 3, 4, 5):
        assert f'id="test-{nummer}"' in ziel


def test_testkarten_sind_keine_auftragskarten(owner_client, projekt, liste):
    """Kein Auswahlfeld zum Verschieben, kein Hauptknopf, kein Formular: Zu tun ist auf der Tafel
    nichts; gemeldet wird im Überblick."""
    spalte = _spalte(_html(owner_client, _tafel(projekt)), "tests")
    assert 'name="auftrag"' not in spalte and "<form" not in spalte and "<button" not in spalte
    assert "auftrag_detail" not in spalte and "/auftrag/" not in spalte


def test_zaehlzeile_nennt_die_tests(owner_client, projekt, liste):
    html = _html(owner_client, _tafel(projekt))
    leiste = html.split('class="zaehlleiste')[1].split("</nav>")[0]
    assert (
        '<a class="knoten knoten-tests" href="#spalte-tests"><span class="punkt">4</span> '
        '<span class="knotentitel">Tests</span></a>' in leiste
    )


def test_zaehlzeile_ohne_auffaellige_tests_nennt_sie_nicht(owner_client, akteur, projekt, bindung):
    _gelaufen(_chat(bindung, projekt), _test(akteur, projekt))
    arbeitspaket(akteur, projekt)
    html = _html(owner_client, _tafel(projekt))
    assert 'href="#spalte-entwurf"' in html and 'href="#spalte-tests"' not in html


def test_auftragsspalten_zeigen_dieselben_auftraege_wie_vorher(
    owner_client, akteur, projekt, bindung
):
    """Die Spalte kommt dazu, sonst ändert sich nichts: Die Auftragsspalten sind Zeichen für
    Zeichen gleich, ob das Projekt Tests hat oder nicht."""
    arbeitspaket(akteur, projekt, titel="Erster Auftrag")
    frei = arbeitspaket(akteur, projekt, titel="Zweiter Auftrag", umfang="src/zwei/**")
    dienst.auftrag_freigeben(akteur, frei)
    issue = arbeitspaket(akteur, projekt, titel="Ein Absturz", umfang="src/drei/**")
    Auftrag.objects.filter(pk=issue.pk).update(typ=Auftrag.TYP_ISSUE)
    namen = ("issues", "entwurf", "freigegeben", "arbeit", "blockiert", "erledigt")
    vorher = _ohne_token(_html(owner_client, _tafel(projekt)))
    kaputt = _test(akteur, projekt, "Kaputter Durchgang")
    _gelaufen(_chat(bindung, projekt), kaputt, Testlauf.FEHLGESCHLAGEN)
    _von_hand(akteur, projekt)
    nachher = _ohne_token(_html(owner_client, _tafel(projekt)))
    for name in namen:
        assert _spalte(nachher, name) == _spalte(vorher, name), name
    assert "Erster Auftrag" in _spalte(nachher, "entwurf")
    assert "Zweiter Auftrag" in _spalte(nachher, "freigegeben")
    assert "Ein Absturz" in _spalte(nachher, "issues")
    for titel in ("Erster Auftrag", "Zweiter Auftrag", "Ein Absturz"):
        assert titel not in _spalte(nachher, "tests")


def test_tafel_mit_modulauswahl_zeigt_nur_dessen_tests(owner_client, projekt, liste):
    spalte = _spalte(_html(owner_client, _tafel(projekt, "?modul=kern")), "tests")
    assert "Kaputter Durchgang" in spalte and '<span class="anzahl">1</span>' in spalte
    assert "Fälliger Durchgang" not in spalte
    ohne = _spalte(_html(owner_client, _tafel(projekt, "?modul=ohne")), "tests")
    assert "Kaputter Durchgang" not in ohne and '<span class="anzahl">3</span>' in ohne


def test_filter_nach_art_blendet_die_spalte_tests_aus(owner_client, projekt, liste):
    """„Aufträge“ oder „Issues“ heißt: nur diese Art. Tests sind keines von beiden; die Spalte
    und ihr Eintrag in der Zählzeile entfallen, bis wieder „Alles“ gewählt ist."""
    for art in ("auftrag", "issue"):
        html = _html(owner_client, _tafel(projekt, f"?art={art}"))
        assert 'id="spalte-arbeit"' in html, art
        assert 'id="spalte-tests"' not in html and "knoten-tests" not in html, art
        assert "Kaputter Durchgang" not in html, art
    for zusatz in ("", "?art=", "?art=unbekannt"):
        assert 'id="spalte-tests"' in _html(owner_client, _tafel(projekt, zusatz)), zusatz


def test_tafel_ueber_alle_projekte_hat_keine_spalte_tests(owner_client, projekt, liste):
    html = _html(owner_client, reverse("alle_auftraege"))
    assert 'id="spalte-arbeit"' in html and 'id="spalte-tests"' not in html
    assert "Kaputter Durchgang" not in html


def test_listenansicht_bleibt_ohne_tests(owner_client, akteur, projekt, liste):
    arbeitspaket(akteur, projekt, titel="Erster Auftrag")
    html = _html(owner_client, _tafel(projekt, "?ansicht=liste"))
    assert "Erster Auftrag" in html and "Kaputter Durchgang" not in html


def test_tafel_gibt_nutzertexte_nicht_als_html_aus(owner_client, akteur, projekt):
    _test(akteur, projekt, "<b>Fett</b> & <script>x()</script>")
    spalte = _spalte(_html(owner_client, _tafel(projekt)), "tests")
    assert "&lt;b&gt;Fett&lt;/b&gt; &amp; &lt;script&gt;" in spalte
    assert "<b>Fett" not in spalte and "<script" not in spalte


def test_tafel_braucht_eine_anmeldung(client, projekt):
    assert client.get(_tafel(projekt)).status_code == 302


# --- Seite: „Wartet auf dich“ im Überblick -------------------------------------------------------


def test_wartet_auf_dich_zeigt_fehlgeschlagen_und_faellig_von_hand(owner_client, projekt, liste):
    html = _html(owner_client, _ueberblick(projekt))
    wartet = _wartet(html)
    assert '<span class="zahl">2</span>' in wartet
    assert "<b>2</b><span>wartet auf dich</span>" in html
    assert wartet.count('<li class="eintrag ') == 2
    kaputt, hand = wartet.split('<li class="eintrag ')[1:]
    assert '<span class="eintragart">Test fehlgeschlagen</span>' in kaputt
    assert f'<a href="{_ueberblick(projekt)}#test-2"><span class="nr">T-2</span>' in kaputt
    assert "Kaputter Durchgang" in kaputt
    assert f"Lauf {liste['lauf_kaputt'].pk}: fehlgeschlagen am " in kaputt
    assert "schlägt dir dazu ein Issue vor" in kaputt
    saetze = " ".join(kaputt.split())
    assert "Stand abc1234 <br>Sag es dem Chat des Projekts:" in saetze and " ." not in saetze
    assert '<span class="eintragart">Test von Hand fällig</span>' in hand
    assert f'<a href="{_ueberblick(projekt)}#test-5"><span class="nr">T-5</span>' in hand
    assert "Rechnung am Bildschirm prüfen" in hand
    assert "„bestanden“ und „nicht bestanden“" in hand
    for name in ("Guter Durchgang", "Fälliger Durchgang", "Laufender Durchgang", "Alter Export"):
        assert name not in wartet
    assert "<form" not in wartet


def test_wartet_auf_dich_ohne_auffaellige_tests_bleibt_leer(owner_client, akteur, projekt, bindung):
    _gelaufen(_chat(bindung, projekt), _test(akteur, projekt))
    _test(akteur, projekt, "Fälliger Durchgang")
    html = _html(owner_client, _ueberblick(projekt))
    assert '<li class="eintrag ' not in _wartet(html)
    assert "<b>0</b><span>wartet auf dich</span>" in html


def test_leerer_kasten_nennt_auch_die_tests(owner_client, projekt):
    """Ohne Einträge sagt der Kasten, was hier erscheinen kann: auch fehlgeschlagene Tests und
    fällige Tests von Hand (KIPM-59). Was er bisher nannte, bleibt genannt."""
    wartet = _wartet(_html(owner_client, _ueberblick(projekt)))
    assert '<li class="eintrag ' not in wartet
    satz = " ".join(wartet.split())
    assert "fehlgeschlagene Tests" in satz and "fällige Tests von Hand" in satz
    for bisher in (
        "Fälliges",
        "offene Entscheidungen und Fragen",
        "blockierte und verstummte Aufträge",
        "Entwürfe zum Freigeben",
    ):
        assert bisher in satz


def test_tests_stehen_neben_den_anderen_eintraegen(owner_client, akteur, projekt, liste):
    """Die Aufträge und Entscheidungen der Liste bleiben, die Tests kommen dazu."""
    a = arbeitspaket(akteur, projekt, titel="Entwurf zum Freigeben")
    akte.entscheidung_fragen(akteur, projekt, frage="Welche Farbe?")
    wartet = _wartet(_html(owner_client, _ueberblick(projekt)))
    assert '<span class="zahl">4</span>' in wartet and wartet.count('<li class="eintrag ') == 4
    assert a.nummer in wartet and "Welche Farbe?" in wartet
    assert "Test fehlgeschlagen" in wartet and "Test von Hand fällig" in wartet


def test_projektauswahl_zaehlt_die_wartenden_tests_mit(owner_client, projekt, liste):
    html = _html(owner_client, reverse("projekte"))
    assert "2 wartet auf dich" in html


def test_wartet_gibt_nutzertexte_nicht_als_html_aus(owner_client, akteur, projekt):
    _von_hand(akteur, projekt, "<i>Schräg</i> & <script>x()</script>")
    wartet = _wartet(_html(owner_client, _ueberblick(projekt)))
    assert "&lt;i&gt;Schräg&lt;/i&gt; &amp; &lt;script&gt;" in wartet
    assert "<i>Schräg" not in wartet and "<script" not in wartet
