"""Page « Validations » : tout ce qui attend une action de l'utilisateur
connecté, en un seul appel.

GET /validations/ renvoie :
- a_valider : demandes de validation (BAT, maquette, devis…) dont il est le
  valideur — la DG voit toutes celles en attente ;
- passations : dossiers transmis à lui ou à sa division, à prendre en charge
  ou à renvoyer — la DG voit toutes celles en attente ;
- plannings : CDV → plannings soumis à valider ; commercial → ses plannings
  renvoyés « à revoir » ;
- a_corriger : ses demandes renvoyées pour modification (nouvelle version
  à déposer) ;
- mes_demandes : ses propres demandes de validation encore sans réponse ;
- total : nombre d'éléments qui attendent son action (sans mes_demandes),
  utilisé pour le compteur du menu.
"""

from datetime import timedelta
from decimal import Decimal

from django.db.models import Max, Prefetch, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import (
    ActivitePlanning, CommentaireValidation, CommentaireValidationType, DemandeStatut, DemandeValidation,
    DocumentCategorie, DocumentDossier, DossierHistorique, HistoriqueType, VersionValidation, Passation, PassationStatut, Planning, PlanningEtat,
)
from .permissions import ROLES_COMMERCIAL, peut_voir_dossier
from .realtime import diffuser_historique_dossier, notifier_utilisateur


def _nom(u):
    return u.nom_affiche() if u else None


def _client(dossier):
    c = dossier.contact
    return (c.organisation or c.nom_particulier) if c else None


def _dossier(d):
    return {"id": d.id, "reference": d.reference, "titre": d.titre, "client": _client(d)}


def _demande(v):
    return {
        "id": v.id,
        "dossier": _dossier(v.dossier),
        "libelle": v.libelle or (v.document.nom if v.document else "Validation"),
        "document": {"id": v.document.id, "nom": v.document.nom, "categorie": v.document.categorie} if v.document else None,
        "prestation": v.prestation.nom if v.prestation else None,
        "demandeur": _nom(v.demandeur),
        "valideur": _nom(v.valideur),
        "echeance": v.echeance,
        "created_at": v.created_at,
        "statut": v.statut,
        "commentaire": v.commentaire,
        "version": max([x.numero for x in v.versions.all()] or [1]),
    }


def _passation(p):
    return {
        "id": p.id,
        "dossier": _dossier(p.dossier),
        "auteur": _nom(p.auteur),
        "division_origine": p.division_origine.name if p.division_origine else None,
        "division_destination": p.division_destination.name if p.division_destination else None,
        "destinataire": _nom(p.destinataire),
        "consigne": p.consigne,
        "echeance": p.echeance,
        "created_at": p.created_at,
    }


def _planning(p, action):
    return {
        "id": p.id,
        "commercial": _nom(p.commercial),
        "semaine": p.semaine,
        "etat": p.etat,
        "etat_display": p.get_etat_display(),
        "soumis_le": p.soumis_le,
        "commentaire_cdv": p.commentaire_cdv,
        "activites": [
            {"jour": a.jour, "creneau": a.creneau, "creneau_display": a.get_creneau_display(),
             "type": a.type, "type_display": a.get_type_display(),
             "cible": a.cible or (str(a.contact) if a.contact else "")}
            for a in sorted(p.activites.all(), key=lambda a: (a.jour, a.creneau != "MATIN"))
        ],
        "action": action,
    }


DEMANDE_RELATIONS = ("dossier__contact", "document", "prestation", "demandeur", "valideur")


def _demandes(qs):
    return qs.select_related(*DEMANDE_RELATIONS).prefetch_related("versions")


@api_view(["GET"])
def mes_validations(request):
    user = request.user
    est_dg = user.is_superuser or user.role in ("DG", "ADMIN", "ADCH")
    est_cdv = user.role == "CDV"

    # Demandes de validation à donner
    a_valider = _demandes(DemandeValidation.objects.filter(statut=DemandeStatut.EN_ATTENTE))
    if not est_dg:
        a_valider = a_valider.filter(valideur_id=user.id)

    # Mes propres demandes encore sans réponse
    miennes = DemandeValidation.objects.filter(demandeur_id=user.id).exclude(valideur_id=user.id)
    mes_demandes = _demandes(miennes.filter(statut=DemandeStatut.EN_ATTENTE))
    # Renvoyées pour modification : à corriger en déposant une nouvelle version.
    a_corriger = _demandes(miennes.filter(statut=DemandeStatut.REFUSEE))

    # Passations à traiter (même règle que /dossiers/passations-en-attente/)
    passations = Passation.objects.filter(statut=PassationStatut.EN_ATTENTE).select_related(
        "dossier__contact", "auteur", "destinataire", "division_origine", "division_destination")
    if not (user.is_superuser or user.role in ("ADMIN", "DG")):
        condition = Q(destinataire_id=user.id)
        if user.division_id:
            condition |= Q(division_destination_id=user.division_id)
        passations = passations.filter(condition)

    # Plannings hebdomadaires
    plannings = []
    pq = Planning.objects.select_related("commercial").prefetch_related(
        Prefetch("activites", queryset=ActivitePlanning.objects.select_related("contact"))).order_by("-semaine")
    if est_cdv or user.is_superuser or user.role == "ADMIN":
        plannings += [_planning(p, "valider") for p in pq.filter(etat=PlanningEtat.SOUMIS)]
    if user.role in ROLES_COMMERCIAL:
        plannings += [_planning(p, "corriger") for p in pq.filter(commercial=user, etat=PlanningEtat.A_REVOIR)]

    data = {
        "a_valider": [_demande(v) for v in a_valider.order_by("echeance", "created_at")],
        "a_corriger": [_demande(v) for v in a_corriger.order_by("-created_at")],
        "passations": [_passation(p) for p in passations.order_by("echeance", "created_at")],
        "plannings": plannings,
        "mes_demandes": [_demande(v) for v in mes_demandes.order_by("echeance", "created_at")],
    }
    data["total"] = len(data["a_valider"]) + len(data["a_corriger"]) + len(data["passations"]) + len(plannings)
    return Response(data)


