"""Handbuch (Freds Auftrag vom 04.12.2026): Was im Projekt gilt, steht in Kapiteln mit Fassung.
Eine Entscheidung ist eine Änderung an einem Kapitel; Aufträge merken sich die Fassung, auf der
sie beruhen, und der Bearbeiter bekommt den Unterschied mit seiner nächsten Meldung.

Belegfall (Projekt leitstand, 04.12.2026): Ein Chat arbeitete stundenlang an einem Auftrag und
übersah zwei Entscheidungen, die während der Arbeit fielen; nach jeder Kürzung kam nur die
Auftragsliste zurück."""

import json
import uuid

import pytest
from django.test import Client
from django.urls import reverse

from steuerung import akte, dienst, handbuch, mcp
from steuerung.models import Auftrag, Auftragskapitel, Entscheidung, Unterlage
from tests.conftest import arbeitspaket
from tests.test_mcp import _werkzeug

pytestmark = pytest.mark.django_db

BETRIEB = (
    "Betrieb: Der Leitstand läuft auf dem Server CT103.\n"
    "Daten: Altdaten aus dem Vorgänger werden übernommen.\n"
    "Geheimnisse: bleiben auf dem Gerät, auf dem sie entstanden sind."
)


@pytest.fixture
def pc_zugang(akteur):
    b, schluessel = dienst.bindung_anlegen(akteur, None, name="Claude Code auf Freds PC")
    b.klartext = schluessel
    return b


@pytest.fixture
def grundsatz(akteur, projekt):
    return akte.text_anlegen(
        akteur,
        projekt,
        titel="Grundsätze",
        text="Zweck: Firmenarbeit an einem Ort.\nNie: Kundendaten außer Haus.",
        handbuch="grundsatz",
    )


@pytest.fixture
def kapitel(akteur, projekt):
    return akte.text_anlegen(
        akteur, projekt, titel="Betrieb und Daten", text=BETRIEB, handbuch="kapitel"
    )


def _api(schluessel: str, projekt=None) -> Client:
    kopf = {"Authorization": f"Bearer {schluessel}"}
    if projekt is not None:
        kopf["X-KIPM-Projekt"] = projekt.kennung
    return Client(headers=kopf)


def _post(c: Client, pfad: str, **daten):
    daten.setdefault("anfrage_kennung", uuid.uuid4().hex)
    return c.post(pfad, data=json.dumps(daten), content_type="application/json")


def _in_arbeit(akteur, projekt, bindung, kapitel_liste):
    """Freigegebener Auftrag mit Kapiteln, vom Chat über die Schnittstelle übernommen."""
    a = arbeitspaket(akteur, projekt)
    handbuch.auftrag_kapitel_setzen(akteur, a, kapitel_liste)
    dienst.auftrag_freigeben(akteur, a)
    a.refresh_from_db()
    c = _api(bindung.klartext)
    antwort = _post(c, reverse("api_uebernehmen", args=[a.pk]), revision=a.revision_nr)
    assert antwort.status_code == 200, antwort.content
    return a, c, antwort.json()["auftrag"]


# --- Kapitel: nur was jetzt gilt, begrenzt, mit Fassung ---------------------------------------


def test_kapitel_hat_fassung_und_grenze(akteur, projekt, grundsatz, kapitel):
    assert (kapitel.handbuch, kapitel.aktuelle_nr) == (Unterlage.KAPITEL, 1)
    with pytest.raises(dienst.DienstFehler, match="teilen"):
        akte.text_anlegen(
            akteur,
            projekt,
            titel="Zu lang",
            text="x" * (handbuch.KAPITEL_GRENZE + 1),
            handbuch="kapitel",
        )
    with pytest.raises(dienst.DienstFehler, match="teilen"):
        akte.unterlage_neue_textversion(
            akteur,
            kapitel,
            text="y" * (handbuch.KAPITEL_GRENZE + 1),
            erwartete_nr=1,
            grund="wächst",
        )
    # Grundsätze gibt es je Projekt genau einmal: sie gehen in jeden Chat mit.
    with pytest.raises(dienst.Konflikt, match=grundsatz.kennung):
        akte.text_anlegen(akteur, projekt, titel="Zweite", text="x", handbuch="grundsatz")
    # Ein gewöhnlicher Text bleibt unbegrenzt wie bisher.
    lang = akte.text_anlegen(akteur, projekt, titel="Quelle", text="z" * 20_000)
    assert lang.handbuch == ""


def test_vorhandener_text_wird_kapitel_und_wieder_text(akteur, projekt):
    u = akte.text_anlegen(akteur, projekt, titel="Notiz", text="kurz")
    handbuch.kapitel_setzen(akteur, u, "kapitel")
    u.refresh_from_db()
    assert u.handbuch == Unterlage.KAPITEL
    handbuch.kapitel_setzen(akteur, u, "")
    u.refresh_from_db()
    assert u.handbuch == ""
    lang = akte.text_anlegen(akteur, projekt, titel="Lang", text="z" * 20_000)
    with pytest.raises(dienst.DienstFehler, match="teilen"):
        handbuch.kapitel_setzen(akteur, lang, "kapitel")


