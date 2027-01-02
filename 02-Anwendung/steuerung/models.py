"""Datenmodell von Server-KI-PM.

Jede fachliche Änderung läuft über ``steuerung.dienst`` und schreibt dort im selben
Commit ein ``Ereignis``. Die Modelle selbst enthalten keine Geschäftsregeln.

Tabellen früherer Stufen (Pruefung, Kriteriumsbewertung, Uebernahmebestaetigung, Funktion, Umgebung,
Release, ReleaseKomponente, Installation, Nachweis, Unterlagenzuordnung, Abrufstand, ExternesObjekt,
ExterneAktion, Besuchsmarke) bleiben mit ihren Daten stehen; kein Code liest oder schreibt sie.
"""

import uuid

from django.conf import settings
from django.db import models


class Projekt(models.Model):
    # Früher (Blockadenabgleich, nur auf CT100 eingespielt, Migration 0030): bleibt stehen,
    # kein Code liest oder schreibt es (KIPM-33).
    blockadenabgleich_zugang = models.ForeignKey(
        "ChatBindung", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    kennung = models.SlugField(
        "Kennung",
        max_length=40,
        unique=True,
        help_text="Kurz, eindeutig, unveränderlich, z. B. synth-a",
    )
    name = models.CharField("Name", max_length=120)
    # Vorn in jeder Auftragsnummer des Projekts, z. B. NEX in NEX-12.
    kuerzel = models.CharField("Kürzel", max_length=8, unique=True)
    naechste_nummer = models.PositiveIntegerField("Nächste Auftragsnummer", default=1)
    beschreibung = models.TextField("Beschreibung", blank=True)
    aktiv = models.BooleanField("Aktiv", default=True)
    angelegt_am = models.DateTimeField("Angelegt am", auto_now_add=True)
    # Projektprofil (Projektakte); leer heißt „noch nicht erfasst“.
    zweck = models.TextField("Zweck", blank=True)
    zielgruppe = models.TextField("Zielgruppe", blank=True)
    nicht_ziele = models.TextField("Nicht-Ziele", blank=True)
    entwicklungsstufe = models.TextField("Nächste Entwicklungsstufe", blank=True)
    phase = models.CharField("Phase", max_length=60, blank=True)
    profil_revision = models.PositiveIntegerField("Profilrevision", default=0)
    # Ein offener Profilentwurf einer KI; gilt erst, wenn Fred ihn übernimmt.
    profil_entwurf = models.JSONField("Profilentwurf", default=dict, blank=True)
    profil_entwurf_von = models.CharField(max_length=120, blank=True)
    profil_entwurf_am = models.DateTimeField(null=True, blank=True)
    profil_entwurf_basis = models.PositiveIntegerField(default=0)
    # Steigt mit jedem fachlichen Ereignis des Projekts; Lesen und Besuchsmarken zählen nicht.
    inhalt_revision = models.PositiveIntegerField("Inhaltsrevision", default=0)

    class Meta:
        ordering = ["name"]
        verbose_name = "Projekt"
        verbose_name_plural = "Projekte"

    def __str__(self) -> str:
        return f"{self.name} ({self.kennung})"


class Modul(models.Model):
    projekt = models.ForeignKey(Projekt, on_delete=models.CASCADE, related_name="module")
    kennung = models.SlugField("Kennung", max_length=40)
    name = models.CharField("Name", max_length=120)
    aktiv = models.BooleanField("Aktiv", default=True)
    # Untermodule beliebig tief; ohne Elternmodul hängt das Modul direkt am Projekt.
    eltern = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="kinder"
    )
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["projekt", "kennung"], name="modul_kennung_je_projekt"),
        ]
        verbose_name = "Modul"
        verbose_name_plural = "Module"

    def __str__(self) -> str:
        return f"{self.projekt.kennung}/{self.kennung}"


class Arbeitsort(models.Model):
    """Rechner, Repository oder Arbeitskopie eines Projekts. Keine Zugangsdaten."""

    projekt = models.ForeignKey(Projekt, on_delete=models.CASCADE, related_name="arbeitsorte")
    kennung = models.SlugField("Kennung", max_length=40)
    name = models.CharField("Name", max_length=120)
    rechner = models.CharField("Rechner", max_length=120, blank=True)
    pfad = models.CharField("Ordner auf dem Rechner", max_length=300, blank=True)
    repository = models.URLField("Repository (z. B. GitHub)", max_length=300, blank=True)
    # Nur für den Sitzungsstart: Eine Sitzung in diesem Ordner sieht nur dieses Modul.
    modul = models.ForeignKey(
        Modul, null=True, blank=True, on_delete=models.SET_NULL, related_name="arbeitsorte"
    )
    aktiv = models.BooleanField("Aktiv", default=True)
    # Ein Vorschlag einer KI gilt erst nach Bestätigung durch einen Menschen: vorher ordnet er
    # keinen Ordner zu und zählt nicht für die Freigabe.
    bestaetigt = models.BooleanField("Bestätigt", default=True)
    vorgeschlagen_von = models.CharField("Vorgeschlagen von", max_length=120, blank=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["projekt", "kennung"], name="arbeitsort_kennung_je_projekt"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.projekt.kennung}/{self.kennung}"


class ChatBindung(models.Model):
    """Zugang eines Chats oder eines PCs. Gespeichert wird nur der Hash des Schlüssels.

    Art „projekt“: genau ein Projekt. Art „pc“: alle Projekte; das Projekt ergibt sich aus
    dem Ordner, in dem der Chat arbeitet (Arbeitsort mit passendem Pfad).
    """

    ROLLE_BEARBEITER = "bearbeiter"
    ROLLEN = [(ROLLE_BEARBEITER, "Bearbeiter")]
    ART_PROJEKT = "projekt"
    ART_PC = "pc"
    # Schlüssel einer KI-Werkbank: weder Owner noch Assistent, nur die Werkbank-Schnittstelle
    # (``/api/werkbank/``); die erlaubten Projekte stehen an ``WerkbankInstanz``.
    ART_WERKBANK = "werkbank"
    ARTEN = [
        (ART_PROJEKT, "Chat-Schlüssel für ein Projekt"),
        (ART_PC, "PC-Zugang für alle Projekte"),
        (ART_WERKBANK, "Zugang einer KI-Werkbank"),
    ]

    art = models.CharField("Art", max_length=10, choices=ARTEN, default=ART_PROJEKT)
    projekt = models.ForeignKey(
        Projekt, null=True, blank=True, on_delete=models.CASCADE, related_name="bindungen"
    )
    name = models.CharField("Name", max_length=120)
    rolle = models.CharField("Rolle", max_length=20, choices=ROLLEN, default=ROLLE_BEARBEITER)
    praefix = models.CharField("Schlüsselpräfix", max_length=16, unique=True)
    schluessel_hash = models.CharField("Schlüsselhash", max_length=64)
    notiz = models.CharField("Wo gespeichert", max_length=200, blank=True)
    angelegt_am = models.DateTimeField(auto_now_add=True)
    gueltig_bis = models.DateTimeField("Gültig bis")
    widerrufen_am = models.DateTimeField("Widerrufen am", null=True, blank=True)
    zuletzt_aktiv = models.DateTimeField("Zuletzt aktiv", null=True, blank=True)
    letzter_ordner = models.CharField("Letzter Arbeitsordner", max_length=300, blank=True)
    letztes_projekt = models.ForeignKey(
        Projekt, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    letzter_pfad = models.CharField("Letzte Anfrage", max_length=120, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        if self.art == self.ART_WERKBANK:
            return f"{self.name} (Werkbank)"
        return f"{self.name} ({self.projekt.kennung if self.projekt else 'alle Projekte'})"

    @property
    def aktiv(self) -> bool:
        from django.utils import timezone

        return self.widerrufen_am is None and self.gueltig_bis > timezone.now()


class UebernahmePruefrecht(models.Model):
    """Erlaubt einer Bindung die lesende Übernahmeprüfung für ein festes Ziel im Projekt."""

    projekt = models.ForeignKey(Projekt, on_delete=models.CASCADE)
    pruefbindung = models.ForeignKey(ChatBindung, on_delete=models.CASCADE, related_name="+")
    zielbindung = models.ForeignKey(ChatBindung, on_delete=models.CASCADE, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["projekt", "pruefbindung", "zielbindung"],
                name="uebernahmepruefrecht_je_bindungspaar",
            )
        ]


class OrdnerAnfrage(models.Model):
    """Ein PC-Zugang hat aus einem Ordner gearbeitet, der keinem Projekt zugeordnet ist.
    Erscheint im Posteingang, bis der Mensch ihn einem Projekt zuordnet oder verwirft."""

    ordner = models.CharField("Ordner", max_length=300)
    normiert = models.CharField("Ordner normiert", max_length=300, unique=True)
    bindung = models.ForeignKey(
        ChatBindung, on_delete=models.CASCADE, related_name="ordneranfragen"
    )
    angelegt_am = models.DateTimeField(auto_now_add=True)
    zuletzt_am = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["angelegt_am"]

    def __str__(self) -> str:
        return self.ordner


class Auftrag(models.Model):
    # Drei Wege C01: nur neue delegierte W1-Auftraege; Bestand bleibt unveraendert.
    chat_delegation = models.ForeignKey(
        "WerkbankChatDelegation",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="auftraege",
    )
    chat_delegation_revision = models.PositiveIntegerField(default=0)
    chat_budget = models.JSONField(default=dict, blank=True)
    chat_budget_reserviert = models.BooleanField(default=False)
    """Ein Auftrag beginnt als Entwurf, wird freigegeben, bearbeitet und mit dem Ergebnis
    erledigt (bestandene technische Prüfungen) oder blockiert. Nummer ist ``A-<id>``."""

    ENTWURF = "ENTWURF"
    FREIGEGEBEN = "FREIGEGEBEN"
    IN_ARBEIT = "IN_ARBEIT"
    BLOCKIERT = "BLOCKIERT"
    ERLEDIGT = "ERLEDIGT"
    ABGEBROCHEN = "ABGEBROCHEN"
    ZUSTAENDE = [
        (ENTWURF, "Entwurf"),
        (FREIGEGEBEN, "Freigegeben"),
        (IN_ARBEIT, "In Arbeit"),
        (BLOCKIERT, "Blockiert"),
        (ERLEDIGT, "Erledigt"),
        (ABGEBROCHEN, "Abgebrochen"),
    ]
    # Zustände, in denen ein Schreibumfang als belegt gilt.
    BELEGENDE_ZUSTAENDE = (FREIGEGEBEN, IN_ARBEIT, BLOCKIERT)
    # Zustände, in denen ein Bearbeiter zugeordnet ist.
    BEARBEITER_ZUSTAENDE = (IN_ARBEIT, BLOCKIERT)
    ENDZUSTAENDE = (ERLEDIGT, ABGEBROCHEN)

    PRIO = [("hoch", "hoch"), ("mittel", "mittel"), ("niedrig", "niedrig")]
    TYP_AUFTRAG = "auftrag"
    TYP_ISSUE = "issue"
    TYP_INTEGRATION = "integration"
    TYPEN = [(TYP_AUFTRAG, "Auftrag"), (TYP_ISSUE, "Issue"), (TYP_INTEGRATION, "Integration")]
    # Wer den Auftrag bearbeitet: ein Chat (Bestand) oder die KI-Werkbank (Werkbank-Anbindung).
    WEG_CHAT = "chat"
    WEG_WERKBANK = "werkbank"
    WEGE = [(WEG_CHAT, "Chat"), (WEG_WERKBANK, "Werkbank")]

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="auftraege")
    modul = models.ForeignKey(
        Modul, null=True, blank=True, on_delete=models.PROTECT, related_name="auftraege"
    )
    meilenstein = models.ForeignKey(
        "Meilenstein", null=True, blank=True, on_delete=models.PROTECT, related_name="auftraege"
    )
    faellig = models.DateField("Fällig am", null=True, blank=True)
    titel = models.CharField("Titel", max_length=200)
    zustand = models.CharField("Zustand", max_length=24, choices=ZUSTAENDE, default=ENTWURF)
    zustand_vor_pause = models.CharField(max_length=24, blank=True)
    prioritaet = models.CharField("Priorität", max_length=10, choices=PRIO, default="mittel")
    nur_mensch = models.BooleanField("Nur im begleiteten Chat", default=False)
    fremdbefund_sammelissue = models.BooleanField(default=False)
    typ = models.CharField(
        "Art",
        max_length=11,
        choices=TYPEN,
        default=TYP_AUFTRAG,
        help_text="Issue: Fehler oder Problem",
    )
    ausfuehrungsweg = models.CharField(
        "Ausführungsweg", max_length=10, choices=WEGE, default=WEG_CHAT
    )
    revision_nr = models.PositiveIntegerField("Aktuelle Revision", default=0)
    abgeleitet_von = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="abgeleitete"
    )
    entscheidung = models.ForeignKey(
        "Entscheidung", null=True, blank=True, on_delete=models.SET_NULL, related_name="auftraege"
    )
    entscheidung_stand = models.PositiveIntegerField(default=0)
    pruefer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="zu_pruefende_auftraege",
    )
    bearbeiter_bindung = models.ForeignKey(
        ChatBindung, null=True, blank=True, on_delete=models.PROTECT, related_name="auftraege"
    )
    bearbeiter_benutzer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="bearbeitete_auftraege",
    )
    bearbeiter_name = models.CharField(max_length=120, blank=True)
    uebernommen_am = models.DateTimeField(null=True, blank=True)
    uebernommene_revision = models.PositiveIntegerField(default=0)
    letzter_bearbeiter_name = models.CharField(max_length=120, blank=True)
    letzter_bearbeiter_bindung = models.ForeignKey(
        ChatBindung,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="fruehere_auftraege",
    )
    letzter_bearbeiter_benutzer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="fruehere_auftraege",
    )
    # Revision, mit der der Auftrag erledigt wurde (Name aus dem früheren Ablauf mit Abnahme).
    abgenommene_revision = models.PositiveIntegerField(default=0)
    freigegeben_am = models.DateTimeField(null=True, blank=True)
    zuletzt_gemeldet_am = models.DateTimeField(null=True, blank=True)
    angelegt_am = models.DateTimeField(auto_now_add=True)
    aktualisiert_am = models.DateTimeField(auto_now=True)
    # Zählt je Projekt; vergibt nur dienst.auftrag_anlegen.
    projekt_nummer = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
        verbose_name = "Auftrag"
        verbose_name_plural = "Aufträge"
        constraints = [
            models.UniqueConstraint(
                fields=["projekt", "projekt_nummer"], name="auftrag_nummer_je_projekt"
            )
        ]

    def __str__(self) -> str:
        return f"{self.nummer} {self.titel}"

    @property
    def nummer(self) -> str:
        if self.projekt_nummer is None:
            return self.alte_nummer
        return f"{self.projekt.kuerzel}-{self.projekt_nummer}"

    @property
    def alte_nummer(self) -> str:
        """Bleibt gültig: Sie steht in Commits, Ergebnissen und Meldungen von früher."""
        return f"A-{self.pk}"

    @property
    def aktuelle_revision(self) -> "Revision":
        return self.revisionen.get(nummer=self.revision_nr)

    @property
    def hat_bearbeiter(self) -> bool:
        return self.bearbeiter_bindung_id is not None or self.bearbeiter_benutzer_id is not None

    @property
    def ist_endzustand(self) -> bool:
        return self.zustand in self.ENDZUSTAENDE


