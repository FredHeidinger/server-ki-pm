"""Oberfläche nach der Tabelle „Oberfläche (mit Fred festgelegt)“: Klickwege von der Startseite,
derselbe Hauptknopf an allen drei Stellen, Projektkarten, vier Bereiche, Überblick, Board, Verlauf.

Ein Klickweg zählt jeden Link und jeden Knopf; Tippen in ein Feld ist kein Klick. Jeder Schritt
muss auf der gerade angezeigten Seite stehen, sonst gilt der Weg als nicht erreichbar."""

from html.parser import HTMLParser
from pathlib import Path

import pytest
from django.urls import reverse

from steuerung import dienst, tests_liste
from steuerung.models import Auftrag, Test
from tests.conftest import am_pc, arbeitspaket

STATIC = Path(__file__).resolve().parents[1] / "steuerung" / "static" / "steuerung"


class _Seite(HTMLParser):
    """Links und Formulare (Ziel, Knopftexte, Felder) einer Seite."""

    def __init__(self, html: str):
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self.formulare: list[dict] = []
        self._link: list | None = None
        self._form: dict | None = None
        self._knopf: list | None = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and "href" in a:
            self._link = [a["href"], ""]
        elif tag == "form":
            self._form = {
                "action": a.get("action", ""),
                "method": a.get("method", "get"),
                "knoepfe": [],
                "gesperrt": [],
                "werte": {},
                "felder": {},
                "text": [],
            }
        elif tag == "input" and self._form is not None and a.get("name"):
            self._form["felder"][a["name"]] = (a.get("type", "text"), a.get("value", ""))
        elif tag == "button" and self._form is not None:
            self._knopf = ["", a.get("name"), a.get("value", ""), "disabled" in a]

    def handle_data(self, data):
        if self._link is not None:
            self._link[1] += " " + data
        if self._knopf is not None:
            self._knopf[0] += " " + data

    def handle_endtag(self, tag):
        if tag == "a" and self._link is not None:
            self.links.append((self._link[0], " ".join(self._link[1].split())))
            self._link = None
        elif tag == "button" and self._knopf is not None and self._form is not None:
            text = " ".join(self._knopf[0].split())
            self._form["knoepfe"].append(text)
            if self._knopf[3]:
                self._form["gesperrt"].append(text)
            if self._knopf[1]:
                self._form["werte"][text] = (self._knopf[1], self._knopf[2])
            self._knopf = None
        elif tag == "form" and self._form is not None:
            self.formulare.append(self._form)
            self._form = None


class _Klappen(HTMLParser):
    """Was ohne Klick zu lesen ist (``sichtbar``) und was ein Klick auf eine Zeile aufklappt
    (``klappen``: Zeilentext und der Text, den der Klick neu zeigt, ohne die Zeile selbst). Ein
    zugeklapptes ``details`` verdeckt seinen Inhalt bis auf die Zeile; Aufklappbares in
    Zugeklapptem zählt nicht."""

    def __init__(self, html: str):
        super().__init__()
        self.sichtbar: list[str] = []
        self.klappen: list[dict] = []
        self._offen: list[dict] = []
        self._zeile = False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "details":
            eintrag = {
                "zeile": [],
                "inhalt": [],
                "offen": "open" in dict(attrs),
                "erreichbar": all(d["offen"] for d in self._offen),
            }
            self._offen.append(eintrag)
            self.klappen.append(eintrag)
        elif tag == "summary" and self._offen:
            self._zeile = True

    def handle_endtag(self, tag):
        if tag == "summary":
            self._zeile = False
        elif tag == "details" and self._offen:
            self._offen.pop()

    def handle_data(self, data):
        if not data.strip():
            return
        # Die Zeile eines details steht da, sobald alles darüber aufgeklappt ist.
        kette = self._offen[:-1] if self._zeile else self._offen
        if all(d["offen"] for d in kette):
            self.sichtbar.append(data)
        if self._zeile:
            self._offen[-1]["zeile"].append(data)
        for i, d in enumerate(self._offen):
            darunter = self._offen[i + 1 :]
            if self._zeile:
                if not darunter:
                    continue  # die eigene Zeile stand schon vor dem Klick da
                darunter = darunter[:-1]
            if all(x["offen"] for x in darunter):
                d["inhalt"].append(data)


