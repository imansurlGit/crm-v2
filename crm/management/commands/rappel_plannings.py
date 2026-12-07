# Commande à lancer par cron le vendredi à 16h (ex. crontab :
# `0 16 * * 5 cd /chemin/vers/backend_v2 && venv/bin/python manage.py rappel_plannings`).
# Crée une tâche « Soumettre le planning » pour chaque commercial qui n'a
# pas encore soumis le planning de la semaine prochaine, et une tâche pour
# la CDV qui liste les retardataires.

from datetime import timedelta

from django.core.management.base import BaseCommand

from crm.models import Planning, PlanningEtat, Tache, User
from crm.permissions import ROLES_COMMERCIAL
from crm.views import lundi_de_la_semaine


class Command(BaseCommand):
    help = "Rappelle aux commerciaux en retard de soumettre leur planning de la semaine prochaine."

    def handle(self, *args, **options):
        from django.utils import timezone

        aujourdhui = timezone.localdate()
        semaine_prochaine = lundi_de_la_semaine(aujourdhui) + timedelta(days=7)

        commerciaux = User.objects.filter(role__in=ROLES_COMMERCIAL, is_active=True)
        soumis_ou_valide = set(
            Planning.objects.filter(
                semaine=semaine_prochaine, etat__in=(PlanningEtat.SOUMIS, PlanningEtat.VALIDE),
            ).values_list("commercial_id", flat=True)
        )
        retardataires = [c for c in commerciaux if c.id not in soumis_ou_valide]

        for commercial in retardataires:
            Tache.objects.create(
                titre=f"Soumettre le planning de la semaine du {semaine_prochaine.strftime('%d/%m/%Y')}",
                responsable=commercial, echeance=semaine_prochaine,
            )

        if retardataires:
            noms = ", ".join(c.get_full_name() for c in retardataires)
            titre = f"Plannings en retard ({semaine_prochaine.strftime('%d/%m')}) : {noms}"[:200]
            for cdv in User.objects.filter(role="CDV", is_active=True):
                Tache.objects.create(titre=titre, responsable=cdv, echeance=aujourdhui)

        self.stdout.write(self.style.SUCCESS(
            f"{len(retardataires)} commercial(aux) en retard pour la semaine du {semaine_prochaine} — tâches créées.",
        ))
