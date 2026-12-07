# Diffusion temps réel — poussée depuis les vues REST (pas de logique
# métier ici, juste l'envoi aux groupes Channels). Si le channel layer
# n'est pas configuré (ex. tests sans couche réseau), on ne fait rien
# plutôt que planter la requête HTTP qui a déclenché l'événement.

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer


def diffuser_atelier(dossier_id, payload):
    layer = get_channel_layer()
    if layer is None:
        return
    async_to_sync(layer.group_send)(f"atelier_{dossier_id}", {"type": "atelier.event", "payload": payload})


def notifier_utilisateur(user_id, payload):
    """Notification personnelle : WebSocket (application ouverte, web ou
    mobile) + push Expo (téléphone, même application fermée — voir
    crm/push.py)."""
    if not user_id:
        return
    from .push import envoyer_push
    envoyer_push(user_id, payload)
    layer = get_channel_layer()
    if layer is None:
        return
    async_to_sync(layer.group_send)(f"user_{user_id}", {"type": "notification.event", "payload": payload})


def notifier_utilisateurs(user_ids, payload):
    for user_id in user_ids:
        notifier_utilisateur(user_id, payload)


def diffuser_historique_dossier(dossier_id, historique):
    """Appelé depuis toutes les vues qui créent une DossierHistorique
    (passation, validation, changement de statut, suivi...) — le fil de
    l'atelier mélange messages et historique, voir crm/views.py#fil_atelier."""
    from .serializers import DossierHistoriqueSerializer
    diffuser_atelier(dossier_id, {"evenement": "historique", "historique": DossierHistoriqueSerializer(historique).data})