def _text(teile: list[str]) -> str:
    return " ".join(" ".join(teile).split())


class _Klicker:
    """Bedient die Oberfläche wie Fred: Startseite öffnen, dann nur Klicks auf Sichtbares."""

    def __init__(self, client):
        self.client = client
        self.klicks = 0
        self.url = reverse("start")
        self.html = client.get(self.url).content.decode()

    def link(self, href: str, text: str = "") -> None:
        seite = _Seite(self.html)
        treffer = [h for h, t in seite.links if h == href and text in t]
        assert treffer, f"Link {href} ({text}) fehlt auf {self.url}"
        self.klicks += 1
        self.url = href
        self.html = self.client.get(href, follow=True).content.decode()

    def sichtbar(self) -> str:
        """Was auf der Seite ohne weiteren Klick zu lesen ist."""
        return _text(_Klappen(self.html).sichtbar)

    def aufklappen(self, zeile: str) -> str:
        """Ein Klick auf eine zugeklappte Zeile; zurück kommt, was er neu zu lesen gibt."""
        treffer = [
            k
            for k in _Klappen(self.html).klappen
            if k["erreichbar"] and not k["offen"] and zeile in _text(k["zeile"])
        ]
        assert treffer, f"Zeile zum Aufklappen ({zeile}) fehlt auf {self.url}"
        self.klicks += 1
        return _text(treffer[0]["inhalt"])

    def knopf(self, action: str, knopftext: str, **eingaben) -> None:
        seite = _Seite(self.html)
        formulare = [f for f in seite.formulare if f["action"] == action]
        assert formulare, f"Formular {action} fehlt auf {self.url}"
        form = formulare[0]
        assert knopftext in form["knoepfe"], (form["knoepfe"], knopftext)
        assert knopftext not in form["gesperrt"], f"Knopf {knopftext} ist abgeschaltet"
        daten = {n: w for n, (typ, w) in form["felder"].items() if typ == "hidden"}
        if knopftext in form["werte"]:
            name, wert = form["werte"][knopftext]
            daten[name] = wert
        for name, wert in eingaben.items():
            assert name in form["felder"], f"Feld {name} fehlt in {action}"
            daten[name] = wert
        self.klicks += 1
        antwort = self.client.post(action, daten, follow=True)
        self.url = antwort.redirect_chain[-1][0] if antwort.redirect_chain else action
        self.html = antwort.content.decode()


def _projekt_url(projekt, name="projekt_detail"):
    return reverse(name, kwargs={"kennung": projekt.kennung})


def _aktion(auftrag, aktion="freigeben"):
    return reverse("auftrag_aktion", kwargs={"auftrag_id": auftrag.pk, "aktion": aktion})


def _blockiert(akteur, projekt, bindung, frage="Welche Sprache für den Hinweis?"):
    a = arbeitspaket(akteur, projekt, titel="Mit Rückfrage", umfang="lib/**")
    dienst.auftrag_freigeben(akteur, a)
    chat = dienst.Akteur.aus_bindung(bindung)
    dienst.auftrag_uebernehmen(chat, a, a.revision_nr)
    dienst.rueckfrage_melden(chat, a, a.revision_nr, frage)
    a.refresh_from_db()
    assert a.zustand == Auftrag.BLOCKIERT
    return a


# --- Klickwege: jede menschliche Aufgabe in höchstens zwei Klicks -------------------------