# ---------------------------------------------------------------------------
# Détail d'une demande de validation (page « document à valider »)
# ---------------------------------------------------------------------------

def _est_dg(user):
    return user.is_superuser or user.role in ("DG", "ADMIN", "ADCH")


def peut_voir_demande(user, demande):
    """Le demandeur, le valideur, la DG, et quiconque voit le dossier."""
    return bool(
        _est_dg(user) or demande.demandeur_id == user.id or demande.valideur_id == user.id
        or peut_voir_dossier(user, demande.dossier)
    )


def peut_voir_document_via_validation(user, document_id):
    """Un valideur doit pouvoir ouvrir le document qu'on lui soumet, même
    s'il ne voit pas le dossier (ex. la CG pour un devis)."""
    return DemandeValidation.objects.filter(
        Q(document_id=document_id) | Q(versions__document_id=document_id),
    ).filter(Q(valideur_id=user.id) | Q(demandeur_id=user.id)).exists()


def _taille(document):
    try:
        return document.fichier.size
    except (OSError, ValueError):
        return None


def _doc(document):
    if not document:
        return None
    nom_fichier = document.fichier.name or ""
    return {
        "id": document.id, "nom": document.nom, "categorie": document.categorie,
        "categorie_display": document.get_categorie_display(),
        "extension": nom_fichier.rsplit(".", 1)[-1].lower() if "." in nom_fichier else "",
        "taille": _taille(document), "created_at": document.created_at,
    }


def _detail(demande, user):
    d = demande.dossier
    est_dg = _est_dg(user)
    en_attente = demande.statut == DemandeStatut.EN_ATTENTE
    est_demandeur = demande.demandeur_id == user.id
    montant = (demande.prestation.montant if demande.prestation
               else sum((p.montant for p in d.prestations.all()), Decimal("0")))
    return {
        "id": demande.id,
        "libelle": demande.libelle or (demande.document.nom if demande.document else "Validation"),
        "statut": demande.statut,
        "statut_display": {"EN_ATTENTE": "En attente", "APPROUVEE": "Validé", "REFUSEE": "À corriger"}[demande.statut],
        "dossier": {**_dossier(d), "statut": d.get_statut_display()},
        "document": _doc(demande.document),
        "prestation": demande.prestation.nom if demande.prestation else None,
        "montant": montant,
        "demandeur": {"id": demande.demandeur_id, "nom": _nom(demande.demandeur)},
        "valideur": {"id": demande.valideur_id, "nom": _nom(demande.valideur)},
        "echeance": demande.echeance,
        "commentaire": demande.commentaire,
        "created_at": demande.created_at,
        "versions": [
            {"id": v.id, "numero": v.numero, "document": _doc(v.document), "auteur": _nom(v.auteur),
             "note": v.note, "created_at": v.created_at}
            for v in demande.versions.all()
        ],
        "commentaires": [
            {"id": c.id, "type": c.type, "type_display": c.get_type_display(), "auteur": _nom(c.auteur),
             "auteur_id": c.auteur_id, "texte": c.texte, "created_at": c.created_at}
            for c in demande.commentaires.all()
        ],
        "peut_decider": en_attente and (est_dg or demande.valideur_id == user.id),
        "peut_relancer": en_attente and est_demandeur,
        "peut_deposer_version": demande.statut != DemandeStatut.APPROUVEE and (est_demandeur or est_dg),
    }


def _charger(demande_id):
    return get_object_or_404(
        DemandeValidation.objects.select_related(*DEMANDE_RELATIONS).prefetch_related(
            "dossier__prestations",
            Prefetch("versions", queryset=VersionValidation.objects.select_related("document", "auteur")),
            Prefetch("commentaires", queryset=CommentaireValidation.objects.select_related("auteur")),
        ),
        pk=demande_id,
    )