# --- Eine Entscheidung ist eine Änderung an einem Kapitel -------------------------------------


def test_entscheidung_aendert_das_kapitel(akteur, projekt, kapitel):
    e = akte.entscheidung_eintragen(
        akteur,
        projekt,
        entscheidung="Der Leitstand läuft lokal auf dem PC, nicht auf einem Server.",
        warum="Fred will keinen Serverbetrieb.",
        kapitel=kapitel,
        alt="läuft auf dem Server CT103",
        neu="läuft lokal auf dem PC",
    )
    kapitel.refresh_from_db()
    fassung = akte.aktuelle_fassung(kapitel)
    assert kapitel.aktuelle_nr == 2
    assert "läuft lokal auf dem PC" in fassung.text and "CT103" not in fassung.text
    assert e.nummer in fassung.herkunft
    assert (e.kapitel_id, e.eingearbeitet_fassung) == (kapitel.pk, 2)


def test_alter_wortlaut_muss_genau_einmal_vorkommen(akteur, projekt, kapitel):
    vorher = Entscheidung.objects.count()
    with pytest.raises(dienst.Konflikt, match="genau einmal"):
        akte.entscheidung_eintragen(
            akteur,
            projekt,
            entscheidung="Betrieb auf dem Mond.",
            kapitel=kapitel,
            alt="steht nirgends",
            neu="auf dem Mond",
        )
    kapitel.refresh_from_db()
    assert (Entscheidung.objects.count(), kapitel.aktuelle_nr) == (vorher, 1)


def test_ohne_alten_wortlaut_kommt_der_satz_dazu(akteur, projekt, kapitel):
    akte.entscheidung_eintragen(
        akteur,
        projekt,
        entscheidung="Sicherung täglich auf den USB-Stick.",
        kapitel=kapitel,
        neu="Sicherung: täglich auf den USB-Stick.",
    )
    text = akte.aktuelle_fassung(kapitel).text
    assert text.startswith(BETRIEB) and text.endswith("Sicherung: täglich auf den USB-Stick.")


def test_frage_aendert_erst_mit_freds_antwort(akteur, projekt, bindung, kapitel):
    chat = dienst.Akteur.aus_bindung(bindung)
    frage = akte.entscheidung_fragen(
        chat,
        projekt,
        frage="Sollen Altdaten übernommen werden?",
        kapitel=kapitel,
        alt="Altdaten aus dem Vorgänger werden übernommen",
        neu="Altdaten werden nicht übernommen, der Leitstand beginnt leer",
    )
    kapitel.refresh_from_db()
    assert (frage.zustand, kapitel.aktuelle_nr) == (Entscheidung.VORSCHLAG, 1)
    assert frage.grundlage_fassung == 1
    akte.entscheidung_beantworten(akteur, projekt, frage, erwarteter_stand=frage.stand)
    kapitel.refresh_from_db()
    frage.refresh_from_db()
    assert kapitel.aktuelle_nr == 2 and frage.eingearbeitet_fassung == 2
    assert "beginnt leer" in akte.aktuelle_fassung(kapitel).text


def test_frage_auf_ueberholter_grundlage_ist_markiert(akteur, projekt, kapitel):
    frage = akte.entscheidung_fragen(
        akteur, projekt, frage="Altdaten?", kapitel=kapitel, neu="Altdaten: keine."
    )
    assert handbuch.entscheidung_stand(frage)["grundlage_geaendert"] is False
    akte.unterlage_neue_textversion(
        akteur, kapitel, text=BETRIEB + "\nNeu: Zeile.", erwartete_nr=1, grund="Ergänzung"
    )
    frage.refresh_from_db()
    assert handbuch.entscheidung_stand(frage)["grundlage_geaendert"] is True


# --- Belegfall: der laufende Auftrag bekommt den Unterschied ----------------------------------


def test_uebernehmen_liefert_grundsaetze_und_kapitel(akteur, projekt, bindung, grundsatz, kapitel):
    _, _, antwort = _in_arbeit(akteur, projekt, bindung, [kapitel])
    teile = {k["kennung"]: k for k in antwort["handbuch"]["kapitel"]}
    assert teile[grundsatz.kennung]["text"].startswith("Zweck: Firmenarbeit")
    assert teile[grundsatz.kennung]["art"] == "grundsatz"
    assert teile[kapitel.kennung]["text"] == BETRIEB
    assert teile[kapitel.kennung]["fassung"] == 1


