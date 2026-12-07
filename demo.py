#!/usr/bin/env python
"""Remplit la base avec le scénario de démo complet (l'histoire « Sahel Agro
SA » + un portefeuille de clients/dossiers réaliste, voir
crm/management/commands/peupler_demo.py pour le détail).

Nécessite que les comptes utilisateurs et les divisions existent déjà
(voir reset.py, qui ne les touche pas).

Usage : ./venv/Scripts/python.exe demo.py [--force]
"""
import os
import sys

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

import django  # noqa: E402

django.setup()

from django.core.management import call_command  # noqa: E402


def main():
    call_command("peupler_demo", force="--force" in sys.argv)


if __name__ == "__main__":
    main()
