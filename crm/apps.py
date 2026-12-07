from django.apps import AppConfig


class CrmConfig(AppConfig):
    name = 'crm'

    def ready(self):
        # Génération automatique des rapports (vendredi / fin de mois à 17 h).
        from .planificateur import demarrer, doit_demarrer
        if doit_demarrer():
            demarrer()