class Revision(models.Model):
    """Eingefrorener Stand eines Auftrags. Freigabe, Übernahme, Ergebnis, Abnahme binden sie."""

    auftrag = models.ForeignKey(Auftrag, on_delete=models.CASCADE, related_name="revisionen")
    nummer = models.PositiveIntegerField()
    beschreibung = models.TextField("Wunsch in Alltagssprache", blank=True)
    ziel = models.TextField("Ziel", blank=True)
    nicht_ziele = models.TextField("Nicht-Ziele", blank=True)
    arbeitsort = models.ForeignKey(
        Arbeitsort, null=True, blank=True, on_delete=models.PROTECT, related_name="revisionen"
    )
    schreibumfang = models.TextField("Schreibumfang (Pfadmuster je Zeile)", blank=True)
    quellen = models.TextField("Quellen und Verträge", blank=True)
    abnahmekriterien = models.TextField("Abnahmekriterien (eines je Zeile)", blank=True)
    kriterienregeln = models.JSONField(default=list, blank=True)
    erstellt_am = models.DateTimeField(auto_now_add=True)
    erstellt_von_name = models.CharField(max_length=120)
    anlass = models.CharField("Anlass der Revision", max_length=200, blank=True)

    class Meta:
        ordering = ["-nummer"]
        constraints = [
            models.UniqueConstraint(
                fields=["auftrag", "nummer"], name="revision_nummer_je_auftrag"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.auftrag.nummer} Rev {self.nummer}"

    @property
    def kriterien(self) -> list[str]:
        return [z.strip() for z in self.abnahmekriterien.splitlines() if z.strip()]

    @property
    def muster(self) -> list[str]:
        return [z.strip() for z in self.schreibumfang.splitlines() if z.strip()]

    @property
    def ist_wunsch(self) -> bool:
        return not (self.ziel.strip() and self.kriterien)


class Abhaengigkeit(models.Model):
    auftrag = models.ForeignKey(Auftrag, on_delete=models.CASCADE, related_name="abhaengigkeiten")
    vorgaenger = models.ForeignKey(Auftrag, on_delete=models.CASCADE, related_name="nachfolger")
    grund = models.CharField("Grund", max_length=200, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["auftrag", "vorgaenger"], name="abhaengigkeit_einmal"),
        ]


class FruehereNummer(models.Model):
    """Nummer, die ein Auftrag vor einem Projektwechsel trug. Sie führt weiter zu ihm und wird nie
    neu vergeben, weil ``Projekt.naechste_nummer`` nur wächst."""

    auftrag = models.ForeignKey(Auftrag, on_delete=models.CASCADE, related_name="fruehere_nummern")
    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="+")
    projekt_nummer = models.PositiveIntegerField()
    bis = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["bis", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["projekt", "projekt_nummer"], name="fruehere_nummer_einmal"
            ),
        ]

    def __str__(self) -> str:
        return self.nummer

    @property
    def nummer(self) -> str:
        return f"{self.projekt.kuerzel}-{self.projekt_nummer}"


class Ordnersperre(models.Model):
    """Zuordnung eines normalisierten Arbeitsordners während einer Sitzung."""

    pfad = models.CharField(max_length=320, primary_key=True)
    auftrag = models.ForeignKey(Auftrag, on_delete=models.CASCADE)
    ablauf = models.DateTimeField()


class Meldung(models.Model):
    """Fortschritt, Hindernis, Vorschlag oder Prüfbericht eines Bearbeiters oder Chats."""

    FORTSCHRITT = "FORTSCHRITT"
    HINDERNIS = "HINDERNIS"
    RUECKFRAGE = "RUECKFRAGE"
    FEHLER = "FEHLER"
    VORSCHLAG = "VORSCHLAG"
    PRUEFBERICHT = "PRUEFBERICHT"
    ANTWORT = "ANTWORT"
    SITZUNGSENDE = "SITZUNGSENDE"
    LIEFERPLAN = "LIEFERPLAN"
    FREMDBEFUND = "FREMDBEFUND"
    ARTEN = [
        (FORTSCHRITT, "Fortschritt"),
        (HINDERNIS, "Hindernis"),
        (RUECKFRAGE, "Rückfrage"),
        (FEHLER, "Fehler"),
        (VORSCHLAG, "Vorschlag"),
        (PRUEFBERICHT, "Prüfbericht"),
        (ANTWORT, "Antwort"),
        (SITZUNGSENDE, "Chat beendet"),
        (LIEFERPLAN, "Lieferbedarf geplant"),
        (FREMDBEFUND, "Fremder Prüfbefund"),
    ]
    BLOCKIERENDE = (HINDERNIS, RUECKFRAGE, FEHLER)
    OFFEN = "OFFEN"
    UEBERNOMMEN = "UEBERNOMMEN"
    ABGELEHNT = "ABGELEHNT"
    VORSCHLAG_STATUS = [(OFFEN, "offen"), (UEBERNOMMEN, "übernommen"), (ABGELEHNT, "abgelehnt")]

    auftrag = models.ForeignKey(Auftrag, on_delete=models.CASCADE, related_name="meldungen")
    revision_nr = models.PositiveIntegerField()
    art = models.CharField(max_length=16, choices=ARTEN)
    text = models.TextField("Text")
    akteur_name = models.CharField(max_length=120)
    bindung = models.ForeignKey(
        ChatBindung, null=True, blank=True, on_delete=models.PROTECT, related_name="meldungen"
    )
    zeitpunkt = models.DateTimeField(auto_now_add=True)
    historisch = models.BooleanField(
        "Bezieht sich auf eine überholte Revision oder erloschene Übernahme", default=False
    )
    kriterien_erfuellt = models.JSONField(blank=True, null=True)
    festgefahren = models.BooleanField(default=False)
    vorschlag_status = models.CharField(
        max_length=12, choices=VORSCHLAG_STATUS, default=OFFEN, blank=True
    )

    class Meta:
        ordering = ["-zeitpunkt", "-id"]


class Ergebnis(models.Model):
    auftrag = models.ForeignKey(Auftrag, on_delete=models.CASCADE, related_name="ergebnisse")
    revision_nr = models.PositiveIntegerField()
    zusammenfassung = models.TextField("Zusammenfassung")
    dateien = models.TextField("Geänderte Dateien mit Revision (eine je Zeile)", blank=True)
    pruefschritte = models.TextField("Bestandene Prüfungen (eine je Zeile)", blank=True)
    fehlgeschlagen = models.TextField("Fehlgeschlagene Prüfungen (eine je Zeile)", blank=True)
    luecken = models.TextField("Bekannte Lücken", blank=True)
    fremde_befunde = models.JSONField(blank=True, default=list)
    eingereicht_von_name = models.CharField(max_length=120)
    bindung = models.ForeignKey(
        ChatBindung, null=True, blank=True, on_delete=models.PROTECT, related_name="ergebnisse"
    )
    benutzer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="eingereichte_ergebnisse",
    )
    eingereicht_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-eingereicht_am", "-id"]

    @property
    def dateiliste(self) -> list[str]:
        return [z.strip() for z in self.dateien.splitlines() if z.strip()]

    @property
    def pruefungsliste(self) -> list[str]:
        return [z.strip() for z in self.pruefschritte.splitlines() if z.strip()]

    @property
    def fehlgeschlagenliste(self) -> list[str]:
        return [z.strip() for z in self.fehlgeschlagen.splitlines() if z.strip()]

    @property
    def ohne_tests(self) -> bool:
        """Weder bestandene noch fehlgeschlagene Prüfungen gemeldet."""
        return not (self.pruefungsliste or self.fehlgeschlagenliste)


class Pruefung(models.Model):
    ABGENOMMEN = "ABGENOMMEN"
    NACHARBEIT = "NACHARBEIT"
    ENTSCHEIDUNGEN = [(ABGENOMMEN, "Abgenommen"), (NACHARBEIT, "Nacharbeit")]

    ergebnis = models.ForeignKey(Ergebnis, on_delete=models.CASCADE, related_name="pruefungen")
    pruefer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="pruefungen"
    )
    entscheidung = models.CharField(max_length=12, choices=ENTSCHEIDUNGEN)
    begruendung = models.TextField("Begründung", blank=True)
    integration_offen = models.BooleanField("Integrationsprüfung bleibt offen", default=False)
    zeitpunkt = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-zeitpunkt", "-id"]


