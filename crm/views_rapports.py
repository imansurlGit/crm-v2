"""Rapports commerciaux hebdomadaires et mensuels — API.

Les rapports sont générés automatiquement pour chaque portefeuille (chaque
commercial RIS / RCC / RCB) : le vendredi pour la semaine (du lundi au
samedi), le dernier jour du mois pour le mois — voir
crm/rapports.py#generer_rapports_dus. Ils sont pré-remplis depuis les dossiers
et le planning ; le commercial peut compléter ses observations et corriger
les lignes, et chacun peut les actualiser. Pas de circuit de visa.
"""

from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import LigneRapport, Rapport, RapportAction
from .permissions import voit_tout
from .rapports import generer_rapports_dus, preremplir
from .serializers import RapportSerializer


def peut_voir_rapport(user, rapport):
    return rapport.commercial_id == user.id or voit_tout(user)


def peut_modifier_rapport(user, rapport):
    """Le commercial du portefeuille, et la CDV / DG / admin."""
    return rapport.commercial_id == user.id or user.is_superuser or user.role in ("CDV", "DG", "ADCH", "ADMIN")


def _rapport(rapport_id):
    return get_object_or_404(Rapport.objects.select_related("commercial").prefetch_related("lignes__dossier"), pk=rapport_id)


@api_view(["GET"])
def lister_rapports(request):
    """GET /rapports/?type=&commercial=&etat=&annee= — un commercial ne voit
    que les siens ; DG/CDV/ASCOM/ADMIN voient ceux de toute l'équipe. Les
    rapports dus (vendredi, fin de mois) sont générés au passage."""
    user = request.user
    generer_rapports_dus()
    qs = Rapport.objects.select_related("commercial").prefetch_related("lignes")
    if not voit_tout(user):
        qs = qs.filter(commercial=user)
    p = request.query_params
    if p.get("type"):
        qs = qs.filter(type=p["type"])
    if p.get("commercial"):
        qs = qs.filter(commercial_id=p["commercial"])
    if p.get("annee"):
        qs = qs.filter(periode_debut__year=p["annee"])
    return Response(RapportSerializer(qs, many=True).data)


@api_view(["GET"])
def detail_rapport(request, rapport_id):
    rapport = _rapport(rapport_id)
    if not peut_voir_rapport(request.user, rapport):
        return Response({"detail": "Non autorisé."}, status=403)
    return Response(RapportSerializer(rapport).data)


def _decimal(valeur):
    try:
        return max(Decimal(str(valeur or 0)).quantize(Decimal("1")), Decimal("0"))
    except (InvalidOperation, ValueError):
        return Decimal("0")


@api_view(["PUT"])
def modifier_rapport(request, rapport_id):
    """PUT /rapports/<id>/modifier/ {observations_generales, lignes: [...]} —
    remplace toutes les lignes (le front envoie toujours la liste complète).
    Le commercial du portefeuille, la CDV ou la DG."""
    rapport = _rapport(rapport_id)
    if not peut_modifier_rapport(request.user, rapport):
        return Response({"detail": "Seul le commercial du portefeuille, la CDV ou la DG peut modifier ce rapport."}, status=403)

    lignes = request.data.get("lignes")
    with transaction.atomic():
        if "observations_generales" in request.data:
            rapport.observations_generales = request.data.get("observations_generales") or ""
            rapport.save()
        if isinstance(lignes, list):
            rapport.lignes.all().delete()
            nouvelles = []
            for i, l in enumerate(lignes, start=1):
                client = (l.get("client") or "").strip()
                if not client:
                    continue
                action = l.get("action") if l.get("action") in RapportAction.values else RapportAction.AUTRE
                nouvelles.append(LigneRapport(
                    rapport=rapport, ordre=i, client=client[:200], besoin=l.get("besoin") or "",
                    contact_id=l.get("contact") or None, dossier_id=l.get("dossier") or None, action=action,
                    montant_proforma=_decimal(l.get("montant_proforma")),
                    montant_facture=_decimal(l.get("montant_facture")),
                    commentaire=l.get("commentaire") or "",
                ))
            LigneRapport.objects.bulk_create(nouvelles)
    return Response(RapportSerializer(_rapport(rapport.id)).data)


@api_view(["POST"])
def preremplir_rapport(request, rapport_id):
    """POST /rapports/<id>/preremplir/ — actualise les lignes depuis les
    dossiers et le planning (remplace les lignes ; garde les observations)."""
    rapport = _rapport(rapport_id)
    if not peut_modifier_rapport(request.user, rapport):
        return Response({"detail": "Non autorisé."}, status=403)
    preremplir(rapport)
    rapport.actualise_le = timezone.now()
    rapport.save(update_fields=["actualise_le", "updated_at"])
    return Response(RapportSerializer(_rapport(rapport.id)).data)