def test_klickweg_entwurf_freigeben(owner_client, akteur, projekt):
    entwurf = arbeitspaket(akteur, projekt)
    f = _Klicker(owner_client)
    f.link(_projekt_url(projekt))
    f.knopf(_aktion(entwurf), "Freigeben")
    entwurf.refresh_from_db()
    assert entwurf.zustand == Auftrag.FREIGEGEBEN and f.klicks == 2


def test_klickweg_frage_beantworten(owner_client, akteur, projekt, bindung):
    a = _blockiert(akteur, projekt, bindung)
    f = _Klicker(owner_client)
    f.link(_projekt_url(projekt))
    assert "Welche Sprache für den Hinweis?" in f.html
    f.knopf(reverse("antwort", kwargs={"auftrag_id": a.pk}), "Antworten", text="Deutsch")
    a.refresh_from_db()
    assert a.zustand == Auftrag.IN_ARBEIT and f.klicks == 2
    assert a.meldungen.filter(art="ANTWORT", text="Deutsch").exists()


def test_klickweg_auftrag_finden(owner_client, akteur, projekt, freigegeben):
    f = _Klicker(owner_client)
    f.link(_projekt_url(projekt))
    f.link(_projekt_url(projekt, "projekt_auftraege"), "Aufträge")
    seite = _Seite(f.html)
    ziel = reverse("auftrag_detail", kwargs={"auftrag_id": freigegeben.pk})
    assert any(h == ziel and freigegeben.titel in t for h, t in seite.links)
    assert f.klicks == 2


def test_klickweg_ki_verbinden(owner_client, projekt):
    f = _Klicker(owner_client)
    f.link(reverse("verbindungen"), "Konto & KI verbinden")
    f.knopf(reverse("zugang_neu"), "Claude Claude-Desktop-App und Claude Code")
    assert "claude mcp add --transport http" in f.html and f.klicks == 2


def test_klickweg_ki_verbinden_auch_aus_dem_projekt(owner_client, projekt):
    f = _Klicker(owner_client)
    f.link(_projekt_url(projekt))
    f.link(reverse("verbindungen"), "Konto & KI verbinden")
    assert "Welches Programm?" in f.html and f.klicks == 2


# --- Testliste (KIPM-55): jede Anzeige zu einem Test in höchstens zwei Klicks ---------------


def _test_von_hand(akteur, projekt, **mehr) -> Test:
    return tests_liste.anlegen(
        akteur,
        projekt,
        name="Rechnung am Bildschirm prüfen",
        beschreibung="Von der Eingabe bis zur gedruckten Rechnung.",
        ausfuehrung="1. Rechnung öffnen 2. Summe vergleichen",
        art=Test.VON_HAND,
        **mehr,
    )


def _test_gelaufen(akteur, projekt, bindung, name="Durchgang Rechnung") -> tuple:
    t = tests_liste.anlegen(
        akteur,
        projekt,
        name=name,
        beschreibung="Beweist den Weg von der Bestellung zur Rechnung.",
        ausfuehrung="uv run pytest tests/durchgang",
        **am_pc({"module": ["kern"]}),
    )
    chat = dienst.Akteur.aus_bindung(bindung, projekt=projekt)
    lauf = tests_liste.lauf_beginnen(chat, t)
    tests_liste.lauf_ergebnis(
        chat,
        t,
        lauf=lauf,
        ausgang="bestanden",
        befehl="uv run pytest tests/durchgang",
        stand="abc1234",
    )
    return t, lauf


def _melden(projekt, test):
    return reverse("test_von_hand", kwargs={"kennung": projekt.kennung, "nummer": test.nummer})


def test_klickweg_stand_der_tests_sehen(owner_client, akteur, projekt, bindung):
    """Ein Klick: Name, „gehört zu“, Zustand als Wort und letzter Lauf stehen in der Zeile."""
    t, lauf = _test_gelaufen(akteur, projekt, bindung)
    f = _Klicker(owner_client)
    f.link(_projekt_url(projekt))
    zeile = f.sichtbar()
    for text in (
        "T-1",
        t.name,
        "bestanden",
        "Gehört zu: Modul Kern",
        f"Lauf {lauf.pk}: bestanden am",
        "Stand abc1234",
    ):
        assert text in zeile, text
    assert "Beweist den Weg" not in zeile  # das steht erst im aufgeklappten Teil
    assert f.klicks == 1