class Kriteriumsbewertung(models.Model):
    ERFUELLT = "ERFUELLT"
    NICHT_ERFUELLT = "NICHT_ERFUELLT"
    NICHT_GEPRUEFT = "NICHT_GEPRUEFT"
    BEWERTUNGEN = [
        (ERFUELLT, "erfüllt"),
        (NICHT_ERFUELLT, "nicht erfüllt"),
        (NICHT_GEPRUEFT, "nicht geprüft"),
    ]

    pruefung = models.ForeignKey(Pruefung, on_delete=models.CASCADE, related_name="bewertungen")
    position = models.PositiveIntegerField()
    kriterium = models.TextField()
    bewertung = models.CharField(max_length=16, choices=BEWERTUNGEN)
    anmerkung = models.TextField(blank=True)

    class Meta:
        ordering = ["position"]


class Entscheidung(models.Model):
    VORSCHLAG = "VORSCHLAG"
    ENTSCHIEDEN = "ENTSCHIEDEN"
    ZURUECKGEZOGEN = "ZURUECKGEZOGEN"
    ZUSTAENDE = [
        (VORSCHLAG, "Vorschlag"),
        (ENTSCHIEDEN, "Entschieden"),
        (ZURUECKGEZOGEN, "Zurückgezogen"),
    ]

    titel = models.CharField("Titel", max_length=200)
    text = models.TextField("Vorschlag / Entscheidung")
    warum = models.TextField("Warum", blank=True)
    verweis = models.CharField("Verweis auf Dokument mit Revision", max_length=300, blank=True)
    zustand = models.CharField(max_length=16, choices=ZUSTAENDE, default=VORSCHLAG)
    stand = models.PositiveIntegerField("Stand", default=0)
    betroffene_projekte = models.ManyToManyField(Projekt, related_name="entscheidungen")
    vorgeschlagen_von_name = models.CharField(max_length=120)
    vorgeschlagen_am = models.DateTimeField(auto_now_add=True)
    entschieden_von = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="entscheidungen",
    )
    entschieden_am = models.DateTimeField(null=True, blank=True)
    # Früher (Blockadenabgleich, Migration 0030): Pflichtspalte ohne Datenbank-Standardwert;
    # das Modell setzt [] beim Speichern, sonst scheitert jede neue Entscheidung (KIPM-33).
    klaerungsbelege = models.JSONField(default=list, blank=True)
    # Handbuch: Eine Entscheidung ist eine Änderung an einem Kapitel (alt → neu). Mit Freds Ja
    # entsteht daraus die Kapitelfassung ``eingearbeitet_fassung``; ``grundlage_fassung`` ist die
    # Fassung, auf der die Frage oder Entscheidung beruhte.
    kapitel = models.ForeignKey(
        "Unterlage", null=True, blank=True, on_delete=models.PROTECT, related_name="aenderungen"
    )
    alt = models.TextField("Bisheriger Wortlaut im Kapitel", blank=True, default="")
    neu = models.TextField("Neuer Wortlaut im Kapitel", blank=True, default="")
    grundlage_fassung = models.PositiveIntegerField(default=0)
    eingearbeitet_fassung = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-id"]

    def __str__(self) -> str:
        return f"{self.nummer} {self.titel}"

    @property
    def nummer(self) -> str:
        return f"E-{self.pk}"


class Klaerungsregel(models.Model):
    """Früher (Blockadenabgleich, nur auf CT100, Migration 0030): von der Stufenregel ersetzt;
    Tabelle und Zeilen bleiben stehen, kein Code liest oder schreibt sie (KIPM-33)."""

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="klaerungsregeln")
    zugang = models.ForeignKey(ChatBindung, on_delete=models.PROTECT, related_name="+")
    frage = models.TextField()
    antwort = models.TextField()
    restfrage = models.TextField(blank=True)
    quelle = models.JSONField()
    gueltig_bis = models.DateTimeField()
    widerrufen_am = models.DateTimeField(null=True, blank=True)
    erteilt_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    erteilt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class Uebernahmebestaetigung(models.Model):
    entscheidung = models.ForeignKey(
        Entscheidung, on_delete=models.CASCADE, related_name="bestaetigungen"
    )
    projekt = models.ForeignKey(Projekt, on_delete=models.CASCADE)
    stand = models.PositiveIntegerField()
    bestaetigt_von_name = models.CharField(max_length=120)
    zeitpunkt = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["entscheidung", "projekt", "stand"], name="bestaetigung_je_stand"
            ),
        ]


class AnfrageKennung(models.Model):
    """Wiederholungsschutz für verändernde Chat-Anfragen: gleiche Kennung, gleicher Inhalt."""

    bindung = models.ForeignKey(ChatBindung, on_delete=models.CASCADE, related_name="anfragen")
    kennung = models.CharField(max_length=80)
    inhalt_hash = models.CharField(max_length=64)
    antwort = models.JSONField()
    status = models.PositiveIntegerField()
    zeitpunkt = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["bindung", "kennung"], name="anfragekennung_einmal"),
        ]


class Ereignis(models.Model):
    """Unveränderbarer Verlaufseintrag. Wird nur über den Dienst angelegt, nie bearbeitet."""

    zeitpunkt = models.DateTimeField("Zeitpunkt", auto_now_add=True, db_index=True)
    akteur = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="ereignisse",
    )
    akteur_name = models.CharField("Akteur", max_length=120)
    projekt = models.ForeignKey(
        Projekt, null=True, blank=True, on_delete=models.PROTECT, related_name="ereignisse"
    )
    objekt_typ = models.CharField("Objekt", max_length=40)
    objekt_kennung = models.CharField("Objektkennung", max_length=80)
    ereignis = models.CharField("Ereignis", max_length=120)
    anlass = models.TextField("Anlass / Begründung", blank=True)
    revision = models.CharField("Revision", max_length=40, blank=True)
    # Wann etwas tatsächlich geschah (z. B. Installation gestern), getrennt vom Erfassen.
    beobachtet_am = models.DateTimeField("Beobachtet am", null=True, blank=True)
    version = models.ForeignKey(
        "Objektversion", null=True, blank=True, on_delete=models.PROTECT, related_name="ereignisse"
    )

    class Meta:
        ordering = ["-zeitpunkt", "-id"]
        verbose_name = "Ereignis"
        verbose_name_plural = "Ereignisse"

    def __str__(self) -> str:
        return f"{self.akteur_name}: {self.ereignis} ({self.objekt_kennung})"


# --- Projektakte -------------------------------------------------------------------------------


class Objektversion(models.Model):
    """Eingefrorener Stand eines Akte-Objekts nach einer Änderung; Grundlage der Historie."""

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="objektversionen")
    objekt_typ = models.CharField(max_length=40)
    objekt_id = models.PositiveBigIntegerField()
    nummer = models.PositiveIntegerField()
    daten = models.JSONField()
    zeitpunkt = models.DateTimeField(auto_now_add=True)
    akteur_name = models.CharField(max_length=120)

    class Meta:
        ordering = ["-nummer"]
        constraints = [
            models.UniqueConstraint(
                fields=["objekt_typ", "objekt_id", "nummer"], name="objektversion_einmal"
            ),
        ]


class Meilenstein(models.Model):
    """Name und Datum (``termin``); der Fortschritt wird aus den Aufträgen gezählt. Nummer ist
    ``M-<id>``. Ziel, Zielversion, Zustand und Funktionen werden nicht mehr gesetzt (fallen mit
    A-8 weg)."""

    GEPLANT, IN_ARBEIT, ERREICHT, ZURUECKGESTELLT = (
        "geplant",
        "in_arbeit",
        "erreicht",
        "zurueckgestellt",
    )
    ZUSTAENDE = [
        (GEPLANT, "geplant"),
        (IN_ARBEIT, "in Arbeit"),
        (ERREICHT, "erreicht"),
        (ZURUECKGESTELLT, "zurückgestellt"),
    ]

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="meilensteine")
    name = models.CharField("Name", max_length=160)
    ziel = models.TextField("Ziel", blank=True)
    zielversion = models.CharField("Zielversion", max_length=60, blank=True)
    termin = models.DateField("Termin", null=True, blank=True)
    zustand = models.CharField(max_length=20, choices=ZUSTAENDE, default=GEPLANT)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["id"]

    @property
    def nummer(self) -> str:
        return f"M-{self.pk}"


class Funktion(models.Model):
    """Fähigkeit des Produkts. Nummer ``F-<n>`` je Projekt; Zustände ergeben sich aus Nachweisen."""

    IDEE, VORGESEHEN, ZURUECKGESTELLT, VERWORFEN = (
        "idee",
        "vorgesehen",
        "zurueckgestellt",
        "verworfen",
    )
    PLANUNG = [
        (IDEE, "Idee"),
        (VORGESEHEN, "vorgesehen"),
        (ZURUECKGESTELLT, "zurückgestellt"),
        (VERWORFEN, "verworfen"),
    ]

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="funktionen")
    modul = models.ForeignKey(
        Modul, null=True, blank=True, on_delete=models.PROTECT, related_name="funktionen"
    )
    nummer = models.PositiveIntegerField()
    titel = models.CharField("Titel", max_length=200)
    nutzen = models.TextField("Nutzen", blank=True)
    kriterien = models.TextField("Kriterien (eines je Zeile)", blank=True)
    planung = models.CharField("Planung", max_length=20, choices=PLANUNG, default=IDEE)
    revision = models.PositiveIntegerField(default=1)
    auftraege = models.ManyToManyField(Auftrag, blank=True, related_name="funktionen")
    meilensteine = models.ManyToManyField(Meilenstein, blank=True, related_name="funktionen")
    angelegt_am = models.DateTimeField(auto_now_add=True)
    aktualisiert_am = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["nummer"]
        constraints = [
            models.UniqueConstraint(
                fields=["projekt", "nummer"], name="funktion_nummer_je_projekt"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kennung} {self.titel}"

    @property
    def kennung(self) -> str:
        return f"F-{self.nummer}"


class Umgebung(models.Model):
    LOKAL, TEST, PRODUKTION = "lokal", "test", "produktion"
    ARTEN = [(LOKAL, "lokal"), (TEST, "Test"), (PRODUKTION, "Produktion")]

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="umgebungen")
    kennung = models.SlugField(max_length=40)
    name = models.CharField("Name", max_length=120)
    art = models.CharField("Art", max_length=12, choices=ARTEN, default=TEST)
    beschreibung = models.TextField("Zielsystem", blank=True)
    url = models.URLField("Dienstadresse (ohne Geheimnisse)", max_length=300, blank=True)
    aktiv = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=1)
    # Von einer KI vorgeschlagen: zählt erst nach Übernahme durch Fred für Meldungen.
    bestaetigt = models.BooleanField("Bestätigt", default=True)
    vorgeschlagen_von = models.CharField("Vorgeschlagen von", max_length=120, blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["projekt", "kennung"], name="umgebung_je_projekt"),
        ]

    def __str__(self) -> str:
        return self.name


class Release(models.Model):
    ENTWURF, VEROEFFENTLICHT, ERSETZT = "entwurf", "veroeffentlicht", "ersetzt"
    ZUSTAENDE = [(ENTWURF, "Entwurf"), (VEROEFFENTLICHT, "veröffentlicht"), (ERSETZT, "ersetzt")]

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="releases")
    kennung = models.CharField("Version", max_length=60)
    titel = models.CharField("Titel", max_length=200, blank=True)
    beschreibung = models.TextField("Beschreibung", blank=True)
    zustand = models.CharField(max_length=16, choices=ZUSTAENDE, default=ENTWURF)
    externe_id = models.CharField("Externe Release-ID", max_length=80, blank=True)
    revision = models.PositiveIntegerField(default=1)
    archiviert = models.BooleanField(default=False)
    angelegt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(fields=["projekt", "kennung"], name="release_je_projekt"),
        ]

    def __str__(self) -> str:
        return self.kennung