def test_naechste_meldung_traegt_die_kapitelaenderung(akteur, projekt, bindung, grundsatz, kapitel):
    a, c, _ = _in_arbeit(akteur, projekt, bindung, [kapitel])
    pfad = reverse("api_fortschritt", args=[a.pk])
    ruhig = _post(c, pfad, revision=a.revision_nr, text="Runde 1").json()["auftrag"]["handbuch"]
    assert ruhig == {"grundlage_geaendert": False, "kapitel": []}

    e = akte.entscheidung_eintragen(
        akteur,
        projekt,
        entscheidung="Kein Serverbetrieb: Der Leitstand läuft lokal auf dem PC.",
        kapitel=kapitel,
        alt="läuft auf dem Server CT103",
        neu="läuft lokal auf dem PC",
    )
    antwort = _post(c, pfad, revision=a.revision_nr, text="Runde 2").json()["auftrag"]["handbuch"]
    assert antwort["grundlage_geaendert"] is True
    assert "zuerst" in antwort["hinweis"]
    (teil,) = antwort["kapitel"]
    assert (teil["kennung"], teil["gelesen"], teil["fassung"]) == (kapitel.kennung, 1, 2)
    assert "läuft lokal auf dem PC" in teil["text"]
    (aenderung,) = teil["aenderungen"]
    assert aenderung["fassung"] == 2
    assert aenderung["entscheidungen"] == [
        {
            "nummer": e.nummer,
            "entscheidung": "Kein Serverbetrieb: Der Leitstand läuft lokal auf dem PC.",
            "alt": "läuft auf dem Server CT103",
            "neu": "läuft lokal auf dem PC",
        }
    ]
    assert "CT103" in aenderung["entfernt"] and "lokal auf dem PC" in aenderung["hinzu"]

    # Zugestellt heißt gelesen: Die folgende Meldung trägt nichts mehr.
    danach = _post(c, pfad, revision=a.revision_nr, text="Runde 3").json()["auftrag"]["handbuch"]
    assert danach == {"grundlage_geaendert": False, "kapitel": []}


def test_grundsaetze_erreichen_auch_auftraege_ohne_kapitel(akteur, projekt, bindung):
    """Ein Projekt bekommt sein Handbuch, während ein Chat schon arbeitet: Die Grundsätze kommen
    mit dessen nächster Meldung, ohne dass jemand den Auftrag anfasst."""
    a, c, antwort = _in_arbeit(akteur, projekt, bindung, [])
    assert antwort["handbuch"] is None
    g = akte.text_anlegen(
        akteur, projekt, titel="Grundsätze", text="Nie: Daten außer Haus.", handbuch="grundsatz"
    )
    pfad = reverse("api_fortschritt", args=[a.pk])
    antwort = _post(c, pfad, revision=a.revision_nr, text="weiter").json()["auftrag"]["handbuch"]
    assert antwort["grundlage_geaendert"] is True
    assert [(k["kennung"], k["text"]) for k in antwort["kapitel"]] == [
        (g.kennung, "Nie: Daten außer Haus.")
    ]


def test_lesen_zeigt_alles_und_schreibt_nichts(akteur, projekt, bindung, grundsatz, kapitel):
    a, c, _ = _in_arbeit(akteur, projekt, bindung, [kapitel])
    akte.unterlage_neue_textversion(
        akteur, kapitel, text=BETRIEB + "\nNeu: Zeile.", erwartete_nr=1, grund="Ergänzung"
    )
    for _ in range(2):
        gelesen = c.get(reverse("api_auftrag", args=[a.pk])).json()["auftrag"]["handbuch"]
        assert gelesen["grundlage_geaendert"] is True
        teile = {k["kennung"]: k for k in gelesen["kapitel"]}
        assert teile[kapitel.kennung]["text"].endswith("Neu: Zeile.")
        assert teile[kapitel.kennung]["aenderungen"][0]["grund"].endswith("Ergänzung")
        assert "aenderungen" not in teile[grundsatz.kennung]
    assert Auftragskapitel.objects.get(auftrag=a, unterlage=kapitel).fassung == 1


def test_entwurf_auf_ueberholtem_kapitel_ist_markiert(akteur, projekt, kapitel):
    a = arbeitspaket(akteur, projekt)
    handbuch.auftrag_kapitel_setzen(akteur, a, [kapitel])
    assert handbuch.fuer_auftrag(a)["grundlage_geaendert"] is False
    akte.unterlage_neue_textversion(
        akteur, kapitel, text=BETRIEB + "\nNeu: Zeile.", erwartete_nr=1, grund="Ergänzung"
    )
    assert handbuch.fuer_auftrag(a)["grundlage_geaendert"] is True
    assert [x.pk for x in handbuch.auftraege_mit_ueberholter_grundlage(projekt)] == [a.pk]
    # Neu zuordnen heißt: auf dem aktuellen Stand geplant.
    handbuch.auftrag_kapitel_setzen(akteur, a, [kapitel])
    assert handbuch.fuer_auftrag(a)["grundlage_geaendert"] is False