def test_klickweg_einzelheiten_eines_tests(owner_client, akteur, projekt, bindung):
    """Zwei Klicks: Beschreibung, „gehört zu“, Ausführung und die letzten Läufe."""
    t, lauf = _test_gelaufen(akteur, projekt, bindung)
    f = _Klicker(owner_client)
    f.link(_projekt_url(projekt))
    inhalt = f.aufklappen(t.name)
    for text in (
        "Beweist den Weg von der Bestellung zur Rechnung.",
        "Art automatisch",
        "Gehört zu Modul Kern",
        "Ausführung uv run pytest tests/durchgang",
        "Letzte Läufe",
        f"Lauf {lauf.pk}",
        "abc1234",
        "Chat A",
    ):
        assert text in inhalt, text
    assert f.klicks == 2


def test_klickweg_test_von_hand_melden(owner_client, akteur, projekt):
    """Zwei Klicks: Projekt öffnen, „bestanden“. Die Schritte stehen ohne Aufklappen da."""
    t = _test_von_hand(akteur, projekt)
    f = _Klicker(owner_client)
    f.link(_projekt_url(projekt))
    assert "1. Rechnung öffnen 2. Summe vergleichen" in f.sichtbar()
    f.knopf(_melden(projekt, t), "bestanden")
    t.refresh_from_db()
    (lauf,) = t.laeufe.all()
    assert t.zustand == Test.BESTANDEN and f.klicks == 2
    assert f"T-1: Lauf {lauf.pk} ist als bestanden gemeldet." in f.html
    assert f.url == _projekt_url(projekt) + "#tests"


def test_klickweg_test_von_hand_nicht_bestanden(owner_client, akteur, projekt):
    t = _test_von_hand(akteur, projekt)
    f = _Klicker(owner_client)
    f.link(_projekt_url(projekt))
    f.knopf(_melden(projekt, t), "nicht bestanden")
    t.refresh_from_db()
    assert t.zustand == Test.FEHLGESCHLAGEN and f.klicks == 2


def test_klickweg_nicht_mehr_gebrauchte_tests(owner_client, akteur, projekt, bindung):
    """Zwei Klicks: „Nicht mehr gebraucht“ aufklappen zeigt alles zu diesen Tests."""
    t, lauf = _test_gelaufen(akteur, projekt, bindung, name="Alter Durchgang")
    tests_liste.nicht_mehr_gebraucht(akteur, t, erwartete_revision=1, grund="Modul entfällt")
    f = _Klicker(owner_client)
    f.link(_projekt_url(projekt))
    assert "Alter Durchgang" not in f.sichtbar()
    inhalt = f.aufklappen("Nicht mehr gebraucht (1)")
    for text in (
        "Alter Durchgang",
        "nicht mehr gebraucht",
        "Modul entfällt",
        "Beweist den Weg von der Bestellung zur Rechnung.",
        "Gehört zu Modul Kern",
        "Ausführung uv run pytest tests/durchgang",
        f"Lauf {lauf.pk}",
    ):
        assert text in inhalt, text
    assert f.klicks == 2