class ReleaseKomponente(models.Model):
    release = models.ForeignKey(Release, on_delete=models.PROTECT, related_name="komponenten")
    komponente = models.CharField("Komponente", max_length=80)
    repository = models.CharField("Repository", max_length=200, blank=True)
    commit = models.CharField("Commit", max_length=64, blank=True)
    artefakt_hash = models.CharField("Artefakthash", max_length=128, blank=True)

    class Meta:
        ordering = ["komponente"]


class Installation(models.Model):
    GEMELDET, BESTAETIGT, FEHLGESCHLAGEN, ERSETZT = (
        "gemeldet",
        "bestaetigt",
        "fehlgeschlagen",
        "ersetzt",
    )
    ZUSTAENDE = [
        (GEMELDET, "gemeldet"),
        (BESTAETIGT, "bestätigt"),
        (FEHLGESCHLAGEN, "fehlgeschlagen"),
        (ERSETZT, "ersetzt"),
    ]

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="installationen")
    umgebung = models.ForeignKey(Umgebung, on_delete=models.PROTECT, related_name="installationen")
    komponente = models.CharField("Komponente", max_length=80)
    release = models.ForeignKey(
        Release, null=True, blank=True, on_delete=models.PROTECT, related_name="installationen"
    )
    version = models.CharField("Version / Commit", max_length=80)
    installiert_am = models.DateTimeField("Installiert am (gemeldet)")
    erfasst_am = models.DateTimeField(auto_now_add=True)
    melder_name = models.CharField(max_length=120)
    herkunft = models.CharField("Herkunft der Meldung", max_length=200, blank=True)
    bindung = models.ForeignKey(
        ChatBindung, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    benutzer = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    zustand = models.CharField(max_length=16, choices=ZUSTAENDE, default=GEMELDET)
    bestaetigt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    vorgaenger = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="nachfolger"
    )
    bemerkung = models.TextField(blank=True)
    modul = models.ForeignKey(
        Modul, null=True, blank=True, on_delete=models.PROTECT, related_name="installationen"
    )
    meldung = models.CharField("Meldungs-ID", max_length=80, blank=True, db_index=True)
    meldung_hash = models.CharField(max_length=64, blank=True)
    korrigiert_durch = models.CharField("Korrigiert durch Meldung", max_length=80, blank=True)

    class Meta:
        ordering = ["-installiert_am", "-id"]


class Nachweis(models.Model):
    """Beleg zu Umsetzung, Test, Abnahme oder Betrieb; immer mit Version, Quelle und Zeitpunkten."""

    UMSETZUNG, TEST, ABNAHME, BETRIEB = "umsetzung", "test", "abnahme", "betrieb"
    ARTEN = [(UMSETZUNG, "Umsetzung"), (TEST, "Test"), (ABNAHME, "Abnahme"), (BETRIEB, "Betrieb")]
    ERGEBNISSE = [
        ("gemeldet", "gemeldet"),
        ("bestanden", "bestanden"),
        ("teilweise", "teilweise"),
        ("fehlgeschlagen", "fehlgeschlagen"),
        ("erreichbar", "erreichbar"),
        ("angenommen", "angenommen"),
        ("zurueckgewiesen", "zurückgewiesen"),
    ]

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="nachweise")
    art = models.CharField("Art", max_length=12, choices=ARTEN)
    ergebnis = models.CharField("Ergebnis", max_length=16, choices=ERGEBNISSE)
    umfang = models.TextField("Geltungs- / Testumfang", blank=True)
    quelle = models.CharField("Quelle", max_length=300, blank=True)
    version = models.CharField("Version / Commit / Hash", max_length=80, blank=True)
    umgebung = models.ForeignKey(
        Umgebung, null=True, blank=True, on_delete=models.PROTECT, related_name="nachweise"
    )
    beobachtet_am = models.DateTimeField("Beobachtet am")
    erfasst_am = models.DateTimeField(auto_now_add=True)
    akteur_name = models.CharField(max_length=120)
    benutzer = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    bindung = models.ForeignKey(
        ChatBindung, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    gemessen = models.BooleanField("Automatische Messung", default=False)
    funktion = models.ForeignKey(
        Funktion, null=True, blank=True, on_delete=models.PROTECT, related_name="nachweise"
    )
    release = models.ForeignKey(
        Release, null=True, blank=True, on_delete=models.PROTECT, related_name="nachweise"
    )
    installation = models.ForeignKey(
        Installation, null=True, blank=True, on_delete=models.PROTECT, related_name="nachweise"
    )
    auftrag = models.ForeignKey(
        Auftrag, null=True, blank=True, on_delete=models.PROTECT, related_name="nachweise"
    )
    auftrag_ergebnis = models.ForeignKey(
        Ergebnis, null=True, blank=True, on_delete=models.PROTECT, related_name="nachweise"
    )
    kriterien = models.TextField("Geprüfte Kriterien", blank=True)
    # Meldevertrag (kipm-stand/1): Modul, Auftragsrevision, Herkunft der Meldung, Korrektur und
    # die getrennte menschliche Bestätigung.
    modul = models.ForeignKey(
        Modul, null=True, blank=True, on_delete=models.PROTECT, related_name="nachweise"
    )
    komponente = models.CharField("Komponente", max_length=80, blank=True)
    auftrag_revision = models.PositiveIntegerField(default=0)
    meldung = models.CharField("Meldungs-ID", max_length=80, blank=True, db_index=True)
    meldung_hash = models.CharField(max_length=64, blank=True)
    korrigiert_durch = models.CharField("Korrigiert durch Meldung", max_length=80, blank=True)
    einschraenkungen = models.TextField("Einschränkungen", blank=True)
    bestaetigt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    bestaetigt_am = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-beobachtet_am", "-id"]


class Unterlage(models.Model):
    TEXT, DATEI, LINK, REPO = "text", "datei", "link", "repo"
    ARTEN = [(TEXT, "Text"), (DATEI, "Datei"), (LINK, "Link"), (REPO, "Repository-Datei")]
    # Handbuch des Projekts: Kapitel sagen, was jetzt gilt; die Grundsätze gehen in jeden Chat.
    GRUNDSATZ, KAPITEL = "grundsatz", "kapitel"
    HANDBUCH = [("", "kein Teil des Handbuchs"), (GRUNDSATZ, "Grundsätze"), (KAPITEL, "Kapitel")]

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="unterlagen")
    nummer = models.PositiveIntegerField()
    titel = models.CharField("Titel", max_length=200)
    art = models.CharField("Art", max_length=8, choices=ARTEN)
    beschreibung = models.TextField("Zweck", blank=True)
    modul = models.ForeignKey(
        Modul, null=True, blank=True, on_delete=models.PROTECT, related_name="unterlagen"
    )
    archiviert = models.BooleanField(default=False)
    ki_freigegeben = models.BooleanField("Für KI verfügbar", default=False)
    aktuelle_nr = models.PositiveIntegerField(default=0)
    angelegt_am = models.DateTimeField(auto_now_add=True)
    handbuch = models.CharField("Handbuch", max_length=10, choices=HANDBUCH, blank=True, default="")

    class Meta:
        ordering = ["nummer"]
        constraints = [
            models.UniqueConstraint(fields=["projekt", "nummer"], name="unterlage_je_projekt"),
        ]

    def __str__(self) -> str:
        return f"{self.kennung} {self.titel}"

    @property
    def kennung(self) -> str:
        return f"U-{self.nummer}"


class Auftragskapitel(models.Model):
    """Ein Auftrag beruht auf Kapiteln des Handbuchs. ``fassung`` ist die Kapitelfassung, auf der
    er geplant wurde oder die seinem Bearbeiter zuletzt zugestellt wurde; ist die aktuelle
    Fassung neuer, hat sich seine Grundlage geändert."""

    auftrag = models.ForeignKey(Auftrag, on_delete=models.PROTECT, related_name="kapitel")
    unterlage = models.ForeignKey(Unterlage, on_delete=models.PROTECT, related_name="auftraege")
    fassung = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["unterlage__nummer"]
        constraints = [
            models.UniqueConstraint(fields=["auftrag", "unterlage"], name="auftragskapitel_einmal"),
        ]


class Unterlagenversion(models.Model):
    ENTWURF, GRUNDLAGE, HINTERGRUND = "entwurf", "grundlage", "hintergrund"
    ROLLEN = [(ENTWURF, "Entwurf"), (GRUNDLAGE, "Grundlage"), (HINTERGRUND, "Hintergrund")]
    NICHT_NOETIG, AUSSTEHEND, SAUBER, ABGEWIESEN = (
        "nicht_noetig",
        "ausstehend",
        "sauber",
        "abgewiesen",
    )
    PRUEFUNGEN = [
        (NICHT_NOETIG, "keine Dateiprüfung nötig"),
        (AUSSTEHEND, "Prüfung ausstehend"),
        (SAUBER, "geprüft, unauffällig"),
        (ABGEWIESEN, "abgewiesen"),
    ]
    EXTRAKTIONEN = [
        ("keine", "keine"),
        ("ausstehend", "ausstehend"),
        ("vollstaendig", "vollständig"),
        ("teilweise", "teilweise"),
        ("nicht_auswertbar", "nicht auswertbar"),
    ]

    unterlage = models.ForeignKey(Unterlage, on_delete=models.PROTECT, related_name="versionen")
    nummer = models.PositiveIntegerField()
    text = models.TextField(blank=True)
    blob = models.CharField(max_length=64, blank=True)
    uri = models.CharField("Adresse", max_length=500, blank=True)
    quellversion = models.CharField("Fixierter Stand", max_length=80, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)
    groesse = models.PositiveBigIntegerField(default=0)
    inhaltstyp = models.CharField(max_length=100, blank=True)
    originalname = models.CharField(max_length=255, blank=True)
    herkunft = models.CharField(max_length=200, blank=True)
    autor_name = models.CharField(max_length=120)
    benutzer = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    zeitpunkt = models.DateTimeField(auto_now_add=True)
    rolle = models.CharField(max_length=12, choices=ROLLEN, default=ENTWURF)
    pruefung = models.CharField(max_length=14, choices=PRUEFUNGEN, default=NICHT_NOETIG)
    pruefhinweis = models.CharField(max_length=300, blank=True)
    extraktion = models.CharField(max_length=16, choices=EXTRAKTIONEN, default="keine")
    extrakt = models.TextField(blank=True)
    extrakt_hinweis = models.CharField(max_length=300, blank=True)
    upload_schluessel = models.CharField(max_length=64, null=True, blank=True, unique=True)

    class Meta:
        ordering = ["-nummer"]
        constraints = [
            models.UniqueConstraint(
                fields=["unterlage", "nummer"], name="unterlagenversion_einmal"
            ),
        ]

    @property
    def herunterladbar(self) -> bool:
        return bool(self.blob) and self.pruefung == self.SAUBER


class Unterlagenzuordnung(models.Model):
    """Version einer Unterlage gilt für genau ein Ziel desselben Projekts."""

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="+")
    version = models.ForeignKey(
        Unterlagenversion, on_delete=models.PROTECT, related_name="zuordnungen"
    )
    funktion = models.ForeignKey(
        Funktion, null=True, blank=True, on_delete=models.PROTECT, related_name="unterlagen"
    )
    auftrag = models.ForeignKey(
        Auftrag, null=True, blank=True, on_delete=models.PROTECT, related_name="unterlagen"
    )
    auftrag_revision = models.PositiveIntegerField(default=0)
    entscheidung = models.ForeignKey(
        Entscheidung, null=True, blank=True, on_delete=models.PROTECT, related_name="unterlagen"
    )
    entscheidung_stand = models.PositiveIntegerField(default=0)
    release = models.ForeignKey(
        Release, null=True, blank=True, on_delete=models.PROTECT, related_name="unterlagen"
    )
    zweck = models.CharField("Verwendungszweck", max_length=200, blank=True)
    angelegt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(funktion__isnull=False, auftrag__isnull=True)
                    & models.Q(entscheidung__isnull=True, release__isnull=True)
                )
                | (
                    models.Q(funktion__isnull=True, auftrag__isnull=False)
                    & models.Q(entscheidung__isnull=True, release__isnull=True)
                )
                | (
                    models.Q(funktion__isnull=True, auftrag__isnull=True)
                    & models.Q(entscheidung__isnull=False, release__isnull=True)
                )
                | (
                    models.Q(funktion__isnull=True, auftrag__isnull=True)
                    & models.Q(entscheidung__isnull=True, release__isnull=False)
                ),
                name="zuordnung_genau_ein_ziel",
            ),
        ]


