#!/usr/bin/env python
"""Remplit la base avec le scénario de démo complet (l'histoire « Sahel Agro
SA » + un portefeuille de clients/dossiers réaliste, voir
crm/management/commands/peupler_demo.py pour le détail).

Nécessite que les comptes utilisateurs et les divisions existent déjà
(lancer equipe.py avant, la première fois).

Sans danger à laisser dans une Build Command Render (ex. sans accès Shell,
plan gratuit) : si les données de démo sont déjà là, ne relance pas le
scénario et ne fait pas échouer le déploiement — il faut passer --force
explicitement pour forcer un nouveau remplissage.

Usage : ./venv/Scripts/python.exe demo.py [--force]
"""
import os
import sys

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

import django  # noqa: E402

django.setup()

from django.core.management import call_command, CommandError  # noqa: E402


def main():
    try:
        call_command("peupler_demo", force="--force" in sys.argv)
    except CommandError as exc:
        print(f"(ignoré — {exc})")


if __name__ == "__main__":
    main()
