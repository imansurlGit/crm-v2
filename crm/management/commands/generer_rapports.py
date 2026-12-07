"""Génère les rapports dus : hebdomadaires (chaque vendredi) et mensuels
(dernier jour du mois), pour chaque portefeuille commercial.

    python manage.py generer_rapports

Les rapports sont aussi générés automatiquement dès qu'on ouvre la page
Rapports ; cette commande sert à les produire à l'heure exacte (à planifier
le vendredi et le dernier jour du mois, ex. avec le Planificateur de tâches
de Windows), ou à rattraper des semaines manquées.
"""

from django.core.management.base import BaseCommand

from crm.rapports import generer_rapports_dus


class Command(BaseCommand):
    help = "Génère les rapports hebdomadaires (vendredi) et mensuels (fin de mois) de chaque portefeuille."

    def handle(self, *args, **options):
        crees = generer_rapports_dus()
        if not crees:
            self.stdout.write("Aucun rapport à générer : tout est à jour.")
        for r in crees:
            self.stdout.write(f"  + {r}")
        self.stdout.write(self.style.SUCCESS(f"{len(crees)} rapport(s) généré(s)."))
