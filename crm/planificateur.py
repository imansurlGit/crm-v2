"""Planificateur intégré au serveur : génère les rapports dus (vendredi 17 h,
fin de mois 17 h — voir crm/rapports.py) sans tâche planifiée Windows.

Un fil d'exécution en arrière-plan vérifie toutes les 15 minutes. Il ne
démarre qu'avec le serveur (runserver, daphne), une seule fois, et jamais
pendant les tests ou les commandes de gestion. PLANIFICATEUR_ACTIF=0 dans
l'environnement le désactive (ex. si la commande `generer_rapports` est
planifiée ailleurs).
"""

import logging
import os
import sys
import threading

logger = logging.getLogger(__name__)
INTERVALLE_SECONDES = 15 * 60
_demarre = False


def doit_demarrer(argv=None):
    argv = argv or sys.argv
    if os.environ.get("PLANIFICATEUR_ACTIF", "1") != "1":
        return False
    programme = os.path.basename(argv[0]) if argv else ""
    if "daphne" in programme or "uvicorn" in programme or "gunicorn" in programme:
        return True
    if len(argv) > 1 and argv[1] == "runserver":
        # Avec le rechargement automatique, seul le processus enfant sert les requêtes.
        return os.environ.get("RUN_MAIN") == "true" or "--noreload" in argv
    return False


def _verifier():
    from django.db import close_old_connections

    from .rapports import generer_rapports_dus
    try:
        close_old_connections()
        crees = generer_rapports_dus()
        if crees:
            logger.info("%s rapport(s) généré(s) automatiquement.", len(crees))
    except Exception:  # le serveur ne doit jamais tomber à cause du planificateur
        logger.exception("Génération automatique des rapports impossible.")
    finally:
        close_old_connections()


def _boucle(arret):
    arret.wait(30)  # laisse le serveur finir de démarrer
    while not arret.is_set():
        _verifier()
        arret.wait(INTERVALLE_SECONDES)


def demarrer():
    global _demarre
    if _demarre:
        return
    _demarre = True
    arret = threading.Event()
    threading.Thread(target=_boucle, args=(arret,), name="planificateur-rapports", daemon=True).start()
    logger.info("Planificateur des rapports démarré (vérification toutes les 15 min).")