class Wissenskante(models.Model):
    """Kante im Wissensgraph (Freds Ja vom 03.12.2026): Eine Entscheidung oder ein Text gilt für
    einen Ausschnitt des Projekts, ersetzt oder präzisiert einen anderen Eintrag. Regeln nur in
    ``steuerung/wissensgraph.py``; eine aufgehobene Kante bleibt mit ``aufgehoben_am`` stehen."""

    GILT_FUER, ERSETZT, PRAEZISIERT = "gilt_fuer", "ersetzt", "praezisiert"
    ARTEN = [(GILT_FUER, "gilt für"), (ERSETZT, "ersetzt"), (PRAEZISIERT, "präzisiert")]
    IMMER, ZUSCHNITT, BEARBEITUNG = "immer", "zuschnitt", "bearbeitung"
    ANLAESSE = [
        (IMMER, "immer"),
        (ZUSCHNITT, "beim Anlegen und Schneiden eines Auftrags"),
        (BEARBEITUNG, "beim Bearbeiten eines Auftrags"),
    ]

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="wissenskanten")
    art = models.CharField(max_length=16, choices=ARTEN)
    entscheidung = models.ForeignKey(
        Entscheidung, null=True, blank=True, on_delete=models.PROTECT, related_name="kanten"
    )
    unterlage = models.ForeignKey(
        Unterlage, null=True, blank=True, on_delete=models.PROTECT, related_name="kanten"
    )
    modul = models.ForeignKey(
        Modul, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    arbeitsort = models.ForeignKey(
        Arbeitsort, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    pfad = models.CharField(max_length=300, blank=True)
    anlass = models.CharField(max_length=16, choices=ANLAESSE, default=IMMER)
    nur_werkbank = models.BooleanField(default=False)
    ziel_entscheidung = models.ForeignKey(
        Entscheidung, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    ziel_unterlage = models.ForeignKey(
        Unterlage, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    regel = models.TextField("Kurzfassung der Regel", blank=True)
    angelegt_am = models.DateTimeField(auto_now_add=True)
    angelegt_von = models.CharField(max_length=120)
    aufgehoben_am = models.DateTimeField(null=True, blank=True)
    aufgehoben_von = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(entscheidung__isnull=False, unterlage__isnull=True)
                    | models.Q(entscheidung__isnull=True, unterlage__isnull=False)
                ),
                name="wissenskante_genau_eine_quelle",
            ),
        ]

    @property
    def quelle(self):
        return self.entscheidung if self.entscheidung_id is not None else self.unterlage

    @property
    def ziel(self):
        if self.ziel_entscheidung_id is not None:
            return self.ziel_entscheidung
        return self.ziel_unterlage


class RepoVerbindung(models.Model):
    """GitHub-Repository eines Projekts, an der stabilen GitHub-ID erkannt."""

    AKTIONEN = [
        ("issue_anlegen", "Issue anlegen"),
        ("kommentar", "Kommentar ergänzen"),
        ("issue_aendern", "Issue ändern"),
        ("dokument_pr", "Dokument auf Branch mit Pull Request"),
    ]

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="repos")
    modul = models.ForeignKey(
        Modul, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    github_id = models.PositiveBigIntegerField("GitHub-Repository-ID")
    host = models.CharField(max_length=100, default="github.com")
    name = models.CharField("Name (Besitzer/Repository)", max_length=200)
    standardbranch = models.CharField(max_length=200, default="main")
    installation_id = models.PositiveBigIntegerField(null=True, blank=True)
    schreibend = models.BooleanField("Schreiben erlaubt", default=False)
    aktionen = models.TextField("Erlaubte Aktionen (eine je Zeile)", blank=True)
    erlaubte_pfade = models.TextField(
        "Erlaubte Dokumentpfade (Muster je Zeile)", blank=True, default="docs/**"
    )
    workflow_stand = models.CharField("Geprüfter Workflow-Stand", max_length=64, blank=True)
    workflow_hinweis = models.TextField("Geprüfte Workflow-Wirkung", blank=True)
    angelegt_am = models.DateTimeField(auto_now_add=True)
    widerrufen_am = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["projekt", "host", "github_id"], name="repo_einmal_je_projekt"
            ),
            models.UniqueConstraint(
                fields=["host", "github_id"],
                condition=models.Q(schreibend=True, widerrufen_am__isnull=True),
                name="repo_ein_schreibendes_projekt",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def aktiv(self) -> bool:
        return self.widerrufen_am is None


class GitHubZugang(models.Model):
    """Freds Lese-Schlüssel für GitHub, höchstens eine Zeile. Der Schlüssel liegt nur verschlüsselt
    vor; Anzeigen bekommen ausschließlich ``abgleich.zugang_anzeige``, nie diese Zeile."""

    schluessel = models.TextField("Schlüssel, verschlüsselt", editable=False)
    konto = models.CharField(max_length=100, blank=True)
    repositorys = models.JSONField(default=list, blank=True)
    hinweis = models.CharField(max_length=300, blank=True)
    fehler = models.CharField(max_length=300, blank=True)
    abgelehnt = models.BooleanField(default=False)
    gespeichert_am = models.DateTimeField(auto_now_add=True)
    geprueft_am = models.DateTimeField(null=True, blank=True)


class VersionStand(models.Model):
    """Zuletzt bei GitHub gelesener Versionsstand eines Projekts; GitHub bleibt führend."""

    AKTUELL = "aktuell"
    NICHT_AKTUELL = "nicht aktuell"
    UNBEKANNT = "unbekannt"

    projekt = models.OneToOneField(Projekt, on_delete=models.CASCADE, related_name="versionsstand")
    neueste = models.CharField(max_length=200, blank=True)
    umgebungen = models.JSONField(default=list, blank=True)
    abweichungen = models.JSONField(default=list, blank=True)
    zustand = models.CharField(max_length=20, default=UNBEKANNT)
    fehler = models.CharField(max_length=300, blank=True)
    abgerufen_am = models.DateTimeField()
    gelesen_am = models.DateTimeField(null=True, blank=True)


class Abrufstand(models.Model):
    """Letzter Abruf eines Bereichs (Issues, Pull Requests …) einer Verbindung."""

    verbindung = models.ForeignKey(RepoVerbindung, on_delete=models.CASCADE, related_name="abrufe")
    bereich = models.CharField(max_length=20)
    etag = models.CharField(max_length=200, blank=True)
    seit = models.DateTimeField(null=True, blank=True)
    letzter_erfolg = models.DateTimeField(null=True, blank=True)
    letzter_versuch = models.DateTimeField(null=True, blank=True)
    fehler = models.CharField(max_length=300, blank=True)
    vollstaendig = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["verbindung", "bereich"], name="abruf_je_bereich"),
        ]


class ExternesObjekt(models.Model):
    """Beobachtung eines GitHub-Objekts mit Quellstand; GitHub bleibt führend."""

    verbindung = models.ForeignKey(RepoVerbindung, on_delete=models.PROTECT, related_name="objekte")
    typ = models.CharField(max_length=12)
    externe_id = models.CharField(max_length=80)
    nummer = models.PositiveIntegerField(null=True, blank=True)
    titel = models.CharField(max_length=300, blank=True)
    zustand = models.CharField(max_length=40, blank=True)
    url = models.URLField(max_length=500, blank=True)
    quell_aktualisiert = models.DateTimeField(null=True, blank=True)
    daten = models.JSONField(default=dict)
    zuletzt_gesehen = models.DateTimeField()
    auftrag = models.ForeignKey(
        Auftrag, null=True, blank=True, on_delete=models.PROTECT, related_name="externe_objekte"
    )

    class Meta:
        ordering = ["-quell_aktualisiert", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["verbindung", "typ", "externe_id"], name="externes_objekt_einmal"
            ),
        ]


class ExterneAktion(models.Model):
    """Von Fred bestätigte Schreibaktion bei GitHub; vor dem Aufruf gespeichert."""

    ENTWURF = "entwurf"
    BESTAETIGT = "bestaetigt"
    IN_AUSFUEHRUNG = "in_ausfuehrung"
    ERFOLGREICH = "erfolgreich"
    TEILWEISE = "teilweise"
    FEHLGESCHLAGEN = "fehlgeschlagen"
    UNKLAR = "unklar"
    KONFLIKT = "konflikt"
    VERWORFEN = "verworfen"
    ZUSTAENDE = [
        (ENTWURF, "Entwurf"),
        (BESTAETIGT, "bestätigt"),
        (IN_AUSFUEHRUNG, "in Ausführung"),
        (ERFOLGREICH, "erfolgreich"),
        (TEILWEISE, "Teilergebnis"),
        (FEHLGESCHLAGEN, "fehlgeschlagen"),
        (UNKLAR, "Ausgang unklar"),
        (KONFLIKT, "Konflikt"),
        (VERWORFEN, "verworfen"),
    ]

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="externe_aktionen")
    verbindung = models.ForeignKey(
        RepoVerbindung, on_delete=models.PROTECT, related_name="aktionen_log"
    )
    aktions_id = models.CharField(max_length=32, unique=True)
    art = models.CharField(max_length=20, choices=RepoVerbindung.AKTIONEN)
    revision = models.PositiveIntegerField(default=1)
    nutzlast = models.JSONField()
    nutzlast_hash = models.CharField(max_length=64)
    basis = models.JSONField(default=dict)
    zustand = models.CharField(max_length=16, choices=ZUSTAENDE, default=ENTWURF)
    vorgeschlagen_von_name = models.CharField(max_length=120)
    bindung = models.ForeignKey(
        ChatBindung, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    bestaetigt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    bestaetigt_am = models.DateTimeField(null=True, blank=True)
    bestaetigter_hash = models.CharField(max_length=64, blank=True)
    bestaetigte_revision = models.PositiveIntegerField(default=0)
    ausfuehrung_am = models.DateTimeField(null=True, blank=True)
    schritte = models.JSONField(default=list)
    ergebnis_url = models.URLField(max_length=500, blank=True)
    fehler = models.TextField(blank=True)
    angelegt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class Besuchsmarke(models.Model):
    """Bis zu welchem Ereignis ein Mensch die Änderungen eines Projekts gesehen hat."""

    benutzer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    projekt = models.ForeignKey(Projekt, on_delete=models.CASCADE, related_name="+")
    gesehen_bis = models.PositiveBigIntegerField(default=0)
    aktualisiert_am = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["benutzer", "projekt"], name="besuchsmarke_einmal"),
        ]