def test_kapitel_zuordnen_laesst_revision_und_freigabe(akteur, projekt, freigegeben, kapitel):
    revision = freigegeben.revision_nr
    handbuch.auftrag_kapitel_setzen(akteur, freigegeben, [kapitel])
    freigegeben.refresh_from_db()
    assert (freigegeben.zustand, freigegeben.revision_nr) == (Auftrag.FREIGEGEBEN, revision)
    fremd = akte.text_anlegen(akteur, projekt, titel="Kein Kapitel", text="nur Text")
    with pytest.raises(dienst.DienstFehler, match="kein Kapitel"):
        handbuch.auftrag_kapitel_setzen(akteur, freigegeben, [fremd])


# --- Start und Kürzung: der Hook bekommt Grundsätze und Kapitel -------------------------------


def test_sitzungsstart_traegt_das_handbuch(akteur, projekt, bindung, grundsatz, kapitel):
    zweites = akte.text_anlegen(
        akteur, projekt, titel="Oberfläche", text="Hell, zwei Klicks.", handbuch="kapitel"
    )
    a, c, _ = _in_arbeit(akteur, projekt, bindung, [kapitel])
    stand = Auftragskapitel.objects.get(auftrag=a, unterlage=kapitel).fassung
    for _ in range(2):
        h = c.get(reverse("api_sitzungsstart")).json()["handbuch"]
        assert h["grundsaetze"]["text"].startswith("Zweck: Firmenarbeit")
        assert [(k["kennung"], k["zeichen"]) for k in h["kapitel"]] == [
            (kapitel.kennung, len(BETRIEB)),
            (zweites.kennung, len("Hell, zwei Klicks.")),
        ]
        (laufend,) = h["in_arbeit"]
        assert laufend["nummer"] == a.nummer
        assert [(k["kennung"], k["text"]) for k in laufend["kapitel"]] == [
            (kapitel.kennung, BETRIEB)
        ]
    assert Auftragskapitel.objects.get(auftrag=a, unterlage=kapitel).fassung == stand


def test_sitzungsstart_ohne_handbuch(akteur, projekt, bindung):
    assert _api(bindung.klartext).get(reverse("api_sitzungsstart")).json()["handbuch"] is None


# --- Der Kontext eines Chats hängt nicht mehr an der Projektgröße ------------------------------


def test_kontext_mit_handbuch(akteur, projekt, grundsatz, kapitel):
    zweites = akte.text_anlegen(
        akteur, projekt, titel="Oberfläche", text="Hell, zwei Klicks.", handbuch="kapitel"
    )
    quelle = akte.text_anlegen(akteur, projekt, titel="Altes Konzept", text="QUELLENTEXT " * 500)
    alt = [
        akte.entscheidung_eintragen(akteur, projekt, entscheidung=f"Altentscheidung {n} CT103")
        for n in range(3)
    ]
    offen = akte.entscheidung_eintragen(akteur, projekt, entscheidung="Noch nicht eingeordnet")
    akte.unterlage_neue_textversion(
        akteur,
        kapitel,
        text=BETRIEB.replace("auf dem Server CT103", "lokal auf dem PC"),
        erwartete_nr=1,
        grund="Bestand eingearbeitet",
        eingearbeitet=[e.nummer for e in alt],
    )
    a = arbeitspaket(akteur, projekt)
    handbuch.auftrag_kapitel_setzen(akteur, a, [kapitel])
    k = akte.kontext_erzeugen(akteur, projekt, auftrag=a)
    text = k.vollstaendig_text
    assert "Zweck: Firmenarbeit" in text and "läuft lokal auf dem PC" in text
    assert "Hell, zwei Klicks." not in text and zweites.kennung in text
    assert "Altentscheidung" not in text and "Noch nicht eingeordnet" in text
    assert "QUELLENTEXT" not in text and quelle.kennung in text
    for e in alt:
        e.refresh_from_db()
        assert (e.kapitel_id, e.eingearbeitet_fassung) == (kapitel.pk, 2)
    offen.refresh_from_db()
    assert offen.eingearbeitet_fassung == 0
    assert len(text) < 6000


def test_projekt_ohne_handbuch_bleibt_wie_bisher(akteur, projekt):
    akte.text_anlegen(akteur, projekt, titel="Konzept", text="VOLLER TEXT")
    akte.entscheidung_eintragen(akteur, projekt, entscheidung="Gilt wie bisher")
    text = akte.kontext_erzeugen(akteur, projekt).vollstaendig_text
    assert "VOLLER TEXT" in text and "Gilt wie bisher" in text and "Handbuch" not in text