def test_knoepfe_nur_bei_faelligem_test_von_hand(owner_client, akteur, projekt, bindung):
    """„bestanden“ und „nicht bestanden“ erscheinen nur bei einem fälligen Test von Hand."""
    hand = _test_von_hand(akteur, projekt)
    automatisch = tests_liste.anlegen(akteur, projekt, name="Automatisch", ausfuehrung="pytest")
    gelaufen, _ = _test_gelaufen(akteur, projekt, bindung)
    alle = (hand, automatisch, gelaufen)

    def knoepfe() -> dict:
        html = owner_client.get(_projekt_url(projekt)).content.decode()
        return {t.kennung: _knoepfe_fuer(html, _melden(projekt, t)) for t in alle}

    assert automatisch.zustand == Test.FAELLIG and hand.zustand == Test.FAELLIG
    assert knoepfe() == {"T-1": ["bestanden", "nicht bestanden"], "T-2": [], "T-3": []}
    f = _Klicker(owner_client)
    f.link(_projekt_url(projekt))
    f.knopf(_melden(projekt, hand), "bestanden")
    assert knoepfe() == {"T-1": [], "T-2": [], "T-3": []}
    # Wieder fällig (eine Änderung an den Schritten): die Knöpfe sind wieder da.
    tests_liste.aendern(akteur, hand, erwartete_revision=1, ausfuehrung="1. Neue Schritte")
    assert knoepfe() == {"T-1": ["bestanden", "nicht bestanden"], "T-2": [], "T-3": []}


def test_abgeschaltete_knoepfe_sind_kein_klickweg(client, akteur, projekt, zweiter_mensch):
    """Wer nicht melden darf, sieht die Knöpfe mit Grund, kann sie aber nicht drücken."""
    t = _test_von_hand(akteur, projekt)
    client.force_login(zweiter_mensch)
    f = _Klicker(client)
    f.link(_projekt_url(projekt))
    (form,) = [x for x in _Seite(f.html).formulare if x["action"] == _melden(projekt, t)]
    assert form["gesperrt"] == ["bestanden", "nicht bestanden"]
    assert "Testläufe melden darf nur der Owner." in f.sichtbar()
    with pytest.raises(AssertionError, match="ist abgeschaltet"):
        f.knopf(_melden(projekt, t), "bestanden")
    assert not t.laeufe.exists()


def test_projekt_ohne_tests_erklaert_den_kasten(owner_client, projekt):
    f = _Klicker(owner_client)
    f.link(_projekt_url(projekt))
    assert "Noch keine Tests." in f.sichtbar() and f.klicks == 1


# --- Derselbe Hauptknopf in „Wartet auf dich“, auf der Karte und im Auftragskopf ----------


def _knoepfe_fuer(html, action):
    return [k for f in _Seite(html).formulare if f["action"] == action for k in f["knoepfe"]]


def test_freigeben_an_allen_drei_stellen_gleich(owner_client, akteur, projekt):
    entwurf = arbeitspaket(akteur, projekt)
    ueberblick = owner_client.get(_projekt_url(projekt)).content.decode()
    board = owner_client.get(_projekt_url(projekt, "projekt_auftraege")).content.decode()
    seite = owner_client.get(
        reverse("auftrag_detail", kwargs={"auftrag_id": entwurf.pk})
    ).content.decode()
    for html in (ueberblick, board, seite):
        assert _knoepfe_fuer(html, _aktion(entwurf)) == ["Freigeben"]
    # Der Knopf auf der Board-Karte führt zurück aufs Board, nicht auf eine andere Seite.
    owner_client.post(_aktion(entwurf), {"zurueck": _projekt_url(projekt, "projekt_auftraege")})
    entwurf.refresh_from_db()
    assert entwurf.zustand == Auftrag.FREIGEGEBEN


def test_antworten_an_allen_drei_stellen_gleich(owner_client, akteur, projekt, bindung):
    a = _blockiert(akteur, projekt, bindung)
    ziel = reverse("antwort", kwargs={"auftrag_id": a.pk})
    for url in (
        _projekt_url(projekt),
        _projekt_url(projekt, "projekt_auftraege"),
        reverse("auftrag_detail", kwargs={"auftrag_id": a.pk}),
    ):
        html = owner_client.get(url).content.decode()
        assert _knoepfe_fuer(html, ziel) == ["Antworten"], url
    board = owner_client.get(_projekt_url(projekt, "projekt_auftraege")).content.decode()
    assert '<summary class="knopf klein">Antworten</summary>' in board


