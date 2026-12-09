#!/usr/bin/env python
"""Crée les divisions et les comptes employés de départ (mot de passe '1234'
pour les comptes nouvellement créés). Idempotent : relançable sans risque,
ne touche pas aux comptes déjà existants au-delà de les mettre à jour.

À lancer une seule fois sur une base neuve (ex. juste après le premier
déploiement Render, avant demo.py qui a besoin que ces comptes existent).

Usage : ./venv/Scripts/python.exe equipe.py
"""
import os

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

import django  # noqa: E402

django.setup()

from crm.models import Division, User  # noqa: E402


DIVISIONS = ["Direction Générale", "Comptabilité", "Marketing", "Numérique & Innovation", "Vente & Clientèle", "Production"]

EMPLOYEES = [
    ("dg@iman.ne", "Bello", "Aboubacar", "DG", "Direction Générale"),
    ("ad@iman.ne", "Rébecca", "", "ADCH", "Direction Générale"),
    ("compta@iman.ne", "Salamatou", "", "CG", "Comptabilité"),
    ("cdm@iman.ne", "Hadiza", "", "CDM", "Marketing"),
    ("spi@iman.ne", "Samira", "", "SPI", "Marketing"),
    ("crea3@iman.ne", "Mohammed", "", "GRAPHISTE", "Marketing"),
    ("crea4@iman.ne", "Yahouza", "", "GRAPHISTE", "Marketing"),
    ("cdn@iman.ne", "Ismael", "Issaka", "CDN", "Numérique & Innovation"),
    ("dev2@iman.ne", "Alker", "Soumana", "DEVELOPPEUR", "Numérique & Innovation"),
    ("dev3@iman.ne", "Amina", "Tinaou", "DEVELOPPEUR", "Numérique & Innovation"),
    ("rdw@iman.ne", "Anouar", "Sidi", "RDW", "Numérique & Innovation"),
    ("rsi@iman.ne", "A.Nasser", "Zossou", "RSI", "Numérique & Innovation"),
    ("cdv@iman.ne", "Aida", "", "CDV", "Vente & Clientèle"),
    ("ascom@iman.ne", "Habsatou", "", "ASCOM", "Vente & Clientèle"),
    ("rcb@iman.ne", "Virginie", "", "RCB", "Vente & Clientèle"),
    ("rcc@iman.ne", "Rahanatou", "", "RCC", "Vente & Clientèle"),
    ("ris@iman.ne", "Chamsya", "", "RIS", "Vente & Clientèle"),
]


def main():
    print("Divisions :")
    for nom in DIVISIONS:
        _, created = Division.objects.get_or_create(name=nom)
        print(f"  {'Créée' if created else 'Déjà présente'} : {nom}")

    print("\nComptes employés :")
    for email, first_name, last_name, role, division_name in EMPLOYEES:
        division = Division.objects.get(name=division_name)
        user, created = User.objects.update_or_create(
            email=email,
            defaults={
                "first_name": first_name,
                "last_name": last_name,
                "role": role,
                "division": division,
            },
        )
        if created:
            user.set_password("1234")
            user.save()
            print(f"  Créé : {email}")
        else:
            print(f"  Mis à jour : {email}")

    if not User.objects.filter(is_superuser=True).exists():
        User.objects.create_superuser(
            email="admin@iman.ne", password="1234", first_name="Admin", last_name="IMAN",
            role="ADMIN", division=Division.objects.get(name="Direction Générale"),
        )
        print("\nSuperutilisateur créé : admin@iman.ne (accès à /admin/, gestion des équipes)")
    else:
        print("\nUn superutilisateur existe déjà, aucun créé.")
    print("Terminé.")


if __name__ == "__main__":
    main()