# --- Chats über MCP ----------------------------------------------------------------------------


def test_mcp_werkzeuge_fuehren_das_handbuch(client, akteur, projekt, pc_zugang):
    k = pc_zugang.klartext
    kopf = {"projekt": projekt.kennung}
    fehler, antwort = _werkzeug(
        client, k, "kipm_text_anlegen", titel="Betrieb", text=BETRIEB, handbuch="kapitel", **kopf
    )
    assert not fehler, antwort
    kennung = antwort["unterlage"]["kennung"]
    assert antwort["unterlage"]["handbuch"] == "kapitel"

    fehler, antwort = _werkzeug(
        client,
        k,
        "kipm_auftrag_anlegen",
        titel="Umzug vorbereiten",
        text="Bitte.",
        kapitel=[kennung],
        **kopf,
    )
    assert not fehler, antwort
    nummer = antwort["auftrag"]["nummer"]
    assert [x["kennung"] for x in antwort["auftrag"]["handbuch"]["kapitel"]] == [kennung]

    fehler, antwort = _werkzeug(
        client,
        k,
        "kipm_entscheidung_eintragen",
        entscheidung="Kein Serverbetrieb.",
        kapitel=kennung,
        alt="läuft auf dem Server CT103",
        neu="läuft lokal auf dem PC",
        **kopf,
    )
    assert not fehler, antwort
    assert antwort["entscheidung"]["eingearbeitet"] == {"kapitel": kennung, "fassung": 2}

    fehler, antwort = _werkzeug(client, k, "kipm_lesen", auftrag=nummer)
    assert antwort["auftrag"]["handbuch"]["grundlage_geaendert"] is True

    frei = _werkzeug(client, k, "kipm_entscheidung_eintragen", entscheidung="Lose", **kopf)[1]
    fehler, antwort = _werkzeug(
        client,
        k,
        "kipm_text_aendern",
        unterlage=kennung,
        erwartete_version=2,
        text=BETRIEB.replace("auf dem Server CT103", "lokal auf dem PC") + "\nLose: gilt.",
        grund="Bestand eingearbeitet",
        eingearbeitet=[frei["entscheidung"]["nummer"]],
        **kopf,
    )
    assert not fehler, antwort
    fehler, antwort = _werkzeug(client, k, "kipm_entscheidungen", **kopf)
    stand = {e["nummer"]: e["eingearbeitet"] for e in antwort["entscheidungen"]}
    assert stand[frei["entscheidung"]["nummer"]] == {"kapitel": kennung, "fassung": 3}


def test_mcp_planen_ordnet_kapitel_ohne_neue_revision(
    client, akteur, projekt, pc_zugang, freigegeben, kapitel
):
    fehler, antwort = _werkzeug(
        client, pc_zugang.klartext, "kipm_planen", auftrag=freigegeben.nummer, kapitel=["U-1"]
    )
    assert not fehler, antwort
    assert antwort["auftrag"]["zustand"] == Auftrag.FREIGEGEBEN
    assert antwort["auftrag"]["revision"] == freigegeben.revision_nr
    assert [x["kennung"] for x in antwort["auftrag"]["handbuch"]["kapitel"]] == ["U-1"]


def test_anweisungen_nennen_das_handbuch_vor_der_abschneidestelle():
    """Claude Code schneidet die Server-Anweisungen nach rund 2000 Zeichen ab; der Satz zum
    Handbuch muss davor stehen."""
    assert "Handbuch" in mcp.anweisungen()[:1200]
    assert "grundlage_geaendert" in mcp.anweisungen()[:1200]
    assert "zuerst kipm_projektkontext lesen (alle Teile)" not in mcp.anweisungen()


# --- Befunde der Gegenprüfung -------------------------------------------------------------------


def test_uebernahme_meldet_nur_was_sich_seit_der_planung_aenderte(
    akteur, projekt, bindung, grundsatz, kapitel
):
    """Die Grundsätze sind dem neuen Bearbeiter neu, aber nicht geändert."""
    _, _, antwort = _in_arbeit(akteur, projekt, bindung, [kapitel])
    assert antwort["handbuch"]["grundlage_geaendert"] is False
    assert "hinweis" not in antwort["handbuch"]
    assert [k["geaendert"] for k in antwort["handbuch"]["kapitel"]] == [False, False]

    # Ändert sich ein Kapitel zwischen Planung und Übernahme, sagt es die Übernahme.
    b = arbeitspaket(akteur, projekt, titel="Zweiter Auftrag", umfang="zwei/**")
    handbuch.auftrag_kapitel_setzen(akteur, b, [kapitel])
    dienst.auftrag_freigeben(akteur, b)
    akte.entscheidung_eintragen(
        akteur, projekt, entscheidung="Kein Server.", kapitel=kapitel, neu="Kein Serverbetrieb."
    )
    b.refresh_from_db()
    zweite = _post(
        _api(bindung.klartext), reverse("api_uebernehmen", args=[b.pk]), revision=b.revision_nr
    ).json()["auftrag"]["handbuch"]
    assert zweite["grundlage_geaendert"] is True
    geaendert = {k["kennung"]: k["geaendert"] for k in zweite["kapitel"]}
    assert geaendert == {grundsatz.kennung: False, kapitel.kennung: True}


