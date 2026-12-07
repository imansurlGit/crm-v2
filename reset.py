#!/usr/bin/env python
"""Vide les données de démo : contacts, dossiers (et tout ce qui en dépend —
prestations, tâches, historique, documents, validations, interactions,
atelier…), agenda, plannings, rapports et objectifs.

Les comptes utilisateurs et les divisions ne sont PAS touchés.

Usage : ./venv/Scripts/python.exe reset.py
"""
import os

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

import django  # noqa: E402

django.setup()

from crm.models import Contact, Dossier, Evenement, ObjectifMensuel, Planning, Rapport, Tache  # noqa: E402


def main():
    nb_dossiers = Dossier.objects.count()
    nb_contacts = Contact.objects.count()

    # Le dossier verrouille son contact (PROTECT) : on efface les dossiers
    # avant les contacts — cascade sur tout le reste (prestations, tâches,
    # historique, documents, passations, validations, interactions,
    # messages et alertes d'atelier).
    Dossier.objects.all().delete()
    Contact.objects.all().delete()

    # Sans lien de cascade avec Dossier/Contact : à vider explicitement.
    Evenement.objects.all().delete()
    Planning.objects.all().delete()  # cascade sur ActivitePlanning
    Rapport.objects.all().delete()  # cascade sur LigneRapport
    ObjectifMensuel.objects.all().delete()  # cascade sur ObjectifPortefeuille
    Tache.objects.all().delete()  # tâches restantes éventuelles

    print(f"Supprimés : {nb_dossiers} dossier(s), {nb_contacts} contact(s) (et tout ce qui en dépendait).")
    print("Agenda, plannings, rapports et objectifs vidés.")
    print("Comptes utilisateurs et divisions conservés.")


if __name__ == "__main__":
    main()