class Kontextbezug(models.Model):
    """Ausgegebener KI-Kontext: Manifest und Hash, keine Inhalte und keine Geheimnisse."""

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="+")
    kontext_id = models.CharField(max_length=32, unique=True)
    erstellt_am = models.DateTimeField(auto_now_add=True)
    inhalt_revision = models.PositiveIntegerField()
    auftrag = models.ForeignKey(
        Auftrag, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    auftrag_revision = models.PositiveIntegerField(default=0)
    manifest = models.JSONField()
    hash = models.CharField(max_length=64)
    akteur_name = models.CharField(max_length=120)


# --- Werkbank-Anbindung (Vertrag kipm-werkbank/1) -------------------------------------------
# Nur Datenhaltung: Die Regeln stehen in ``steuerung.werkbank``.


class ServerKennung(models.Model):
    """Genau eine Zeile: die dauerhafte ``server_id`` dieser Installation. Sie liegt in der
    Datenbank und wandert damit durch Sicherung und Wiederherstellung."""

    server_id = models.UUIDField("Server-Kennung", default=uuid.uuid4, editable=False, unique=True)
    angelegt_am = models.DateTimeField(auto_now_add=True)

    @classmethod
    def holen(cls) -> "ServerKennung":
        return cls.objects.get_or_create(pk=1)[0]


class WerkbankInstanz(models.Model):
    """A. Eine registrierte KI-Werkbank (ein Dienst auf einem PC) mit eigenem Zugang."""

    werkbank_id = models.UUIDField("Werkbank-Kennung", default=uuid.uuid4, unique=True)
    name = models.CharField("Name", max_length=120)
    bindung = models.OneToOneField(
        ChatBindung, null=True, blank=True, on_delete=models.PROTECT, related_name="werkbank"
    )
    aktiv = models.BooleanField("Aktiv", default=True)
    erlaubte_projekte = models.ManyToManyField(Projekt, blank=True, related_name="werkbaenke")
    letzter_kontakt = models.DateTimeField("Letzter Kontakt", null=True, blank=True)
    faehigkeiten = models.JSONField("Fähigkeiten", default=dict, blank=True)
    versionen = models.JSONField("Versionen", default=dict, blank=True)
    angelegt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class WerkbankProjektbindung(models.Model):
    """B. Projekt und bestätigter Arbeitsort einer Instanz samt gemeldeter Bereitschaft.

    Eine Bindung je Arbeitsort (WB06, Mehr-Repository-Verbund): ein Projekt mit mehreren
    Repositories hat je Repository eine eigene Bindung derselben Werkbank. Eine Bindung ohne
    Arbeitsort (angelegt, bevor das Projekt einen bestätigten hatte) gilt wie bisher für den
    ersten bestätigten Arbeitsort des Projekts und bleibt die einzige ohne Ort."""

    instanz = models.ForeignKey(WerkbankInstanz, on_delete=models.CASCADE, related_name="projekte")
    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="werkbankbindungen")
    arbeitsort = models.ForeignKey(
        Arbeitsort, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField("Bindungsfassung", default=1)
    repo_fingerabdruck = models.CharField(max_length=128, blank=True)
    bereit = models.BooleanField("Bereit", default=False)
    bereit_gruende = models.JSONField(default=list, blank=True)
    bereit_gemeldet_am = models.DateTimeField(null=True, blank=True)
    konfig_fingerabdruecke = models.JSONField(default=dict, blank=True)
    # KIPM-38 (F1): Jede Freigabe eines Auftrags an diesem Arbeitsort weist ihn dieser Werkbank zu
    # (``werkbank.automatisch_zuweisen``). Nur Fred schaltet das (``werkbank.automatik_setzen``).
    automatisch_zuweisen = models.BooleanField(
        "Freigegebene Aufträge automatisch zuweisen", default=False
    )
    # KIPM-48 (E-421): vollständiger Regelstand, den die Werkbank meldet
    # (``schreibregeln.melden``, Vertrag kipm-werkbank-schreibregeln/1); leer = nie gemeldet.
    schreibregeln = models.JSONField(default=dict, blank=True)
    schreibregeln_am = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["instanz", "arbeitsort"],
                condition=models.Q(arbeitsort__isnull=False),
                name="werkbankbindung_ort_je_instanz",
            ),
            models.UniqueConstraint(
                fields=["instanz", "projekt"],
                condition=models.Q(arbeitsort__isnull=True),
                name="werkbankbindung_ohne_ort_je_instanz",
            ),
        ]


class WerkbankZuweisung(models.Model):
    """C. Das Ausführungsziel eines Auftrags: genau eines je Auftrag."""

    auftrag = models.OneToOneField(Auftrag, on_delete=models.PROTECT, related_name="zuweisung")
    instanz = models.ForeignKey(WerkbankInstanz, on_delete=models.PROTECT, related_name="+")
    projektbindung = models.ForeignKey(
        WerkbankProjektbindung, on_delete=models.PROTECT, related_name="zuweisungen"
    )
    version = models.PositiveIntegerField("Zuweisungsfassung", default=1)
    # Hash der fachlichen Kontextbasis, die die Freigabe gebunden hat; leer = nicht freigegeben.
    kontext_sha256 = models.CharField("Gebundene Kontextbasis", max_length=64, blank=True)
    geaendert_am = models.DateTimeField(auto_now=True)
    geaendert_von = models.CharField(max_length=120, blank=True)
    # Änderungsnachweis: das Ereignis im Verlauf, das die letzte Änderung festhält.
    ereignis = models.ForeignKey(
        "Ereignis", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )


class WerkbankKonflikt(models.Model):
    """Eine Ausführung, die die Werkbank meldet, die KI-PM aber nicht kennt, etwa nach einer
    Wiederherstellung des Servers aus einer älteren Sicherung (B15, KIPM-35). Solange einer offen
    ist, übernimmt diese Werkbank nichts; Fred klärt ihn in „KI verbinden“."""

    instanz = models.ForeignKey(WerkbankInstanz, on_delete=models.CASCADE, related_name="konflikte")
    ausfuehrung_id = models.UUIDField()
    code = models.CharField(max_length=64, default="AUSFUEHRUNG_UNBEKANNT")
    erstmals_am = models.DateTimeField(auto_now_add=True)
    zuletzt_am = models.DateTimeField(auto_now=True)
    geklaert_am = models.DateTimeField(null=True, blank=True)
    geklaert_von = models.CharField(max_length=120, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["instanz", "ausfuehrung_id"], name="werkbankkonflikt_einmal"
            )
        ]


class WerkbankVerbundmitglied(models.Model):
    """Weiteres Repository eines Auftrags (Zielverbund, kipm-werkbank/2, KIPM-36): eine
    Projektbindung derselben Werkbank neben dem Ziel der Zuweisung. Fred legt es fest; jede
    Änderung erhöht die Zuweisungsfassung und hebt die Freigabe auf."""

    zuweisung = models.ForeignKey(
        WerkbankZuweisung, on_delete=models.CASCADE, related_name="verbund"
    )
    projektbindung = models.ForeignKey(
        WerkbankProjektbindung, on_delete=models.PROTECT, related_name="verbund_mitgliedschaften"
    )
    reihenfolge = models.PositiveIntegerField(default=1)
    angelegt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["reihenfolge", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["zuweisung", "projektbindung"], name="verbundmitglied_einmal"
            )
        ]


#: Technische Zustände einer Ausführung, in denen sie als aktiv gilt (Vertrag, Technischer Zustand).
AUSFUEHRUNG_AKTIV = (
    "plant",
    "laeuft",
    "wartet_antwort",
    "wartet_freigabe",
    "fehler",
    "unklar",
    "offline",
    "halt_angefordert",
    "angehalten",
    "abbruch_angefordert",
    "abschluss_gemeldet",
)


class WerkbankAusfuehrung(models.Model):
    """D. Eine technische Ausführung eines Auftrags auf einer Werkbank."""

    AKTIVE_ZUSTAENDE = AUSFUEHRUNG_AKTIV
    ZUSTAENDE = [(z, z) for z in (*AUSFUEHRUNG_AKTIV, "abgebrochen", "abgeschlossen", "beendet")]
    HALT_ZWECKE = [
        ("", "kein Halt"),
        ("bearbeitung_aendern", "Bearbeitung ändern"),
        ("abbrechen", "Abbrechen"),
        ("kontext_veraltet", "Kontext veraltet"),
    ]

    ausfuehrung_id = models.UUIDField("Ausführung", default=uuid.uuid4, unique=True)
    auftrag = models.ForeignKey(Auftrag, on_delete=models.PROTECT, related_name="ausfuehrungen")
    revision = models.PositiveIntegerField()
    zuweisung = models.ForeignKey(
        WerkbankZuweisung, on_delete=models.PROTECT, related_name="ausfuehrungen"
    )
    zuweisung_version = models.PositiveIntegerField()
    projektbindung = models.ForeignKey(
        WerkbankProjektbindung, on_delete=models.PROTECT, related_name="ausfuehrungen"
    )
    projektbindung_version = models.PositiveIntegerField()
    snapshot = models.JSONField(default=dict)
    snapshot_sha256 = models.CharField(max_length=64)
    zustand = models.CharField(max_length=24, choices=ZUSTAENDE, default="plant")
    statusversion = models.PositiveIntegerField(default=0)
    # Bestätigte Planfassung; vor dem ersten Plan „vorplanung“ (Schrittschlüssel, Vertrag 4.5).
    planfassung = models.CharField(max_length=80, default="vorplanung")
    pakete = models.JSONField(default=list, blank=True)
    bedarf = models.JSONField(default=list, blank=True)
    nachweise = models.JSONField(default=list, blank=True)
    halt_zweck = models.CharField(max_length=24, choices=HALT_ZWECKE, blank=True, default="")
    halt_angefordert_am = models.DateTimeField(null=True, blank=True)
    halt_bestaetigt_am = models.DateTimeField(null=True, blank=True)
    abschluss_bestaetigt_am = models.DateTimeField(null=True, blank=True)
    angelegt_am = models.DateTimeField(auto_now_add=True)
    # Vertragsfassung der Übernahme; die Ausführung bleibt dabei (kipm-werkbank/2, KIPM-36).
    vertrag = models.CharField(
        max_length=32, default="kipm-werkbank/1", db_default="kipm-werkbank/1"
    )

    class Meta:
        constraints = [
            # Keine andere aktive Ausführung desselben Auftrags.
            models.UniqueConstraint(
                fields=["auftrag"],
                condition=models.Q(zustand__in=AUSFUEHRUNG_AKTIV),
                name="werkbankausfuehrung_eine_aktive_je_auftrag",
            )
        ]


class WerkbankOperation(models.Model):
    """F. Eine bekannte Operation der Werkbank samt gespeichertem Ausgang (Wiederholungsschutz,
    Schrittschlüssel und Versuche nach Vertrag 4.5)."""

    ARTEN = [("uebernehmen", "übernehmen"), ("schritt", "Schritt"), ("ereignis", "Ereignis")]
    KLAERUNG = [("ungeklaert", "nicht abschließend geklärt"), ("geklaert", "geklärt")]

    instanz = models.ForeignKey(
        WerkbankInstanz, on_delete=models.CASCADE, related_name="operationen"
    )
    operation_id = models.UUIDField()
    art = models.CharField(max_length=12, choices=ARTEN)
    nutzlast_sha256 = models.CharField(max_length=64)
    quelle = models.JSONField(default=dict, blank=True)
    ausfuehrung = models.ForeignKey(
        WerkbankAusfuehrung,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="operationen",
    )
    # Schrittschlüssel (mit ``ausfuehrung``) und Versuch; nur bei art „schritt“.
    planfassung = models.CharField(max_length=80, blank=True)
    paket = models.CharField(max_length=80, blank=True)
    phase = models.CharField(max_length=32, blank=True)
    position = models.PositiveIntegerField(null=True, blank=True)
    versuch_nr = models.PositiveIntegerField(null=True, blank=True)
    eingabe_sha256 = models.CharField(max_length=64, blank=True)
    klaerung = models.CharField(max_length=12, choices=KLAERUNG, default="ungeklaert")
    # Wie ein geklärter Versuch ausging: „erfolg“ oder „fehlschlag“ (nur der Fehlschlag erlaubt
    # einen neuen Versuch, Vertrag 4.5).
    ausgang_art = models.CharField(max_length=12, blank=True, default="")
    ausgang_status = models.PositiveSmallIntegerField(null=True, blank=True)
    ausgang = models.JSONField(default=dict, blank=True)
    angelegt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["instanz", "operation_id"], name="werkbankoperation_id_je_instanz"
            ),
            models.UniqueConstraint(
                fields=["ausfuehrung", "planfassung", "paket", "phase", "position", "versuch_nr"],
                condition=models.Q(art="schritt"),
                name="werkbankoperation_versuch_je_schritt",
            ),
            models.UniqueConstraint(
                fields=["ausfuehrung", "planfassung", "paket", "phase", "position"],
                condition=models.Q(art="schritt", klaerung="ungeklaert"),
                name="werkbankoperation_ein_ungeklaerter_versuch",
            ),
        ]