def test_zustellung_merkt_genau_die_gelieferte_fassung(akteur, projekt, bindung, kapitel):
    """Entsteht zwischen Lesen und Vermerken eine neue Fassung, gilt sie nicht als gelesen."""
    a, c, _ = _in_arbeit(akteur, projekt, bindung, [kapitel])
    a.refresh_from_db()
    stand = handbuch.fuer_auftrag(a)
    akte.entscheidung_eintragen(
        akteur, projekt, entscheidung="Kein Server.", kapitel=kapitel, neu="Kein Serverbetrieb."
    )
    handbuch.zugestellt(a, stand)
    assert Auftragskapitel.objects.get(auftrag=a, unterlage=kapitel).fassung == 1
    antwort = _post(
        c, reverse("api_fortschritt", args=[a.pk]), revision=a.revision_nr, text="Runde 1"
    ).json()["auftrag"]["handbuch"]
    assert antwort["grundlage_geaendert"] is True


def test_entscheidung_mehrerer_projekte_bleibt_ausserhalb_des_handbuchs(
    akteur, projekt, projekt_b, kapitel
):
    """Sie hat nur ein Kapitel und stünde sonst im anderen Projekt nirgends mehr."""
    e = akte.entscheidung_eintragen(akteur, projekt, entscheidung="Gilt in beiden Projekten.")
    e.betroffene_projekte.add(projekt_b)
    with pytest.raises(dienst.Konflikt, match="weitere Projekte"):
        akte.unterlage_neue_textversion(
            akteur,
            kapitel,
            text=BETRIEB + "\nGilt in beiden Projekten.",
            erwartete_nr=1,
            grund="Bestand eingearbeitet",
            eingearbeitet=[e.nummer],
        )
    kapitel.refresh_from_db()
    assert kapitel.aktuelle_nr == 1
    with pytest.raises(dienst.Konflikt, match="weitere Projekte"):
        akte.entscheidung_aendern(
            akteur, projekt, e, erwarteter_stand=1, kapitel=kapitel, neu="Gilt in beiden."
        )

    # Bestand, der doch so markiert ist: im anderen Projekt bleibt die Entscheidung im Lesepfad.
    Entscheidung.objects.filter(pk=e.pk).update(kapitel=kapitel, eingearbeitet_fassung=1)
    akte.text_anlegen(akteur, projekt_b, titel="Betrieb B", text="B läuft.", handbuch="kapitel")
    e.refresh_from_db()
    assert handbuch.eingearbeitet(e, projekt) is True
    assert handbuch.eingearbeitet(e, projekt_b) is False
    assert "Gilt in beiden Projekten." in akte.kontext_erzeugen(akteur, projekt_b).vollstaendig_text
    assert handbuch.entscheidung_stand(e, projekt_b)["kapitel"] is None


def test_kapitel_mit_offenem_auftrag_bleibt_im_handbuch(akteur, projekt, bindung, kapitel):
    """Sonst merkte der laufende Auftrag nie, dass seine Grundlage fehlt."""
    a, _, _ = _in_arbeit(akteur, projekt, bindung, [kapitel])
    with pytest.raises(dienst.Konflikt, match=a.nummer):
        handbuch.kapitel_setzen(akteur, kapitel, "kein")
    with pytest.raises(dienst.Konflikt, match=a.nummer):
        akte.unterlage_archivieren(akteur, kapitel, True)
    kapitel.refresh_from_db()
    assert (kapitel.handbuch, kapitel.archiviert) == ("kapitel", False)
    handbuch.auftrag_kapitel_setzen(akteur, a, [])
    handbuch.kapitel_setzen(akteur, kapitel, "kein")
    kapitel.refresh_from_db()
    assert kapitel.handbuch == ""


def test_entscheidung_eines_entfernten_kapitels_steht_wieder_in_der_liste(
    akteur, projekt, grundsatz, kapitel
):
    """Was in keinem Kapitel mehr steht, darf nicht aus jedem Lesepfad fallen."""
    e = akte.entscheidung_eintragen(
        akteur,
        projekt,
        entscheidung="Kein Serverbetrieb mehr.",
        kapitel=kapitel,
        neu="Kein Server.",
    )
    assert (
        "Kein Serverbetrieb mehr." not in akte.kontext_erzeugen(akteur, projekt).vollstaendig_text
    )
    handbuch.kapitel_setzen(akteur, kapitel, "kein")
    e.refresh_from_db()
    assert handbuch.eingearbeitet(e, projekt) is False
    assert "Kein Serverbetrieb mehr." in akte.kontext_erzeugen(akteur, projekt).vollstaendig_text
    assert handbuch.entscheidung_stand(e, projekt)["eingearbeitet"] is None


