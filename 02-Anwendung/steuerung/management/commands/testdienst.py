"""Nahtstelle für ``kipm-testergebnisse`` (03-Server/skripte/testergebnisse.py, KIPM-70).

``projekte`` nennt die Projekte, für die beim Testserver gefragt wird. ``eintragen`` liest dessen
Antwort von der Standardeingabe und nennt als JSON, was daraus wurde; ``--gelesen`` ist die Unixzeit
unmittelbar vor der Frage.
"""

import datetime
import json
import sys

from django.core.management.base import BaseCommand, CommandError

from steuerung import testdienst
from steuerung.dienst import DienstFehler


class Command(BaseCommand):
    help = "Ergebnisse vom Testserver übernehmen"

    def add_arguments(self, parser):
        parser.add_argument("schritt", choices=("projekte", "eintragen"))
        parser.add_argument("--gelesen", type=int, help="Unixzeit vor der Frage")

    def handle(self, *args, schritt, gelesen=None, **optionen):
        if schritt == "projekte":
            self.stdout.write(" ".join(testdienst.projekte()))
            return
        zeit = datetime.datetime.fromtimestamp(gelesen, datetime.UTC) if gelesen else None
        try:
            zahl = testdienst.eintragen(sys.stdin.read(), gelesen_am=zeit)
        except DienstFehler as fehler:
            raise CommandError(str(fehler)) from fehler
        self.stdout.write(json.dumps(zahl))