class WerkbankAktion(models.Model):
    """E. Eine menschliche Aktion von Fred; wirkt höchstens einmal (Vertrag 4.7)."""

    ARTEN = [
        (a, a)
        for a in (
            "antworten",
            "start_freigeben",
            "uebernahme_freigeben",
            "weiterbauen",
            "bearbeitung_beenden",
            "abbrechen",
        )
    ]
    ZUSTAENDE = [
        (z, z)
        for z in ("ausstehend", "angenommen", "ausgefuehrt", "veraltet", "fehlgeschlagen", "unklar")
    ]

    aktion_id = models.UUIDField("Aktion", default=uuid.uuid4, unique=True)
    ausfuehrung = models.ForeignKey(
        WerkbankAusfuehrung, on_delete=models.PROTECT, related_name="aktionen"
    )
    art = models.CharField(max_length=24, choices=ARTEN)
    revision = models.PositiveIntegerField()
    zuweisung_version = models.PositiveIntegerField()
    projektbindung_version = models.PositiveIntegerField()
    erwarteter_zustand = models.CharField(max_length=24)
    # Konkrete Frage, Schrittposition, Planfassung oder Kandidaten.
    ziel = models.JSONField(default=dict, blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    erstellt_am = models.DateTimeField(auto_now_add=True)
    zustand = models.CharField(max_length=14, choices=ZUSTAENDE, default="ausstehend")
    bearbeitungszustand = models.CharField(max_length=24, blank=True)
    ergebnis = models.JSONField(default=dict, blank=True)
    # Die Operation, die diese Aktion verwendet hat; jede Aktion nur einmal.
    operation = models.OneToOneField(
        WerkbankOperation, null=True, blank=True, on_delete=models.PROTECT, related_name="aktion"
    )


class WerkbankEreignis(models.Model):
    """G. Eine technische Rückmeldung der Werkbank, original aufbewahrt."""

    VERARBEITUNG = [
        ("offen", "offen"),
        ("angewendet", "angewendet"),
        ("historisch", "historisch quittiert"),
        ("abgelehnt", "abgelehnt"),
    ]

    instanz = models.ForeignKey(
        WerkbankInstanz, on_delete=models.CASCADE, related_name="ereignisse"
    )
    ereignis_id = models.UUIDField()
    art = models.CharField(max_length=32)
    ausfuehrung = models.ForeignKey(
        WerkbankAusfuehrung,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="ereignisse",
    )
    projektbindung = models.ForeignKey(
        WerkbankProjektbindung, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    sequenz = models.PositiveIntegerField()
    statusversion = models.PositiveIntegerField(null=True, blank=True)
    inhalt_sha256 = models.CharField(max_length=64)
    rueckmeldung = models.JSONField("Originalmeldung", default=dict, blank=True)
    operation = models.ForeignKey(
        WerkbankOperation, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    verarbeitung = models.CharField(max_length=12, choices=VERARBEITUNG, default="offen")
    empfangen_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["instanz", "ereignis_id"], name="werkbankereignis_id_je_instanz"
            ),
            models.UniqueConstraint(
                fields=["ausfuehrung", "sequenz"],
                condition=models.Q(ausfuehrung__isnull=False),
                name="werkbankereignis_sequenz_je_ausfuehrung",
            ),
        ]


class Lieferung(models.Model):
    """Unveränderliche, vom tatsächlichen Bearbeiter gemeldete technische Lieferung."""

    auftrag = models.ForeignKey(Auftrag, on_delete=models.PROTECT, related_name="lieferungen")
    revision_nr = models.PositiveIntegerField()
    lieferkennung = models.CharField(max_length=80)
    meldung = models.OneToOneField(Meldung, on_delete=models.PROTECT, related_name="lieferung")
    zusammenfassung = models.TextField()
    dateien = models.JSONField()
    pruefungen = models.JSONField()
    inhalt_sha256 = models.CharField(max_length=64)
    angelegt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["auftrag", "revision_nr", "lieferkennung", "inhalt_sha256"],
                name="lieferung_inhalt_einmal",
            )
        ]


class Lieferbedarf(models.Model):
    """Explizit technischer Bedarf genau einer Blockermeldung und ihrer Revision."""

    meldung = models.ForeignKey(Meldung, on_delete=models.PROTECT, related_name="lieferbedarf")
    lieferauftrag = models.ForeignKey(
        Auftrag, on_delete=models.PROTECT, related_name="lieferbedarfe"
    )
    lieferrevision = models.PositiveIntegerField()
    lieferkennung = models.CharField(max_length=80)
    nach_lieferung = models.PositiveBigIntegerField(default=0)
    erfuellt_durch = models.ForeignKey(
        Lieferung, null=True, blank=True, on_delete=models.PROTECT, related_name="erfuellte_bedarfe"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["meldung", "lieferauftrag", "lieferrevision", "lieferkennung"],
                name="lieferbedarf_je_blocker_einmal",
            )
        ]


class Lieferersatz(models.Model):
    """Von Fred bestätigte Zulassung, dass ein Verbraucher einen Lieferbedarf vom alten auf einen
    neuen Anbieter umstellt (KIPM-29). Gebunden an Verbraucherrevision, Meldung des
    Lieferblockers, Lieferkennung, beide Anbieterrevisionen und die konkrete Lieferung des neuen
    Anbieters mit Inhaltshash; Regeln in ``steuerung.lieferungen``."""

    verbraucher = models.ForeignKey(
        Auftrag, on_delete=models.PROTECT, related_name="lieferersatz_zulassungen"
    )
    revision_nr = models.PositiveIntegerField()
    meldung = models.ForeignKey(Meldung, on_delete=models.PROTECT, related_name="+")
    lieferkennung = models.CharField(max_length=80)
    alt_auftrag = models.ForeignKey(Auftrag, on_delete=models.PROTECT, related_name="+")
    alt_revision = models.PositiveIntegerField()
    neu_auftrag = models.ForeignKey(Auftrag, on_delete=models.PROTECT, related_name="+")
    neu_revision = models.PositiveIntegerField()
    lieferung = models.ForeignKey(Lieferung, on_delete=models.PROTECT, related_name="+")
    inhalt_sha256 = models.CharField(max_length=64)
    angewendet_meldung = models.ForeignKey(
        Meldung, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    angelegt_von_name = models.CharField(max_length=200)
    angelegt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["meldung", "lieferkennung"], name="lieferersatz_je_blocker_und_kennung"
            )
        ]

    def __str__(self) -> str:
        return self.nummer

    @property
    def nummer(self) -> str:
        return f"LE-{self.pk}"


class Stufenregel(models.Model):
    """Von Fred gespeicherte, befristete und widerrufbare Regel je Projekt und PC-Zugang der
    Planung (KIPM-31). Stufe A: fertig geplante Aufträge freigeben, Lieferkanten nachtragen.
    Stufe B: technische Entscheidungen mit geprüfter Fundstelle buchen. Regeln in
    ``steuerung.stufenregeln``."""

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="stufenregeln")
    zugang = models.ForeignKey(ChatBindung, on_delete=models.PROTECT, related_name="+")
    # KIPM-40 (F2): Aufträge ohne fred_sagte anlegen und planen; freigeben nur mit Stufe A.
    anlegen = models.BooleanField(default=False)
    stufe_a = models.BooleanField(default=False)
    stufe_b = models.BooleanField(default=False)
    masterspec_bezeichnung = models.CharField(max_length=200, blank=True)
    masterspec_sha256 = models.CharField(max_length=64, blank=True)
    gueltig_bis = models.DateTimeField()
    widerrufen_am = models.DateTimeField(null=True, blank=True)
    erteilt_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    erteilt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return self.nummer

    @property
    def nummer(self) -> str:
        return f"SR-{self.pk}"


class Planungsentscheid(models.Model):
    """Eine von der Planung mit Stufenregel gebuchte Entscheidung samt Fundstelle; je
    Blockademeldung höchstens einmal."""

    regel = models.ForeignKey(Stufenregel, on_delete=models.PROTECT, related_name="entscheide")
    entscheidung = models.OneToOneField(
        Entscheidung, on_delete=models.PROTECT, related_name="planungsentscheid"
    )
    zugang = models.ForeignKey(ChatBindung, on_delete=models.PROTECT, related_name="+")
    bereich = models.CharField(max_length=20)
    fundstelle = models.JSONField()
    auftrag = models.ForeignKey(
        Auftrag, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    meldung = models.OneToOneField(
        Meldung, null=True, blank=True, on_delete=models.PROTECT, related_name="planungsentscheid"
    )
    angelegt_am = models.DateTimeField(auto_now_add=True)
    widerrufen_am = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]


class Planungsfortsetzung(models.Model):
    """Die Planung setzt mit Stufenregel einen blockierten Auftrag nach Freds entschiedener E-n
    fort, ohne eine zweite Entscheidung zu buchen (KIPM-33); je Blockademeldung höchstens
    einmal."""

    regel = models.ForeignKey(Stufenregel, on_delete=models.PROTECT, related_name="fortsetzungen")
    zugang = models.ForeignKey(ChatBindung, on_delete=models.PROTECT, related_name="+")
    auftrag = models.ForeignKey(Auftrag, on_delete=models.PROTECT, related_name="+")
    meldung = models.OneToOneField(
        Meldung, on_delete=models.PROTECT, related_name="planungsfortsetzung"
    )
    entscheidung = models.ForeignKey(Entscheidung, on_delete=models.PROTECT, related_name="+")
    nachweis = models.JSONField(default=dict, blank=True)
    angelegt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


class Aktionsvorschlag(models.Model):
    """Von der Planung vorbereitete konkrete Aktion an einem Auftrag, gebunden an Revision und
    maßgebliche Meldung; wirkt erst mit Freds Bestätigung in der Oberfläche (Regeln in
    ``steuerung.auftragsaktionen``)."""

    WIEDERAUFNAHME = "wiederaufnahme"
    NEUSCHNITT = "neuschnitt"
    ARTEN = [(WIEDERAUFNAHME, "Wiederaufnahme"), (NEUSCHNITT, "Neuschnitt")]
    OFFEN = "OFFEN"
    AUSGEFUEHRT = "AUSGEFUEHRT"
    ABGELEHNT = "ABGELEHNT"
    VERALTET = "VERALTET"
    ZUSTAENDE = [
        (OFFEN, "offen"),
        (AUSGEFUEHRT, "bestätigt und ausgeführt"),
        (ABGELEHNT, "abgelehnt"),
        (VERALTET, "veraltet"),
    ]

    auftrag = models.ForeignKey(
        Auftrag, on_delete=models.PROTECT, related_name="aktionsvorschlaege"
    )
    art = models.CharField(max_length=16, choices=ARTEN)
    zustand = models.CharField(max_length=12, choices=ZUSTAENDE, default=OFFEN)
    erwartete_revision = models.PositiveIntegerField()
    meldung = models.ForeignKey(
        Meldung, null=True, blank=True, on_delete=models.PROTECT, related_name="aktionsvorschlaege"
    )
    entscheidung = models.ForeignKey(
        Entscheidung,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="aktionsvorschlaege",
    )
    text = models.TextField()
    plan = models.JSONField(default=dict, blank=True)
    vorgeschlagen_von_name = models.CharField(max_length=120)
    bindung = models.ForeignKey(
        ChatBindung,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="aktionsvorschlaege",
    )
    vorgeschlagen_am = models.DateTimeField(auto_now_add=True)
    bestaetigt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="bestaetigte_aktionen",
    )
    bestaetigt_am = models.DateTimeField(null=True, blank=True)
    ausgefuehrt_am = models.DateTimeField(null=True, blank=True)
    ergebnis_revision = models.PositiveIntegerField(null=True, blank=True)
    abgeschlossen_am = models.DateTimeField(null=True, blank=True)
    grund = models.TextField(blank=True)
    # Ausführung ohne Einzelbestätigung: die gespeicherte Vollmacht und der geprüfte Nachweis.
    vollmacht = models.ForeignKey(
        "Aktionsvollmacht",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="ausfuehrungen",
    )
    nachweis = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            # Je Blockademeldung höchstens eine Ausführung mit Vollmacht (auch bei Parallelität).
            models.UniqueConstraint(
                fields=["auftrag", "meldung"],
                condition=models.Q(vollmacht__isnull=False),
                name="vollmacht_einmal_je_meldung",
            )
        ]

    @property
    def nummer(self) -> str:
        return f"V-{self.pk}"