def test_vorschlag_an_entferntem_kapitel_aendert_nichts(akteur, projekt, bindung, kapitel):
    """Freds Ja darf keinen Text ändern, der nicht mehr zum Handbuch gehört."""
    chat = dienst.Akteur.aus_bindung(bindung)
    e = akte.entscheidung_fragen(
        chat, projekt, frage="Server abschalten?", kapitel=kapitel, neu="Der Server ist aus."
    )
    handbuch.kapitel_setzen(akteur, kapitel, "kein")
    with pytest.raises(dienst.Konflikt, match="kein Kapitel des Handbuchs"):
        akte.entscheidung_beantworten(akteur, projekt, e, erwarteter_stand=e.stand)
    kapitel.refresh_from_db()
    e.refresh_from_db()
    assert kapitel.aktuelle_nr == 1 and e.zustand == Entscheidung.VORSCHLAG
    akte.entscheidung_beantworten(akteur, projekt, e, erwarteter_stand=e.stand, ablehnen=True)


def test_grundsaetze_als_kapitel_binden_keinen_auftrag(akteur, projekt, bindung, grundsatz):
    """Der Zustellvermerk der Grundsätze ist keine Kapitelzuordnung."""
    a, _, _ = _in_arbeit(akteur, projekt, bindung, [])
    assert Auftragskapitel.objects.filter(auftrag=a, unterlage=grundsatz).exists()
    handbuch.kapitel_setzen(akteur, grundsatz, "kapitel")
    a.refresh_from_db()
    assert handbuch.fuer_auftrag(a) is None


def test_eingearbeitete_entscheidung_wird_nicht_zurueckgezogen(akteur, projekt, kapitel):
    """Ihr Wortlaut stünde weiter im Kapitel; ändern kann das nur eine neue Entscheidung."""
    e = akte.entscheidung_eintragen(
        akteur, projekt, entscheidung="Kein Server.", kapitel=kapitel, neu="Kein Serverbetrieb."
    )
    with pytest.raises(dienst.Konflikt, match="neue Entscheidung"):
        akte.entscheidung_aendern(akteur, projekt, e, erwarteter_stand=e.stand, zurueckziehen=True)
    e.refresh_from_db()
    assert e.zustand == Entscheidung.ENTSCHIEDEN


def test_planen_mit_kapitel_null_laesst_die_zuordnung(akteur, projekt, pc_zugang, kapitel):
    a = arbeitspaket(akteur, projekt)
    handbuch.auftrag_kapitel_setzen(akteur, a, [kapitel])
    c = _api(pc_zugang.klartext, projekt)
    antwort = _post(c, reverse("api_planen", args=[a.pk]), kapitel=None, fred_sagte="Ja, so.")
    assert antwort.status_code == 200, antwort.content
    assert Auftragskapitel.objects.filter(auftrag=a, unterlage=kapitel).exists()
    antwort = _post(c, reverse("api_planen", args=[a.pk]), kapitel=[], fred_sagte="Ja, lösen.")
    assert antwort.status_code == 200, antwort.content
    assert not Auftragskapitel.objects.filter(auftrag=a).exists()


# --- Befunde der zweiten Gegenprüfung -----------------------------------------------------------


def test_bestand_mehrerer_projekte_wird_nirgends_zurueckgezogen(
    akteur, projekt, projekt_b, kapitel
):
    """Eingearbeitet in einem Projekt: Auch über das andere bleibt der Wortlaut nicht verwaist."""
    e = akte.entscheidung_eintragen(akteur, projekt, entscheidung="Gilt in beiden Projekten.")
    e.betroffene_projekte.add(projekt_b)
    Entscheidung.objects.filter(pk=e.pk).update(kapitel=kapitel, eingearbeitet_fassung=1)
    e.refresh_from_db()
    with pytest.raises(dienst.Konflikt, match="neue Entscheidung"):
        akte.entscheidung_aendern(
            akteur, projekt_b, e, erwarteter_stand=e.stand, zurueckziehen=True
        )


def test_werkbank_projektdaten_nennen_kein_fremdes_kapitel(akteur, projekt, projekt_b, kapitel):
    from steuerung import werkbank_projektdaten

    e = akte.entscheidung_eintragen(akteur, projekt, entscheidung="Gilt in beiden Projekten.")
    e.betroffene_projekte.add(projekt_b)
    Entscheidung.objects.filter(pk=e.pk).update(
        kapitel=kapitel, eingearbeitet_fassung=1, alt="a", neu="b"
    )
    e.refresh_from_db()
    fremd = werkbank_projektdaten._entscheidung(e, projekt_b)
    assert fremd["kapitel"] is None and fremd["eingearbeitet"] is None and "alt" not in fremd
    eigen = werkbank_projektdaten._entscheidung(e, projekt)
    assert eigen["kapitel"] == kapitel.kennung and eigen["neu"] == "b"