def test_kein_planen_knopf_in_wartet_auf_dich(owner_client, akteur, projekt, bindung):
    """Freds Problemfall: ein fertig geplanter Entwurf bot nur „Planen“."""
    arbeitspaket(akteur, projekt)
    dienst.wunsch_erfassen(akteur, projekt, titel="Nur eine Idee", beschreibung="b")
    html = owner_client.get(_projekt_url(projekt)).content.decode()
    wartet = html.split('id="h-wartet"')[1].split("</section>")[0]
    assert "Planen" not in wartet and "Nur eine Idee" not in wartet
    eintraege = wartet.count('<li class="eintrag')
    assert eintraege == 1 and wartet.count(">Freigeben</button>") == 1


def test_auftragskopf_steht_vor_dem_inhalt(owner_client, akteur, projekt):
    """Der Hauptknopf steht im Kopf vor allen Abschnitten (bei 390 px ohne Scrollen sichtbar,
    belegt im Bildschirmfoto des Nachweises)."""
    entwurf = arbeitspaket(akteur, projekt)
    html = owner_client.get(
        reverse("auftrag_detail", kwargs={"auftrag_id": entwurf.pk})
    ).content.decode()
    assert html.index(">Freigeben</button>") < html.index('id="auftrag"')
    assert html.index("Zurück zum Board") < html.index('class="box auftragskopf"')


# --- Startseite, Bereiche, Überblick, Board, Verlauf, „+ Neu“ -----------------------------


def test_startseite_projektkarten_mit_zeile(owner_client, akteur, projekt, projekt_b, bindung):
    arbeitspaket(akteur, projekt)
    _blockiert(akteur, projekt, bindung)
    dienst.wunsch_erfassen(akteur, projekt, titel="Idee", beschreibung="b")
    html = owner_client.get(reverse("start")).content.decode()
    assert html.count('class="projektwahl-karte"') == 2
    assert '3 offen · <span class="wartet">2 wartet auf dich</span> · Version unbekannt' in html
    assert "0 offen · <span>0 wartet auf dich</span> · Version unbekannt" in html
    karte = html.split(f'title="{projekt.name}"')[1].split("</a>")[0]
    assert projekt.kuerzel in karte and "Phase" in karte


def test_kopfleiste_vier_bereiche_und_einstellungen(owner_client, projekt):
    html = owner_client.get(_projekt_url(projekt)).content.decode()
    leiste = html.split('<nav class="hauptleiste"')[1].split("</nav>")[0]
    bereiche = [t for h, t in _Seite(leiste).links if h.startswith("/projekt/")]
    assert bereiche == ["Überblick", "Aufträge", "Wissen", "Verlauf"]
    assert "Konto &amp; KI verbinden" in leiste.split("Verlauf")[1]
    einstellungen = _projekt_url(projekt, "projekt_einstellungen")
    assert f'href="{einstellungen}"' in html
    seite = owner_client.get(einstellungen).content.decode()
    assert 'id="module"' in seite and 'id="arbeitsorte"' in seite


def test_ueberblick_reihenfolge(owner_client, akteur, projekt, bindung):
    fertig = _blockiert(akteur, projekt, bindung)
    dienst.rueckfrage_beantworten(akteur, fertig, "ok")
    dienst.ergebnis_einreichen(
        dienst.Akteur.aus_bindung(bindung),
        fertig,
        fertig.revision_nr,
        zusammenfassung="fertig",
        dateien="a@1",
        pruefungen="pytest: grün",
    )
    html = owner_client.get(_projekt_url(projekt)).content.decode()
    # Gestaltung D: breit zwei Spalten, schmal (unter 900 px) per CSS-order die festgelegte
    # Reihenfolge; die Browserprüfung misst sie (04-Pruefung/gestaltung-d).
    links = html.split('class="spalte-links"')[1].split('class="spalte-rechts"')[0]
    rechts = html.split('class="spalte-rechts"')[1]
    for spalte, teile in (
        (links, ["Wartet auf dich", "Als Nächstes", "Zuletzt erledigt"]),
        (rechts, ["Version", "Tests", "Meilensteine", "Beschreibung"]),
    ):
        stellen = [spalte.index(f">{t}") for t in teile]
        assert stellen == sorted(stellen)
    stil = (STATIC / "stil.css").read_text(encoding="utf-8")
    assert (
        "#wartet { order: 1; } #als-naechstes { order: 2; } #version { order: 3; } "
        "#tests { order: 4; } #meilensteine { order: 5; } #erledigt { order: 6; } "
        "#beschreibung { order: 7; }"
    ) in stil
    assert "Produktion: unbekannt" in html
    erledigt = html.split('id="h-erledigt"')[1].split("</section>")[0]
    assert fertig.titel in erledigt