@api_view(["GET"])
def detail_validation(request, demande_id):
    """GET /validations/<id>/"""
    demande = _charger(demande_id)
    if not peut_voir_demande(request.user, demande):
        return Response({"detail": "Non autorisé."}, status=403)
    return Response(_detail(demande, request.user))


@api_view(["POST"])
def commenter_validation(request, demande_id):
    """POST /validations/<id>/commentaires/ {texte}"""
    demande = _charger(demande_id)
    user = request.user
    if not peut_voir_demande(user, demande):
        return Response({"detail": "Non autorisé."}, status=403)
    texte = (request.data.get("texte") or "").strip()
    if not texte:
        return Response({"detail": "Le commentaire est vide."}, status=400)
    CommentaireValidation.objects.create(demande=demande, auteur=user, texte=texte)
    autre = demande.valideur_id if user.id == demande.demandeur_id else demande.demandeur_id
    if autre and autre != user.id:
        notifier_utilisateur(autre, {
            "evenement": "validation_commentee", "dossier_id": demande.dossier_id, "demande_id": demande.id,
            "libelle": demande.libelle, "par": user.get_full_name(), "texte": texte[:140],
        })
    return Response(_detail(_charger(demande_id), user))


@api_view(["POST"])
def relancer_validation(request, demande_id):
    """POST /validations/<id>/relancer/ — le demandeur relance le valideur."""
    demande = _charger(demande_id)
    user = request.user
    if demande.demandeur_id != user.id or demande.statut != DemandeStatut.EN_ATTENTE:
        return Response({"detail": "Seul le demandeur peut relancer une demande en attente."}, status=403)
    derniere = demande.commentaires.filter(type=CommentaireValidationType.RELANCE).order_by("-created_at").first()
    if derniere and timezone.now() - derniere.created_at < timedelta(hours=1):
        return Response({"detail": "Vous avez déjà relancé il y a moins d'une heure."}, status=400)
    CommentaireValidation.objects.create(demande=demande, auteur=user, type=CommentaireValidationType.RELANCE)
    notifier_utilisateur(demande.valideur_id, {
        "evenement": "validation_relancee", "dossier_id": demande.dossier_id, "dossier_reference": demande.dossier.reference,
        "demande_id": demande.id, "libelle": demande.libelle, "demandeur": user.get_full_name(),
    })
    return Response(_detail(_charger(demande_id), user))


@api_view(["POST"])
def nouvelle_version_validation(request, demande_id):
    """POST /validations/<id>/nouvelle-version/ (multipart : fichier, note) —
    après un renvoi pour modification (ou pour remplacer le fichier tant que
    ce n'est pas validé). La demande repasse « en attente » chez le valideur."""
    demande = _charger(demande_id)
    user = request.user
    if not (demande.demandeur_id == user.id or _est_dg(user)) or demande.statut == DemandeStatut.APPROUVEE:
        return Response({"detail": "Vous ne pouvez pas déposer de nouvelle version."}, status=403)
    fichier = request.FILES.get("fichier")
    if not fichier:
        return Response({"detail": "Le fichier est obligatoire."}, status=400)
    note = (request.data.get("note") or "").strip()
    precedente = demande.document
    numero = (demande.versions.aggregate(m=Max("numero"))["m"] or (1 if precedente else 0)) + 1
    if precedente and not demande.versions.exists():
        VersionValidation.objects.create(demande=demande, numero=1, document=precedente, auteur=demande.demandeur)
    base = (precedente.nom if precedente else demande.libelle or fichier.name).split(" (v")[0]
    document = DocumentDossier(
        dossier=demande.dossier, fichier=fichier, nom=f"{base} (v{numero})",
        categorie=precedente.categorie if precedente else DocumentCategorie.AUTRE, depose_par=user,
    )
    document.full_clean()
    document.save()
    VersionValidation.objects.create(demande=demande, numero=numero, document=document, auteur=user, note=note)
    CommentaireValidation.objects.create(
        demande=demande, auteur=user, type=CommentaireValidationType.NOUVELLE_VERSION, texte=note or f"Version {numero} déposée.",
    )
    demande.document = document
    demande.statut = DemandeStatut.EN_ATTENTE
    demande.save()
    historique = DossierHistorique.objects.create(
        dossier=demande.dossier, type=HistoriqueType.VALIDATION, auteur=user,
        description=f"Version {numero} de « {base} » déposée pour validation par {user.get_full_name()}.",
    )
    diffuser_historique_dossier(demande.dossier_id, historique)
    notifier_utilisateur(demande.valideur_id, {
        "evenement": "validation_demandee", "dossier_id": demande.dossier_id, "dossier_reference": demande.dossier.reference,
        "demande_id": demande.id, "libelle": f"{demande.libelle or base} — version {numero}", "demandeur": user.get_full_name(),
    })
    return Response(_detail(_charger(demande_id), user))