def test_uebernahme_vermerkt_nichts_was_sie_nicht_lieferte(akteur, projekt, bindung, kapitel):
    """Was zwischen dem Lesen des Stands und der Übernahme dazukommt, folgt mit der Meldung."""
    a = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, a)
    a.refresh_from_db()
    stand = handbuch.fuer_auftrag(a)
    assert stand is None
    handbuch.auftrag_kapitel_setzen(akteur, a, [kapitel])
    g = akte.text_anlegen(akteur, projekt, titel="Grundsätze", text="Nie: x", handbuch="grundsatz")
    a.refresh_from_db()
    dienst.auftrag_uebernehmen(dienst.Akteur.aus_bindung(bindung), a, a.revision_nr)
    a.refresh_from_db()
    handbuch.uebernommen(a, stand)
    antwort = handbuch.zustellen(a)
    assert {k["kennung"] for k in antwort["kapitel"]} == {kapitel.kennung, g.kennung}
    assert handbuch.zustellen(a) == {"grundlage_geaendert": False, "kapitel": []}


def test_verschobener_auftrag_laesst_die_kapitel_im_alten_projekt(
    akteur, projekt, projekt_b, kapitel
):
    from tests.test_verschieben import verschiebe, zeile

    a = arbeitspaket(akteur, projekt)
    handbuch.auftrag_kapitel_setzen(akteur, a, [kapitel])
    verschiebe(akteur, zeile(a, projekt_b))
    a.refresh_from_db()
    assert a.projekt_id == projekt_b.pk
    assert handbuch.fuer_auftrag(a) is None
    assert not Auftragskapitel.objects.filter(auftrag=a).exists()
    # Das Kapitel ist im alten Projekt wieder frei.
    akte.unterlage_archivieren(akteur, kapitel, True)


def test_fremde_kapitelzeile_zaehlt_nicht(akteur, projekt, projekt_b, kapitel):
    """Bestand: Eine Zeile aus einem anderen Projekt liefert keinen Wortlaut und sperrt nichts."""
    b = arbeitspaket(akteur, projekt_b, titel="Auftrag in B", umfang="b/**")
    Auftragskapitel.objects.create(auftrag=b, unterlage=kapitel, fassung=1)
    assert handbuch.fuer_auftrag(b) is None
    akte.unterlage_archivieren(akteur, kapitel, True)


def test_planen_mit_leerem_text_laesst_die_zuordnung(akteur, projekt, pc_zugang, kapitel):
    a = arbeitspaket(akteur, projekt)
    handbuch.auftrag_kapitel_setzen(akteur, a, [kapitel])
    c = _api(pc_zugang.klartext, projekt)
    antwort = _post(c, reverse("api_planen", args=[a.pk]), kapitel="", fred_sagte="Ja, so.")
    assert antwort.status_code == 200, antwort.content
    assert Auftragskapitel.objects.filter(auftrag=a, unterlage=kapitel).exists()


# --- Befunde der dritten Gegenprüfung -----------------------------------------------------------


@pytest.mark.parametrize("wert", [",", " , ", [""], [None]])
def test_planen_loest_kapitel_nur_mit_leerer_liste(akteur, projekt, pc_zugang, kapitel, wert):
    a = arbeitspaket(akteur, projekt)
    handbuch.auftrag_kapitel_setzen(akteur, a, [kapitel])
    c = _api(pc_zugang.klartext, projekt)
    antwort = _post(c, reverse("api_planen", args=[a.pk]), kapitel=wert, fred_sagte="Ja, so.")
    assert antwort.status_code == 200, antwort.content
    assert Auftragskapitel.objects.filter(auftrag=a, unterlage=kapitel).exists()


def test_verschieben_nennt_kapitel_nur_wenn_eines_zugeordnet_war(
    akteur, projekt, projekt_b, grundsatz
):
    """Der Zustellvermerk der Grundsätze ist kein Kapitel."""
    from steuerung.models import Ereignis
    from tests.test_verschieben import verschiebe, zeile

    a = arbeitspaket(akteur, projekt)
    Auftragskapitel.objects.create(auftrag=a, unterlage=grundsatz, fassung=1)
    verschiebe(akteur, zeile(a, projekt_b))
    assert not Auftragskapitel.objects.filter(auftrag=a).exists()
    assert not Ereignis.objects.filter(anlass__contains="Kapitel des Handbuchs gelöst").exists()