def test_zuletzt_erledigt_hoechstens_fuenf(owner_client, akteur, projekt):
    for i in range(7):
        a = dienst.wunsch_erfassen(akteur, projekt, titel=f"Erledigt {i}", beschreibung="b")
        Auftrag.objects.filter(pk=a.pk).update(zustand=Auftrag.ERLEDIGT)
    html = owner_client.get(_projekt_url(projekt)).content.decode()
    erledigt = html.split('id="h-erledigt"')[1].split("</section>")[0]
    assert erledigt.count("<li>") == 5


def test_board_spalten_und_abgebrochene_nur_in_liste(owner_client, akteur, projekt):
    weg = dienst.wunsch_erfassen(akteur, projekt, titel="Verworfen", beschreibung="b")
    dienst.auftrag_abbrechen(akteur, weg, "nicht nötig")
    url = _projekt_url(projekt, "projekt_auftraege")
    board = owner_client.get(url).content.decode()
    spalten = [
        board.index(f'id="spalte-{k}"')
        for k in ("entwurf", "freigegeben", "arbeit", "blockiert", "erledigt")
    ]
    assert spalten == sorted(spalten)
    assert "Verworfen" not in board.split('class="board"')[1]
    assert "Verworfen" in owner_client.get(url + "?ansicht=liste").content.decode()
    # Modulbaum links als Filter
    assert 'class="modulleiste"' in board and "Alle Module" in board


def test_verlauf_neuestes_oben_und_filter_nach_art(owner_client, akteur, projekt):
    a = dienst.wunsch_erfassen(akteur, projekt, titel="Später", beschreibung="b")
    html = owner_client.get(_projekt_url(projekt, "projekt_verlauf")).content.decode()
    assert html.index(f"Auftrag {a.nummer}") < html.index("Projekt registriert")
    nur = owner_client.get(_projekt_url(projekt, "projekt_verlauf") + "?art=Auftrag")
    nur = nur.content.decode()
    assert f"Auftrag {a.nummer}" in nur and "Projekt registriert" not in nur
    assert "letzten Besuch" not in nur and "gesehen" not in nur


def test_neu_bietet_auftrag_issue_text_link(owner_client, projekt):
    html = owner_client.get(_projekt_url(projekt)).content.decode()
    menue = html.split('<div class="menue" role="menu">')[1].split("</div>")[0]
    assert [t.split(" ")[0] for _, t in _Seite(menue).links] == ["Auftrag", "Issue", "Text", "Link"]
    for art in ("text", "link"):
        seite = owner_client.get(_projekt_url(projekt, "unterlage_neu") + f"?art={art}")
        assert seite.status_code == 200


# --- Testliste auf der Tafel und unter „Wartet auf dich“ (KIPM-56) -------------------------------


