"""Notifications push vers l'application mobile IMAN Atelier (Expo Push).

Chaque notification temps réel envoyée à un utilisateur (voir
crm/realtime.py#notifier_utilisateur) part aussi en push sur ses téléphones
enregistrés : c'est ce qui fait sonner le téléphone quand l'application est
fermée ou en arrière-plan. Le WebSocket, lui, ne sert que quand
l'application est ouverte.

Le texte de chaque notification est construit ici à partir du payload
(`evenement` + champs), pour que les vues n'aient rien à changer.

Canaux Android (créés par l'application, voir iman-mobile/src/notifications.ts) :
  - "iman-critique" : problèmes critiques — sirène sur le volume « alarme »,
                      passe outre le mode Ne pas déranger
  - "iman-messages" : messages et mentions de l'atelier — double « ping »
  - "iman-suivi"    : passations, validations, tâches, plannings, rapports — carillon
"""

import json
import logging
import threading
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)

EXPO_PUSH_URL = "https://exp.host/--/api/v2/push/send"

# Sons embarqués dans l'application (voir iman-mobile/assets/sons/). iOS lit
# le son demandé par la notification ; Android utilise celui du canal.
SON_PAR_CANAL = {"critique": "alerte.wav", "messages": "message.wav", "suivi": "suivi.wav"}
CANAL_ANDROID = {"critique": "iman-critique", "messages": "iman-messages", "suivi": "iman-suivi"}


def _ref(p):
    return p.get("dossier_reference") or ""


def decrire_notification(payload):
    """(titre, corps, canal, url) pour un payload de notification, ou None
    si l'événement ne doit pas sonner sur le téléphone."""
    e = payload.get("evenement")
    dossier_url = f"/atelier/{payload['dossier_id']}" if payload.get("dossier_id") else "/"

    if e == "message":
        return (
            f"{payload.get('auteur') or 'Nouveau message'} · {payload.get('dossier_titre') or _ref(payload)}",
            payload.get("texte") or "📎 Pièce jointe",
            "messages", dossier_url,
        )
    if e == "mention":
        return (
            f"{payload.get('auteur', '')} vous a mentionné · {_ref(payload)}",
            payload.get("texte", ""), "messages", dossier_url,
        )
    if e == "alerte_critique":
        return (f"⚠️ Problème critique · {_ref(payload)}", payload.get("titre", ""), "critique", dossier_url)
    if e == "passation_recue":
        return (
            f"🏀 Dossier transmis · {_ref(payload)}",
            f"{payload.get('auteur', '')} : {payload.get('consigne', '')}", "suivi", dossier_url,
        )
    if e == "passation_renvoyee":
        return (
            f"Passation renvoyée · {_ref(payload)}",
            f"{payload.get('par', '')} : {payload.get('motif', '')}", "suivi", dossier_url,
        )
    validation_url = f"/validation/{payload['demande_id']}" if payload.get("demande_id") else "/validations"
    if e == "validation_demandee":
        return (
            "✅ Validation demandée",
            f"{payload.get('demandeur', '')} : {payload.get('libelle') or _ref(payload)}", "suivi", validation_url,
        )
    if e == "validation_relancee":
        return (
            "🔔 Relance : validation en attente",
            f"{payload.get('demandeur', '')} attend votre retour : {payload.get('libelle') or _ref(payload)}", "suivi", validation_url,
        )
    if e == "validation_commentee":
        return (f"💬 {payload.get('par', '')} a commenté", payload.get("texte", ""), "messages", validation_url)
    if e == "validation_repondue":
        if payload.get("statut") == "APPROUVEE":
            return ("✅ Document validé", f"{payload.get('libelle') or ''} — par {payload.get('par', '')}".strip(" —"), "suivi", validation_url)
        return ("✏️ À corriger", f"{payload.get('par', '')} : {payload.get('commentaire') or payload.get('libelle') or ''}", "suivi", validation_url)
    if e == "tache_assignee":
        return ("📌 Nouvelle tâche", payload.get("titre", ""), "suivi", dossier_url)
    if e == "planning_soumis":
        return ("Planning soumis", f"{payload.get('commercial', '')} a soumis son planning", "suivi", "/")
    if e == "planning_valide":
        return ("Planning validé", "Votre planning de la semaine a été validé", "suivi", "/agenda")
    if e == "planning_a_revoir":
        return ("Planning à revoir", payload.get("commentaire", ""), "suivi", "/")
    if e == "rapport_genere":
        quoi = "mensuel" if payload.get("type") == "MENSUEL" else "de la semaine"
        return (f"📊 Votre rapport {quoi} est prêt", payload.get("periode", ""), "suivi", "/")
    if e == "objectif_fixe":
        return ("🎯 Objectif du mois fixé", f"{payload.get('mois', '')} : {payload.get('montant', '')} — à répartir par portefeuille", "suivi", "/")
    if e == "objectif_reparti":
        return ("🎯 Votre objectif du mois", f"{payload.get('mois', '')} : {payload.get('montant', '')}", "suivi", "/")
    return None


def _poster(messages, jetons_ids):
    """Envoi HTTP (hors du fil de la requête). Désactive les jetons que Expo
    déclare morts (application désinstallée, etc.)."""
    try:
        requete = urllib.request.Request(
            EXPO_PUSH_URL, data=json.dumps(messages).encode(),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        with urllib.request.urlopen(requete, timeout=10) as rep:
            resultat = json.loads(rep.read().decode() or "{}")
    except Exception as exc:  # réseau indisponible : la notif WebSocket reste
        logger.warning("Push Expo impossible : %s", exc)
        return
    from .models import AppareilMobile
    for ticket, appareil_id in zip(resultat.get("data") or [], jetons_ids):
        if ticket.get("status") == "error" and (ticket.get("details") or {}).get("error") == "DeviceNotRegistered":
            AppareilMobile.objects.filter(pk=appareil_id).update(actif=False)


def envoyer_push(user_id, payload):
    if not getattr(settings, "EXPO_PUSH_ACTIF", True):
        return
    description = decrire_notification(payload)
    if description is None:
        return
    titre, corps, canal, url = description
    from .models import AppareilMobile
    try:
        appareils = list(AppareilMobile.objects.filter(utilisateur_id=user_id, actif=True))
    except Exception as exc:  # ex. migration 0028 pas encore appliquée
        logger.warning("Push ignoré : %s", exc)
        return
    if not appareils:
        return
    messages = [
        {
            "to": a.jeton_expo,
            "title": titre[:120],
            "body": (corps or "")[:240],
            "data": {"url": url, "canal": canal, **{k: v for k, v in payload.items() if isinstance(v, (str, int, float, bool))}},
            "sound": SON_PAR_CANAL.get(canal, "default"),
            "channelId": CANAL_ANDROID.get(canal, "iman-suivi"),
            "priority": "high",
            "badge": 1,
        }
        for a in appareils
    ]
    threading.Thread(target=_poster, args=(messages, [a.id for a in appareils]), daemon=True).start()