class Aktionsvollmacht(models.Model):
    """Von Fred in der Oberfläche erteilte, serverseitig geprüfte Vollmacht für einen technischen
    Standardfall (Regeln in ``steuerung.auftragsaktionen``). Kein Chattext ersetzt sie."""

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="vollmachten")
    aktion = models.CharField(max_length=16, choices=Aktionsvorschlag.ARTEN)
    ausfuehrende_bindung = models.ForeignKey(
        ChatBindung, on_delete=models.PROTECT, related_name="ausfuehrbare_vollmachten"
    )
    bearbeiter_bindung = models.ForeignKey(
        ChatBindung, on_delete=models.PROTECT, related_name="bearbeiter_vollmachten"
    )
    meldungsarten = models.JSONField(default=list)
    auftrag = models.ForeignKey(
        Auftrag, null=True, blank=True, on_delete=models.PROTECT, related_name="vollmachten"
    )
    entscheidung = models.ForeignKey(
        Entscheidung, null=True, blank=True, on_delete=models.PROTECT, related_name="vollmachten"
    )
    # Früher (Blockadenabgleich, Migration 0030), von keinem Code gelesen.
    automatik_meldung = models.ForeignKey(
        Meldung, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Optional: nur genau diese gemeldete Lieferung gilt als Nachweis.
    lieferung = models.ForeignKey(
        "Lieferung", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    gueltig_bis = models.DateTimeField()
    erteilt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="erteilte_vollmachten"
    )
    erteilt_am = models.DateTimeField(auto_now_add=True)
    widerrufen_am = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]

    @property
    def nummer(self) -> str:
        return f"VM-{self.pk}"

    @property
    def meldungsarten_text(self) -> str:
        return ", ".join(dict(Meldung.ARTEN).get(a, a) for a in self.meldungsarten)


class WerkbankChatDelegation(models.Model):
    """Vom Owner gespeicherte W1-Befugnis; weder Chattext noch eine neue Ownerrolle."""

    bindung = models.ForeignKey(
        ChatBindung, on_delete=models.PROTECT, related_name="werkbank_delegationen"
    )
    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="chat_delegationen")
    aussteller = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    revision = models.PositiveIntegerField(default=1)
    reserviert = models.JSONField(default=dict)
    widerrufen_am = models.DateTimeField(null=True, blank=True)
    angelegt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["bindung", "projekt"],
                condition=models.Q(widerrufen_am__isnull=True),
                name="eine_unwiderrufene_w1_delegation",
            )
        ]


class WerkbankChatDelegationsfassung(models.Model):
    """Unveraenderliche Fassung der ausdruecklich erteilten W1-Befugnis."""

    delegation = models.ForeignKey(
        WerkbankChatDelegation, on_delete=models.PROTECT, related_name="fassungen"
    )
    revision = models.PositiveIntegerField()
    aktionen = models.JSONField(default=list)
    ziele = models.JSONField(default=list)
    standard_ziel = models.PositiveIntegerField(null=True, blank=True)
    budget = models.JSONField(default=dict)
    gueltig_ab = models.DateTimeField()
    gueltig_bis = models.DateTimeField()
    widerrufen = models.BooleanField(default=False)
    angelegt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["delegation", "revision"], name="w1_delegation_fassung_eindeutig"
            )
        ]


class Pflegeregeln(models.Model):
    """Eine Fassung der Pflegeregeln: der kurze Eintrag für alle Projekte, den jeder Chat von
    KI-PM zuerst bekommt. Nur anhängend; es gilt die höchste Fassung. Ohne Zeile gilt der
    ausgelieferte Wortlaut als Fassung 1 (``steuerung/pflegeregeln.py``)."""

    fassung = models.PositiveIntegerField(unique=True)
    text = models.TextField()
    grund = models.CharField(max_length=300)
    akteur_name = models.CharField(max_length=120)
    erstellt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fassung"]
        verbose_name = "Pflegeregeln"
        verbose_name_plural = "Pflegeregeln"

    def __str__(self) -> str:
        return f"Pflegeregeln Fassung {self.fassung}"


# --- Testliste je Projekt (KIPM-50) -------------------------------------------------------------


class Test(models.Model):
    """Test über eine Nahtstelle des Projekts: eine Stelle, an der getrennt geprüfte Teile
    zusammenarbeiten. Nummer ``T-<n>`` je Projekt. „Gehört zu“ sind ``module``, ``arbeitsorte``
    und ``pfadmuster``; alle drei leer heißt ganzes Projekt. Ein Test wird nie gelöscht, sondern
    mit ``grund`` auf „nicht mehr gebraucht“ gesetzt. Regeln nur in ``steuerung/tests_liste.py``."""

    __test__ = False  # sonst hält pytest die Klasse in Testdateien für eine Testklasse

    AUTOMATISCH, VON_HAND = "automatisch", "hand"
    ARTEN = [(AUTOMATISCH, "automatisch"), (VON_HAND, "von Hand")]
    NEU, FAELLIG, LAEUFT, BESTANDEN, FEHLGESCHLAGEN, NICHT_MEHR_GEBRAUCHT = (
        "neu",
        "faellig",
        "laeuft",
        "bestanden",
        "fehlgeschlagen",
        "nicht_mehr_gebraucht",
    )
    # Wo ein automatischer Test läuft (KIPM-70); leer heißt: Testserver.
    SERVER, PC, BEIDES = "server", "pc", "beides"
    ORTE = [(SERVER, "Testserver"), (PC, "PC"), (BEIDES, "Testserver oder PC")]
    ZUSTAENDE = [
        (NEU, "neu"),
        (FAELLIG, "fällig"),
        (LAEUFT, "läuft"),
        (BESTANDEN, "bestanden"),
        (FEHLGESCHLAGEN, "fehlgeschlagen"),
        (NICHT_MEHR_GEBRAUCHT, "nicht mehr gebraucht"),
    ]

    projekt = models.ForeignKey(Projekt, on_delete=models.PROTECT, related_name="tests")
    nummer = models.PositiveIntegerField()
    name = models.CharField("Name", max_length=160)
    beschreibung = models.TextField("Beschreibung", blank=True)
    module = models.ManyToManyField(Modul, blank=True, related_name="tests")
    arbeitsorte = models.ManyToManyField(Arbeitsort, blank=True, related_name="tests")
    pfadmuster = models.JSONField("Pfadmuster", default=list, blank=True)
    # Befehl, oder bei einem Test von Hand die Schritte.
    ausfuehrung = models.TextField("Ausführung")
    art = models.CharField("Art", max_length=12, choices=ARTEN, default=AUTOMATISCH)
    ort = models.CharField("Läuft auf", max_length=8, choices=ORTE, blank=True, default="")
    # Warum der Test nur am PC läuft (Pflicht bei „PC“).
    ort_grund = models.CharField("Grund für den PC", max_length=300, blank=True, default="")
    zustand = models.CharField("Zustand", max_length=24, choices=ZUSTAENDE, default=NEU)
    # Warum der Test nicht mehr gebraucht wird.
    grund = models.TextField("Grund", blank=True)
    # Seit wann und wodurch der Test fällig ist (setzt Schritt 2, KIPM-51).
    faellig_seit = models.DateTimeField(null=True, blank=True)
    faellig_grund = models.CharField(max_length=200, blank=True)
    # Die letzte Änderung, die den Test fällig macht, auch wenn er es schon war (KIPM-70).
    geaendert_am = models.DateTimeField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=1)
    angelegt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["nummer"]
        constraints = [
            models.UniqueConstraint(fields=["projekt", "nummer"], name="test_je_projekt"),
        ]
        verbose_name = "Test"
        verbose_name_plural = "Tests"

    def __str__(self) -> str:
        return f"{self.kennung} {self.name}"

    @property
    def kennung(self) -> str:
        return f"T-{self.nummer}"


class Testlauf(models.Model):
    """Ein gemeldeter Lauf eines Tests: Zeitpunkt, Stand (Commit), Befehl, Ausgang und wer
    gemeldet hat. Nur anhängend. KI-PM führt keinen Test selbst aus; die Angaben stammen vom
    Meldenden (Schritt 3, KIPM-52)."""

    __test__ = False  # sonst hält pytest die Klasse in Testdateien für eine Testklasse

    LAEUFT, BESTANDEN, FEHLGESCHLAGEN = "laeuft", "bestanden", "fehlgeschlagen"
    AUSGAENGE = [
        (LAEUFT, "läuft"),
        (BESTANDEN, "bestanden"),
        (FEHLGESCHLAGEN, "fehlgeschlagen"),
    ]

    test = models.ForeignKey(Test, on_delete=models.PROTECT, related_name="laeufe")
    begonnen_am = models.DateTimeField(auto_now_add=True)
    beendet_am = models.DateTimeField(null=True, blank=True)
    stand = models.CharField("Stand (Commit)", max_length=80, blank=True)
    befehl = models.TextField("Befehl", blank=True)
    ausgang = models.CharField("Ausgang", max_length=16, choices=AUSGAENGE, default=LAEUFT)
    ausgabe = models.TextField("Ausgabe (Auszug)", blank=True)
    gemeldet_von = models.CharField("Gemeldet von", max_length=120)
    benutzer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="testlaeufe",
    )
    bindung = models.ForeignKey(
        ChatBindung, null=True, blank=True, on_delete=models.PROTECT, related_name="testlaeufe"
    )
    # Nur bei Läufen auf dem Testserver (KIPM-70): seine Kennung und was KI-PM dort abgeholt hat.
    laufkennung = models.CharField("Laufkennung", max_length=120, blank=True, default="")
    rueckgabe = models.IntegerField("Rückgabewert", null=True, blank=True)
    uebersprungen = models.JSONField("Übersprungene Tests", default=list, blank=True)
    # Anzahl der Tests, nicht der Einträge; leer heißt unbekannt.
    uebersprungen_zahl = models.PositiveIntegerField(null=True, blank=True)
    grund = models.CharField("Grund", max_length=300, blank=True, default="")
    # Was am Ergebnis stehen muss: nicht Ausgeführtes und was in der Kopie ersetzt wurde (KIPM-72).
    hinweise = models.JSONField("Hinweise", default=list, blank=True)
    # Der Lauf prüfte ``stand`` samt Änderungen, die in keinem Commit standen.
    ungesichert = models.BooleanField("Änderungen ohne Commit", default=False)
    abgeholt_am = models.DateTimeField("Abgeholt", null=True, blank=True)
    # Seit wann der Testdienst antwortet, diesen Lauf aber nicht kennt: Es kommt kein Ergebnis.
    dienst_fehlt_seit = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-begonnen_am", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["laufkennung"],
                condition=~models.Q(laufkennung=""),
                name="testlauf_laufkennung",
            ),
        ]
        verbose_name = "Testlauf"
        verbose_name_plural = "Testläufe"

    def __str__(self) -> str:
        return f"{self.test.kennung} {self.get_ausgang_display()} ({self.gemeldet_von})"

    @property
    def ort(self) -> str:
        return Test.SERVER if self.laufkennung else Test.PC