def _test_fehlgeschlagen(akteur, projekt, bindung, name="Kaputter Durchgang") -> tuple:
    t = tests_liste.anlegen(
        akteur, projekt, name=name, ausfuehrung="uv run pytest tests/kaputt", **am_pc({})
    )
    chat = dienst.Akteur.aus_bindung(bindung, projekt=projekt)
    lauf = tests_liste.lauf_beginnen(chat, t)
    tests_liste.lauf_ergebnis(
        chat, t, lauf=lauf, ausgang="fehlgeschlagen", befehl="uv run pytest", stand="abc1234"
    )
    return t, lauf


def test_klickweg_auffaellige_tests_auf_der_tafel(owner_client, akteur, projekt, bindung):
    """Zwei Klicks: Projekt öffnen, „Aufträge“. Die Spalte „Tests“ nennt je Test Name, Zustand als
    Wort und den letzten Lauf mit Nummer; ein bestandener Test steht dort nicht."""
    gut, _ = _test_gelaufen(akteur, projekt, bindung)
    kaputt, lauf = _test_fehlgeschlagen(akteur, projekt, bindung)
    hand = _test_von_hand(akteur, projekt)
    f = _Klicker(owner_client)
    f.link(_projekt_url(projekt))
    f.link(_projekt_url(projekt, "projekt_auftraege"))
    tafel = f.sichtbar()
    for text in (
        "Tests 2",
        "T-2",
        kaputt.name,
        "fehlgeschlagen",
        f"Lauf {lauf.pk}: fehlgeschlagen am",
        "T-3",
        hand.name,
        "fällig",
        "von Hand",
        "noch nie gelaufen",
    ):
        assert text in tafel, text
    assert gut.name not in tafel and f.klicks == 2


def test_klickweg_von_der_tafelkarte_zum_test(owner_client, akteur, projekt):
    """Die Karte führt zum Test im Überblick; dort stehen die Schritte und die Knöpfe. Gemeldet
    wird nur dort: Auf der Tafel gibt es für einen Test keinen Knopf."""
    hand = _test_von_hand(akteur, projekt)
    f = _Klicker(owner_client)
    f.link(_projekt_url(projekt))
    f.link(_projekt_url(projekt, "projekt_auftraege"))
    assert not [x for x in _Seite(f.html).formulare if x["action"] == _melden(projekt, hand)]
    f.link(_projekt_url(projekt) + f"#test-{hand.nummer}", hand.name)
    assert "1. Rechnung öffnen 2. Summe vergleichen" in f.sichtbar()
    f.knopf(_melden(projekt, hand), "bestanden")
    hand.refresh_from_db()
    assert hand.zustand == Test.BESTANDEN


def test_klickweg_wartende_tests_sehen(owner_client, akteur, projekt, bindung):
    """Ein Klick: Projekt öffnen. „Wartet auf dich“ nennt den fehlgeschlagenen Test und den
    fälligen Test von Hand und führt zu ihnen; der zweite Klick meldet den Test von Hand."""
    kaputt, lauf = _test_fehlgeschlagen(akteur, projekt, bindung)
    hand = _test_von_hand(akteur, projekt)
    f = _Klicker(owner_client)
    f.link(_projekt_url(projekt))
    assert "2 wartet auf dich" in " ".join(f.sichtbar().split())
    wartet = _text(_Klappen(f.html.split('id="wartet"')[1].split("</section>")[0]).sichtbar)
    for text in (
        "Test fehlgeschlagen",
        f"T-1 {kaputt.name}",
        f"Lauf {lauf.pk}: fehlgeschlagen am",
        "Test von Hand fällig",
        f"T-2 {hand.name}",
    ):
        assert text in wartet, text
    links = [h for h, _ in _Seite(f.html).links]
    for t in (kaputt, hand):
        assert _projekt_url(projekt) + f"#test-{t.nummer}" in links
    assert f.klicks == 1
    f.knopf(_melden(projekt, hand), "nicht bestanden")
    assert f.klicks == 2
    f.link(_projekt_url(projekt))
    wartet = f.html.split('id="wartet"')[1].split("</section>")[0]
    assert wartet.count("Test fehlgeschlagen") == 2 and "Test von Hand fällig" not in wartet
