import re
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models
from django.db.models import Prefetch
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import viewsets
from rest_framework.decorators import api_view, authentication_classes
from rest_framework.response import Response
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .models import (
    ActivitePlanning, ActiviteType, AlerteAtelier, AlerteStatut, Contact, ContactStatut, ContactType, Creneau,
    DemandeStatut, DemandeValidation, DocumentDossier, Dossier, DossierHistorique, Division, Evenement, Gravite,
    HistoriqueType, Interaction, InteractionPieceJointe, InteractionType, LectureAtelier, MessageAtelier, Passation,
    PassationStatut, PieceJointeAtelier, Planning, PlanningEtat, Prestation, ReactionMessage, STATUTS_CLOS, STATUTS_REALISES, Tache,
    TypeEvenement, User, VersionValidation, CommentaireValidation, CommentaireValidationType,
)
from .auth_query import TELECHARGEMENT_AUTH
from .permissions import (
    ROLES_COMMERCIAL, atelier_participants, peut_voir_atelier, peut_voir_contact, peut_voir_dossier, voit_tout,
)
from .realtime import diffuser_atelier, diffuser_historique_dossier, notifier_utilisateur, notifier_utilisateurs
from .serializers import (
    ActivitePlanningSerializer, AlerteAtelierSerializer, ContactSerializer, DemandeValidationSerializer,
    DivisionSerializer, DocumentDossierSerializer, DossierHistoriqueSerializer, DossierSerializer,
    EmailTokenObtainPairSerializer, EvenementSerializer, InteractionSerializer, MessageAtelierSerializer,
    PassationSerializer, PersonneSerializer, PieceJointeAtelierSerializer, PlanningSerializer, PrestationSerializer,
    ReactionMessageSerializer, TacheSerializer, TokenRefreshAvecClaimsSerializer, UserSerializer,
)


# Authentification
class EmailTokenObtainPairView(TokenObtainPairView):
    serializer_class = EmailTokenObtainPairSerializer


class EmailTokenRefreshView(TokenRefreshView):
    serializer_class = TokenRefreshAvecClaimsSerializer


@api_view(["PATCH"])
def modifier_mon_profil(request):
    """PATCH /auth/profil/ — l'utilisateur connecté modifie son propre
    prénom/nom et/ou sa photo de profil (jamais son rôle ni sa division,
    réservés à la gestion des équipes). Le front doit ensuite renouveler son
    jeton (voir EmailTokenRefreshView) pour que le nom/la photo affichés
    partout se mettent à jour sans attendre la prochaine connexion."""
    user = request.user
    for champ in ("first_name", "last_name"):
        if champ in request.data:
            setattr(user, champ, request.data[champ])
    if "profile_picture" in request.FILES:
        user.profile_picture = request.FILES["profile_picture"]
    user.save()
    return Response(UserSerializer(user).data)


@api_view(["PUT"])
def changer_mon_mot_de_passe(request):
    """PUT /auth/mot-de-passe/ — l'utilisateur connecté change son propre
    mot de passe (l'ancien est requis)."""
    user = request.user
    ancien = request.data.get("ancien") or ""
    nouveau = request.data.get("nouveau") or ""
    if not user.check_password(ancien):
        return Response({"detail": "Mot de passe actuel incorrect."}, status=400)
    try:
        validate_password(nouveau, user=user)
    except DjangoValidationError as exc:
        return Response({"detail": " ".join(exc.messages)}, status=400)
    user.set_password(nouveau)
    user.save()
    return Response({"detail": "Mot de passe modifié."})


# Gestion des users
class UserViewSet(viewsets.ModelViewSet):
    queryset = User.objects.select_related("division").order_by("first_name", "last_name")
    serializer_class = UserSerializer


# Gestion des divisions
class DivisionViewSet(viewsets.ModelViewSet):
    queryset = Division.objects.all()
    serializer_class = DivisionSerializer


# Contacts — carnet de relations de l'agence

@api_view(["GET"])
def lister_contacts(request):
    """GET /contacts/ — les contacts visibles par l'utilisateur connecté
    (voir crm/permissions.py#peut_voir_contact). `?non_affectes=1` ne
    renvoie que les contacts sans commercial responsable (créés sans
    affectation, ex. par le CDM — voir étape 3)."""
    user = request.user
    contacts = Contact.objects.prefetch_related(
        "personnes", "interactions__pieces_jointes", "taches", "collaborateurs_autorises",
        *(f"dossiers__{r}" for r in DOSSIER_PREFETCH),
    )
    if request.query_params.get("non_affectes"):
        contacts = contacts.filter(commercial_responsable__isnull=True)
    if not voit_tout(user):
        contacts = [c for c in contacts if peut_voir_contact(user, c)]
    return Response(ContactSerializer(contacts, many=True).data)


@api_view(["GET"])
def detail_contact(request, contact_id):
    """GET /contacts/<contact_id>/ — un contact, avec ses interlocuteurs, ses
    dossiers, et des statistiques calculées ici (les échanges se notent
    désormais dans le dossier, plus sur le contact — voir
    docs/COMPTE_RENDU_BACKEND.md) : CA réalisé, nombre de dossiers par
    catégorie, dernière interaction (prise dans l'historique des dossiers) et
    client depuis."""
    contact = get_object_or_404(Contact, pk=contact_id)
    if not peut_voir_contact(request.user, contact):
        return Response({"detail": "Non autorisé."}, status=403)

    dossiers = list(contact.dossiers.prefetch_related("prestations", "historique__auteur").all())

    ca_realise = Decimal("0")
    nb_en_cours = nb_termines = nb_perdus = 0
    derniere_historique = None
    derniere_historique_dossier = None
    for d in dossiers:
        if categorie_ca(d) == "realise":
            ca_realise += sum((p.montant for p in d.prestations.all()), Decimal("0"))
        if d.statut == "TERMINE":
            nb_termines += 1
        elif d.statut == "ANNULEE":
            nb_perdus += 1
        else:
            nb_en_cours += 1
        for h in d.historique.all():
            if derniere_historique is None or h.created_at > derniere_historique.created_at:
                derniere_historique = h
                derniere_historique_dossier = d

    data = ContactSerializer(contact).data
    data["stats"] = {
        "ca_realise": ca_realise,
        "dossiers_total": len(dossiers),
        "dossiers_en_cours": nb_en_cours,
        "dossiers_termines": nb_termines,
        "dossiers_perdus": nb_perdus,
        "derniere_interaction": None if derniere_historique is None else {
            "date": derniere_historique.created_at,
            "auteur_name": derniere_historique.auteur.get_full_name() if derniere_historique.auteur else None,
            "type": derniere_historique.type,
            "type_display": derniere_historique.get_type_display(),
            "dossier_id": derniere_historique_dossier.id,
            "dossier_reference": derniere_historique_dossier.reference,
        },
        "client_depuis": min((d.created_at for d in dossiers), default=None),
    }
    return Response(data)


@api_view(["POST"])
def creer_contact(request):
    serializer = ContactSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    serializer.save(cree_par=request.user)
    return Response(serializer.data)


@api_view(["PUT"])
def modifier_contact(request, contact_id):
    contact = get_object_or_404(Contact, pk=contact_id)
    if not peut_voir_contact(request.user, contact):
        return Response({"detail": "Non autorisé."}, status=403)
    serializer = ContactSerializer(contact, data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    serializer.save()
    return Response(serializer.data)


@api_view(["POST"])
def definir_personnes(request, contact_id):
    """POST /contacts/<contact_id>/personnes/ — remplace toute la liste des
    personnes d'un contact : le front envoie toujours la liste complète
    souhaitée, donc on supprime les anciennes et on recrée celles-ci."""
    contact = get_object_or_404(Contact, pk=contact_id)
    if not peut_voir_contact(request.user, contact):
        return Response({"detail": "Non autorisé."}, status=403)
    contact.personnes.all().delete()
    for p in request.data:
        serializer = PersonneSerializer(data={**p, "contact": contact_id})
        serializer.is_valid(raise_exception=True)
        serializer.save()
    return Response(ContactSerializer(contact).data)


@api_view(["POST"])
def affecter_contact(request, contact_id):
    """POST /contacts/<contact_id>/affecter/ — affectation d'un contact pas
    encore affecté (sans commercial responsable, ex. créé par le CDM),
    réservée à la CDV et à l'ASCOM. Pour un contact déjà affecté, voir
    reaffecter_contact (direct, réservé à la DG et à la CDV)."""
    contact = get_object_or_404(Contact, pk=contact_id)
    user = request.user

    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
    if not (est_dg or user.role in ("CDV", "ASCOM")):
        return Response({"detail": "Seule la CDV ou l'ASCOM peut affecter un contact."}, status=403)
    if contact.commercial_responsable_id:
        return Response({"detail": "Ce contact est déjà affecté — utilisez la réaffectation."}, status=400)

    nouveau_id = request.data.get("commercial")
    if not nouveau_id:
        return Response({"detail": "Le commercial est obligatoire."}, status=400)
    nouveau = get_object_or_404(User, pk=nouveau_id)

    contact.commercial_responsable = nouveau
    contact.save()
    Interaction.objects.create(
        contact=contact, type=InteractionType.REAFFECTATION, auteur=user,
        resume=f"Affecté à {nouveau.get_full_name()} par {user.get_full_name()}.",
    )
    return Response(ContactSerializer(contact).data)


@api_view(["POST"])
def reaffecter_contact(request, contact_id):
    """POST /contacts/<contact_id>/reaffecter/ — réaffectation directe d'un
    contact déjà affecté, réservée à la DG et à la CDV."""
    contact = get_object_or_404(Contact, pk=contact_id)
    user = request.user

    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
    if not (est_dg or user.role == "CDV"):
        return Response({"detail": "Vous n'êtes pas autorisé à réaffecter ce contact."}, status=403)

    nouveau_id = request.data.get("commercial_souhaite")
    motif = request.data.get("motif", "")
    nouveau = get_object_or_404(User, pk=nouveau_id)

    ancien_nom = contact.commercial_responsable.get_full_name() if contact.commercial_responsable else "—"
    contact.commercial_responsable = nouveau
    contact.save()

    Interaction.objects.create(
        contact=contact,
        type=InteractionType.REAFFECTATION,
        auteur=user,
        resume=f"Réaffecté de {ancien_nom} à {nouveau.get_full_name()}. Motif : {motif}",
    )
    return Response(ContactSerializer(contact).data)


@api_view(["POST"])
def creer_interaction(request):
    """POST /interactions/creer/ — journalise une interaction (appel,
    WhatsApp, email, rencontre, réunion...) sur un contact. Si `date_relance`
    est renseignée et `creer_relance` n'est pas explicitement à faux, crée
    une tâche de relance pour le commercial du contact."""
    contact = get_object_or_404(Contact, pk=request.data.get("contact"))
    if not peut_voir_contact(request.user, contact):
        return Response({"detail": "Non autorisé."}, status=403)
    serializer = InteractionSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    serializer.save(auteur=request.user)

    date_relance = request.data.get("date_relance")
    creer_relance = str(request.data.get("creer_relance", "true")).lower() not in ("false", "0", "")
    if date_relance and creer_relance:
        Tache.objects.create(
            contact=contact, titre=f"Relance — {contact}",
            responsable=contact.commercial_responsable or request.user, echeance=date_relance,
        )
    return Response(serializer.data)


@api_view(["POST"])
def ajouter_pieces_jointes(request, interaction_id):
    """POST /interactions/<interaction_id>/pieces-jointes/ — joint un ou
    plusieurs fichiers à une interaction (plusieurs fichiers sous la même
    clé `fichiers` dans le multipart)."""
    interaction = get_object_or_404(Interaction, pk=interaction_id)
    fichiers = request.FILES.getlist("fichiers")
    for f in fichiers:
        piece = InteractionPieceJointe(
            interaction=interaction, fichier=f, nom_original=f.name, taille=f.size,
            type_mime=f.content_type or "", ajoute_par=request.user,
        )
        piece.full_clean()
        piece.save()
    return Response(InteractionSerializer(interaction).data)


@api_view(["GET"])
@authentication_classes(TELECHARGEMENT_AUTH)
def telecharger_piece_jointe(request, piece_id):
    """GET /interactions/pieces-jointes/<piece_id>/telecharger/ — stocké en
    privé (voir models.py#private_storage) : on vérifie l'accès au contact,
    ou au dossier si l'interaction en porte un (ex. un chef de division qui
    voit le dossier via une prestation mais pas le contact lui-même)."""
    piece = get_object_or_404(
        InteractionPieceJointe.objects.select_related("interaction__contact", "interaction__dossier"), pk=piece_id,
    )
    interaction = piece.interaction
    autorise = peut_voir_contact(request.user, interaction.contact) or (
        interaction.dossier_id and peut_voir_dossier(request.user, interaction.dossier)
    )
    if not autorise:
        return Response({"detail": "Non autorisé."}, status=403)
    return FileResponse(piece.fichier.open("rb"), as_attachment=True, filename=piece.nom_original or piece.fichier.name)


@api_view(["DELETE"])
def supprimer_piece_jointe(request, piece_id):
    """DELETE /interactions/pieces-jointes/<piece_id>/ — seuls l'auteur de
    l'interaction, la DG ou la CDV peuvent supprimer une pièce jointe."""
    piece = get_object_or_404(InteractionPieceJointe.objects.select_related("interaction__contact"), pk=piece_id)
    user = request.user
    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
    est_auteur = piece.interaction.auteur_id == user.id
    if not (est_dg or user.role == "CDV" or est_auteur):
        return Response({"detail": "Vous n'êtes pas autorisé à supprimer cette pièce jointe."}, status=403)
    piece.delete()
    return Response(status=204)


# Dossiers — affaires commerciales et partenariats

def generer_reference_dossier():
    annee = date.today().year
    dernier = Dossier.objects.filter(reference__startswith=f"DOS-{annee}-").order_by("-id").first()
    numero = int(dernier.reference.split("-")[-1]) + 1 if dernier else 1
    return f"DOS-{annee}-{numero:03d}"


# Relations chargées en lot pour les listes : sans cela, chaque dossier
# déclenche ~9 requêtes (prestations, historique, tâches, documents…).
DOSSIER_PREFETCH = (
    "prestations", "historique", "documents", "taches", "passations",
    "demandes_validation", "interactions__pieces_jointes",
)


def dossiers_precharges(qs=None):
    qs = qs if qs is not None else Dossier.objects.all()
    return qs.select_related("contact").prefetch_related(*DOSSIER_PREFETCH)


@api_view(["GET"])
def lister_dossiers(request):
    """GET /dossiers/ — les dossiers visibles par l'utilisateur connecté
    (voir crm/permissions.py#peut_voir_dossier)."""
    user = request.user
    dossiers = dossiers_precharges()
    if not voit_tout(user):
        dossiers = [d for d in dossiers if peut_voir_dossier(user, d)]
    return Response(DossierSerializer(dossiers, many=True).data)


@api_view(["GET"])
def detail_dossier(request, dossier_id):
    """GET /dossiers/<dossier_id>/ — un dossier, avec ses prestations (et
    leurs tâches), son historique et ses documents."""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    if not peut_voir_dossier(request.user, dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    return Response(DossierSerializer(dossier).data)


@api_view(["POST"])
def creer_dossier(request):
    """POST /dossiers/creer/ — le commercial qui crée le dossier en devient
    responsable par défaut ; la référence est générée automatiquement. Le
    commercial propriétaire (qui porte le CA, fixe) est pré-rempli à partir
    du commercial responsable du contact."""
    data = {**request.data}
    data.setdefault("responsable", request.user.id)
    data.setdefault("division", request.user.division_id)
    contact_id = data.get("contact")
    if contact_id:
        contact = get_object_or_404(Contact, pk=contact_id)
        data.setdefault("commercial_proprietaire", contact.commercial_responsable_id)
    serializer = DossierSerializer(data=data)
    serializer.is_valid(raise_exception=True)
    dossier = serializer.save(reference=generer_reference_dossier(), cree_par=request.user)
    DossierHistorique.objects.create(
        dossier=dossier, type=HistoriqueType.CREATION, auteur=request.user,
        description=f"Dossier créé par {request.user.get_full_name()}.",
    )
    return Response(DossierSerializer(dossier).data)


@api_view(["PUT"])
def modifier_dossier(request, dossier_id):
    """PUT /dossiers/<dossier_id>/modifier/ — rouvrir un dossier Terminé/
    Annulée (repasser à un statut non clos) est réservé à la DG/au CDV de
    la division."""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    user = request.user
    if not peut_voir_dossier(user, dossier):
        return Response({"detail": "Non autorisé."}, status=403)

    nouveau_statut = request.data.get("statut")
    if dossier.statut in STATUTS_CLOS and nouveau_statut and nouveau_statut not in STATUTS_CLOS:
        est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
        est_cdv_de_la_division = user.role in ("CDV", "CDM", "CDN", "VIP") and dossier.division_id == user.division_id
        if not (est_dg or est_cdv_de_la_division):
            return Response({"detail": "Seule la DG ou le CDV de la division peut rouvrir un dossier terminé/annulé."}, status=403)

    ancien_statut, ancienne_priorite, ancienne_categorie = dossier.statut, dossier.priorite, dossier.categorie
    serializer = DossierSerializer(dossier, data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    serializer.save()

    historiques = []
    if nouveau_statut and nouveau_statut != ancien_statut:
        historiques.append(DossierHistorique.objects.create(
            dossier=dossier, type=HistoriqueType.MODIFICATION, auteur=user,
            description=f"Statut changé de « {ancien_statut} » à « {nouveau_statut} ».",
        ))
    nouvelle_priorite = request.data.get("priorite")
    if nouvelle_priorite and nouvelle_priorite != ancienne_priorite:
        historiques.append(DossierHistorique.objects.create(
            dossier=dossier, type=HistoriqueType.MODIFICATION, auteur=user,
            description=f"Priorité changée de « {ancienne_priorite} » à « {nouvelle_priorite} ».",
        ))
    nouvelle_categorie = request.data.get("categorie")
    if nouvelle_categorie and nouvelle_categorie != ancienne_categorie:
        historiques.append(DossierHistorique.objects.create(
            dossier=dossier, type=HistoriqueType.MODIFICATION, auteur=user,
            description=f"Catégorie changée de « {ancienne_categorie} » à « {nouvelle_categorie} ».",
        ))
    for h in historiques:
        diffuser_historique_dossier(dossier.id, h)
    return Response(DossierSerializer(dossier).data)


@api_view(["POST"])
def archiver_dossier(request, dossier_id):
    """POST /dossiers/<dossier_id>/archiver/ — réservé aux dossiers déjà
    Terminé/Annulée."""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    if not peut_voir_dossier(request.user, dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    if dossier.statut not in STATUTS_CLOS:
        return Response({"detail": "Seul un dossier terminé ou annulé peut être archivé."}, status=400)
    dossier.archived = not dossier.archived
    dossier.save()
    return Response(DossierSerializer(dossier).data)


@api_view(["POST"])
def reaffecter_dossier(request, dossier_id):
    """POST /dossiers/<dossier_id>/reaffecter/ — réaffectation directe,
    réservée à la DG et au CDV de la division du dossier. Un autre
    commercial reprend le relais : responsable ET commercial_proprietaire
    changent tous les deux (contrairement à une passation, qui ne touche
    jamais le propriétaire)."""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    user = request.user

    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
    est_cdv_de_la_division = user.role in ("CDV", "CDM", "CDN", "VIP") and dossier.division_id == user.division_id
    if not (est_dg or est_cdv_de_la_division):
        return Response({"detail": "Vous n'êtes pas autorisé à réaffecter ce dossier."}, status=403)

    nouveau_id = request.data.get("responsable")
    motif = request.data.get("motif", "")
    nouveau = get_object_or_404(User, pk=nouveau_id)

    ancien_nom = dossier.responsable.get_full_name() if dossier.responsable else "—"
    dossier.responsable = nouveau
    dossier.commercial_proprietaire = nouveau
    dossier.save()

    historique = DossierHistorique.objects.create(
        dossier=dossier, type=HistoriqueType.MODIFICATION, auteur=user,
        description=f"Réaffecté de {ancien_nom} à {nouveau.get_full_name()}. Motif : {motif}",
    )
    diffuser_historique_dossier(dossier.id, historique)
    return Response(DossierSerializer(dossier).data)


@api_view(["POST"])
def ajouter_note_dossier(request, dossier_id):
    """POST /dossiers/<dossier_id>/historique/ — ajoute une note manuelle à
    l'historique du dossier."""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    if not peut_voir_dossier(request.user, dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    note = DossierHistorique.objects.create(
        dossier=dossier, type=HistoriqueType.NOTE, auteur=request.user, description=request.data.get("description", ""),
    )
    diffuser_historique_dossier(dossier.id, note)
    return Response(DossierHistoriqueSerializer(note).data)


@api_view(["POST"])
def ajouter_suivi_dossier(request, dossier_id):
    """POST /dossiers/<dossier_id>/suivi/ — compte-rendu de ce qui vient de
    se passer, pour le dossier entier ou pour une de ses prestations
    (`prestation` facultatif), avec une prochaine action elle aussi
    facultative. Si une prochaine action est renseignée, une vraie Tache
    est créée directement sur le dossier et visible dans les tâches de son
    responsable."""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    user = request.user
    if not peut_voir_dossier(user, dossier):
        return Response({"detail": "Non autorisé."}, status=403)

    prestation = None
    prestation_id = request.data.get("prestation")
    if prestation_id:
        prestation = get_object_or_404(Prestation, pk=prestation_id)
        if prestation.dossier_id != dossier.id:
            return Response({"detail": "Cette prestation n'appartient pas à ce dossier."}, status=400)

    compte_rendu = (request.data.get("compte_rendu") or "").strip()
    if not compte_rendu:
        return Response({"detail": "Le compte-rendu est obligatoire."}, status=400)

    prochaine_action = (request.data.get("prochaine_action") or "").strip()
    echeance = request.data.get("prochaine_action_echeance") or None
    responsable_id = request.data.get("prochaine_action_responsable") or user.id

    tache = None
    if prochaine_action:
        tache = Tache.objects.create(
            dossier=dossier, titre=prochaine_action, responsable_id=responsable_id, echeance=echeance,
        )

    suivi = DossierHistorique.objects.create(
        dossier=dossier, prestation=prestation, type=HistoriqueType.SUIVI, auteur=user, description=compte_rendu,
        prochaine_action=prochaine_action, prochaine_action_echeance=echeance,
        prochaine_action_responsable_id=responsable_id if prochaine_action else None, tache_creee=tache,
    )
    diffuser_historique_dossier(dossier.id, suivi)
    return Response(DossierHistoriqueSerializer(suivi).data)


@api_view(["POST"])
def creer_interaction_dossier(request, dossier_id):
    """POST /dossiers/<dossier_id>/interactions/creer/ — un échange (appel,
    email, message, rencontre) consigné sur le dossier : objet, résumé, et
    pièces jointes (plusieurs fichiers sous la clé `fichiers`, multipart).
    `contact` est repris automatiquement du dossier."""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    user = request.user
    if not peut_voir_dossier(user, dossier):
        return Response({"detail": "Non autorisé."}, status=403)

    objet = (request.data.get("objet") or "").strip()
    resume = (request.data.get("resume") or "").strip()
    if not objet or not resume:
        return Response({"detail": "L'objet et le résumé sont obligatoires."}, status=400)

    interaction = Interaction.objects.create(
        dossier=dossier, contact=dossier.contact, type=request.data.get("type", InteractionType.AUTRE),
        auteur=user, objet=objet, resume=resume,
    )
    for f in request.FILES.getlist("fichiers"):
        piece = InteractionPieceJointe(
            interaction=interaction, fichier=f, nom_original=f.name, taille=f.size,
            type_mime=f.content_type or "", ajoute_par=user,
        )
        piece.full_clean()
        piece.save()
    return Response(InteractionSerializer(interaction).data)


@api_view(["POST"])
def creer_prestation(request, dossier_id):
    """POST /dossiers/<dossier_id>/prestations/creer/"""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    if not peut_voir_dossier(request.user, dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    serializer = PrestationSerializer(data={**request.data, "dossier": dossier_id})
    serializer.is_valid(raise_exception=True)
    serializer.save()
    return Response(serializer.data)


@api_view(["PUT"])
def modifier_prestation(request, prestation_id):
    prestation = get_object_or_404(Prestation.objects.select_related("dossier"), pk=prestation_id)
    if not peut_voir_dossier(request.user, prestation.dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    serializer = PrestationSerializer(prestation, data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    serializer.save()
    return Response(serializer.data)


@api_view(["DELETE"])
def supprimer_prestation(request, prestation_id):
    prestation = get_object_or_404(Prestation.objects.select_related("dossier"), pk=prestation_id)
    if not peut_voir_dossier(request.user, prestation.dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    prestation.delete()
    return Response(status=204)


@api_view(["GET"])
def lister_taches(request):
    """GET /taches/ — tâches réellement personnelles (sans dossier NI
    contact) : la DG voit tout, un CDV voit celles de sa division, les
    autres voient les leurs. Les tâches rattachées à un dossier ou à un
    contact restent visibles via celui-ci (voir lister_dossiers/detail_contact)
    — cet endpoint ne sert que les tâches libres."""
    user = request.user
    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
    qs = Tache.objects.filter(dossier__isnull=True, contact__isnull=True)
    if not est_dg:
        if user.role in ("CDV", "CDM", "CDN", "VIP"):
            qs = qs.filter(responsable__division_id=user.division_id)
        else:
            qs = qs.filter(responsable=user)
    return Response(TacheSerializer(qs, many=True).data)


@api_view(["POST"])
def creer_tache_libre(request):
    """POST /taches/creer/ — tâche personnelle, sans dossier ni prestation ;
    le responsable est le créateur par défaut."""
    data = {**request.data}
    data.setdefault("responsable", request.user.id)
    serializer = TacheSerializer(data=data)
    serializer.is_valid(raise_exception=True)
    tache = serializer.save()
    notifier_tache_assignee(tache, request.user)
    return Response(serializer.data)


def notifier_tache_assignee(tache, auteur):
    """Prévient le responsable d'une tâche qu'on vient de lui confier (pas
    quand on se l'attribue soi-même)."""
    if tache.responsable_id and tache.responsable_id != auteur.id:
        notifier_utilisateur(tache.responsable_id, {
            "evenement": "tache_assignee", "tache_id": tache.id, "titre": tache.titre,
            "dossier_id": tache.dossier_id, "auteur": auteur.get_full_name(),
            "echeance": str(tache.echeance) if tache.echeance else "",
        })


@api_view(["POST"])
def creer_tache_dossier(request, dossier_id):
    """POST /dossiers/<dossier_id>/taches/creer/ — une tâche est toujours
    rattachée au dossier (jamais à une prestation précise, voir modèle)."""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    if not peut_voir_dossier(request.user, dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    serializer = TacheSerializer(data={**request.data, "dossier": dossier_id})
    serializer.is_valid(raise_exception=True)
    tache = serializer.save()
    notifier_tache_assignee(tache, request.user)
    return Response(serializer.data)


@api_view(["PUT"])
def modifier_tache(request, tache_id):
    """PUT /taches/<tache_id>/modifier/ — réservé au responsable de la
    tâche, à la DG, ou au CDV de la division du dossier (ou de la tâche,
    si elle est libre)."""
    tache = get_object_or_404(Tache.objects.select_related("dossier", "responsable"), pk=tache_id)
    user = request.user
    dossier = tache.dossier

    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
    division_concernee = dossier.division_id if dossier else (tache.responsable.division_id if tache.responsable_id else None)
    est_cdv_de_la_division = user.role in ("CDV", "CDM", "CDN", "VIP") and division_concernee == user.division_id
    est_responsable = tache.responsable_id == user.id
    if not (est_dg or est_cdv_de_la_division or est_responsable):
        return Response({"detail": "Vous n'êtes pas autorisé à modifier cette tâche."}, status=403)

    serializer = TacheSerializer(tache, data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    serializer.save()
    return Response(serializer.data)


@api_view(["DELETE"])
def supprimer_tache(request, tache_id):
    """DELETE /taches/<tache_id>/ — même règle que modifier_tache."""
    tache = get_object_or_404(Tache.objects.select_related("dossier", "responsable"), pk=tache_id)
    user = request.user
    dossier = tache.dossier
    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
    division_concernee = dossier.division_id if dossier else (tache.responsable.division_id if tache.responsable_id else None)
    est_cdv_de_la_division = user.role in ("CDV", "CDM", "CDN", "VIP") and division_concernee == user.division_id
    est_responsable = tache.responsable_id == user.id
    if not (est_dg or est_cdv_de_la_division or est_responsable):
        return Response({"detail": "Vous n'êtes pas autorisé à supprimer cette tâche."}, status=403)
    tache.delete()
    return Response(status=204)


@api_view(["POST"])
def deposer_document_dossier(request, dossier_id):
    """POST /dossiers/<dossier_id>/documents/ — dépose un document (devis,
    contrat, facture...) sur un dossier."""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    if not peut_voir_dossier(request.user, dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    fichier = request.FILES.get("fichier")
    document = DocumentDossier(
        dossier=dossier, fichier=fichier, nom=request.data.get("nom") or fichier.name,
        categorie=request.data.get("categorie", "AUTRE"), depose_par=request.user,
    )
    document.full_clean()
    document.save()
    return Response(DocumentDossierSerializer(document).data)


@api_view(["GET"])
@authentication_classes(TELECHARGEMENT_AUTH)
def telecharger_document_dossier(request, document_id):
    """GET /dossiers/documents/<document_id>/telecharger/ — même règle de
    visibilité que le dossier porteur."""
    from .views_validations import peut_voir_document_via_validation
    document = get_object_or_404(DocumentDossier.objects.select_related("dossier"), pk=document_id)
    if not (peut_voir_dossier(request.user, document.dossier)
            or peut_voir_document_via_validation(request.user, document.id)):
        return Response({"detail": "Non autorisé."}, status=403)
    # Le nom affiché n'a pas toujours d'extension : on reprend celle du fichier.
    nom = document.nom or document.fichier.name
    extension = document.fichier.name.rsplit(".", 1)[-1] if "." in document.fichier.name else ""
    if extension and not nom.lower().endswith(f".{extension.lower()}"):
        nom = f"{nom}.{extension}"
    # ?apercu=1 : affichage dans le navigateur (aperçu PDF/image) plutôt que téléchargement.
    return FileResponse(document.fichier.open("rb"), as_attachment=not request.query_params.get("apercu"), filename=nom)


@api_view(["DELETE"])
def supprimer_document_dossier(request, document_id):
    document = get_object_or_404(DocumentDossier.objects.select_related("dossier"), pk=document_id)
    if not peut_voir_dossier(request.user, document.dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    document.delete()
    return Response(status=204)


# Passation — « passer la balle » à une autre division, sans approbation :
# prise en charge directe ou renvoi (motif obligatoire).

def peut_transmettre(user, dossier):
    """Celui qui a la balle : DG, ASCOM, CDV de la division actuelle, ou le
    responsable actuel du dossier."""
    return bool(
        user.is_superuser or user.role in ("ADMIN", "DG", "ASCOM")
        or (user.role == "CDV" and dossier.division_id == user.division_id)
        or dossier.responsable_id == user.id
    )


def peut_traiter_passation(user, passation):
    """Prendre en charge ou renvoyer : la DG, ou la division destinataire
    (son chef, ou le destinataire nommément visé)."""
    return bool(
        user.is_superuser or user.role in ("ADMIN", "DG")
        or passation.destinataire_id == user.id
        or (user.role in ("CDV", "CDM", "CDN", "VIP") and passation.division_destination_id == user.division_id)
    )


@api_view(["POST"])
def transmettre_dossier(request, dossier_id):
    """POST /dossiers/<dossier_id>/transmettre/ — crée une passation vers
    une autre division (+ destinataire optionnel), avec consigne et
    échéance. Le dossier ne change de division/responsable qu'une fois pris
    en charge (voir prendre_en_charge_passation)."""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    user = request.user
    if not peut_transmettre(user, dossier):
        return Response({"detail": "Vous n'êtes pas autorisé à transmettre ce dossier."}, status=403)

    consigne = (request.data.get("consigne") or "").strip()
    if not consigne:
        return Response({"detail": "La consigne est obligatoire."}, status=400)

    passation = Passation.objects.create(
        dossier=dossier, division_origine=dossier.division,
        division_destination_id=request.data.get("division_destination"),
        destinataire_id=request.data.get("destinataire") or None,
        consigne=consigne, echeance=request.data.get("echeance") or None, auteur=user,
    )
    historique = DossierHistorique.objects.create(
        dossier=dossier, type=HistoriqueType.PASSATION, auteur=user,
        description=f"Transmis à la division {passation.division_destination.name if passation.division_destination else '—'}. Consigne : {consigne}",
    )
    diffuser_historique_dossier(dossier.id, historique)
    destinataires = [passation.destinataire_id] if passation.destinataire_id else [
        u.id for u in User.objects.filter(role__in=("CDV", "CDM", "CDN", "VIP"), division_id=passation.division_destination_id)
    ]
    notifier_utilisateurs(destinataires, {
        "evenement": "passation_recue", "dossier_id": dossier.id, "dossier_reference": dossier.reference,
        "consigne": consigne, "auteur": user.get_full_name(),
    })
    return Response(PassationSerializer(passation).data)


@api_view(["GET"])
def lister_passations_en_attente(request):
    """GET /dossiers/passations-en-attente/ — passations que l'utilisateur
    doit prendre en charge ou renvoyer (son destinataire direct, ou sa
    division) ; la DG voit tout."""
    user = request.user
    qs = Passation.objects.filter(statut=PassationStatut.EN_ATTENTE)
    if not (user.is_superuser or user.role in ("ADMIN", "DG")):
        qs = qs.filter(models.Q(destinataire_id=user.id) | models.Q(division_destination_id=user.division_id))
    return Response(PassationSerializer(qs, many=True).data)


@api_view(["POST"])
def prendre_en_charge_passation(request, passation_id):
    """POST /dossiers/passations/<passation_id>/prendre-en-charge/ — le
    dossier change de division/responsable au profit de celui qui prend en
    charge (ou du destinataire visé par la passation, si différent)."""
    passation = get_object_or_404(Passation.objects.select_related("dossier"), pk=passation_id)
    dossier = passation.dossier
    user = request.user
    if not peut_traiter_passation(user, passation):
        return Response({"detail": "Vous n'êtes pas autorisé à traiter cette passation."}, status=403)

    passation.statut = PassationStatut.PRISE_EN_CHARGE
    passation.save()

    nouveau_responsable = passation.destinataire or user
    dossier.division = passation.division_destination
    dossier.responsable = nouveau_responsable
    dossier.save()

    historique = DossierHistorique.objects.create(
        dossier=dossier, type=HistoriqueType.PASSATION, auteur=user,
        description=f"Pris en charge par {nouveau_responsable.get_full_name()} ({passation.division_destination.name if passation.division_destination else '—'}).",
    )
    diffuser_historique_dossier(dossier.id, historique)
    return Response(PassationSerializer(passation).data)


@api_view(["POST"])
def renvoyer_passation(request, passation_id):
    """POST /dossiers/passations/<passation_id>/renvoyer/ — motif
    obligatoire ; le dossier reste chez son responsable/division d'origine,
    la passation n'a jamais pris effet."""
    passation = get_object_or_404(Passation.objects.select_related("dossier"), pk=passation_id)
    dossier = passation.dossier
    user = request.user
    if not peut_traiter_passation(user, passation):
        return Response({"detail": "Vous n'êtes pas autorisé à traiter cette passation."}, status=403)

    motif = (request.data.get("motif_renvoi") or "").strip()
    if not motif:
        return Response({"detail": "Le motif du renvoi est obligatoire."}, status=400)

    passation.statut = PassationStatut.RENVOYEE
    passation.motif_renvoi = motif
    passation.save()

    historique = DossierHistorique.objects.create(
        dossier=dossier, type=HistoriqueType.PASSATION, auteur=user,
        description=f"Renvoyée par {user.get_full_name()}. Motif : {motif}",
    )
    diffuser_historique_dossier(dossier.id, historique)
    notifier_utilisateur(passation.auteur_id, {
        "evenement": "passation_renvoyee", "dossier_id": dossier.id, "dossier_reference": dossier.reference,
        "motif": motif, "par": user.get_full_name(),
    })
    return Response(PassationSerializer(passation).data)


# Demandes de validation — document (ou libellé libre) soumis à un valideur
# quelconque, avec une vraie logique d'approbation (contrairement à la
# Passation).

@api_view(["POST"])
def demander_validation(request, dossier_id):
    """POST /dossiers/<dossier_id>/demander-validation/"""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    user = request.user

    valideur_id = request.data.get("valideur")
    if not valideur_id:
        return Response({"detail": "Le valideur est obligatoire."}, status=400)

    demande = DemandeValidation.objects.create(
        dossier=dossier, document_id=request.data.get("document") or None,
        libelle=(request.data.get("libelle") or "").strip(),
        prestation_id=request.data.get("prestation") or None,
        demandeur=user, valideur_id=valideur_id, echeance=request.data.get("echeance") or None,
    )
    if demande.document_id:
        VersionValidation.objects.create(demande=demande, numero=1, document_id=demande.document_id, auteur=user)
    note = (request.data.get("note") or "").strip()
    if note:
        CommentaireValidation.objects.create(demande=demande, auteur=user, texte=note)
    historique = DossierHistorique.objects.create(
        dossier=dossier, type=HistoriqueType.VALIDATION, auteur=user,
        description=f"Validation demandée à {demande.valideur.get_full_name()}" + (f" — {demande.libelle}" if demande.libelle else "."),
    )
    diffuser_historique_dossier(dossier.id, historique)
    notifier_utilisateur(valideur_id, {
        "evenement": "validation_demandee", "dossier_id": dossier.id, "dossier_reference": dossier.reference,
        "libelle": demande.libelle, "demandeur": user.get_full_name(), "demande_id": demande.id,
    })
    return Response(DemandeValidationSerializer(demande).data)


@api_view(["GET"])
def lister_demandes_validation(request):
    """GET /dossiers/demandes-validation/ — demandes en attente de l'action
    du valideur connecté ; la DG voit toutes les demandes en attente."""
    user = request.user
    qs = DemandeValidation.objects.filter(statut=DemandeStatut.EN_ATTENTE)
    if not (user.is_superuser or user.role in ("ADMIN", "DG")):
        qs = qs.filter(valideur_id=user.id)
    return Response(DemandeValidationSerializer(qs, many=True).data)


@api_view(["POST"])
def repondre_demande_validation(request, demande_id):
    """POST /dossiers/demandes-validation/<demande_id>/repondre/ — réservé
    au valideur désigné (ou à la DG)."""
    demande = get_object_or_404(DemandeValidation.objects.select_related("dossier"), pk=demande_id)
    user = request.user
    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
    if not (est_dg or demande.valideur_id == user.id):
        return Response({"detail": "Vous n'êtes pas autorisé à répondre à cette demande."}, status=403)

    statut = request.data.get("statut")
    if statut not in (DemandeStatut.APPROUVEE, DemandeStatut.REFUSEE):
        return Response({"detail": "Statut invalide."}, status=400)
    if demande.statut != DemandeStatut.EN_ATTENTE:
        return Response({"detail": "Cette demande a déjà reçu une réponse."}, status=400)
    commentaire = (request.data.get("commentaire") or "").strip()
    if statut == DemandeStatut.REFUSEE and not commentaire:
        return Response({"detail": "Précisez ce qui doit être corrigé."}, status=400)
    demande.statut = statut
    demande.commentaire = commentaire or demande.commentaire
    demande.save()
    CommentaireValidation.objects.create(
        demande=demande, auteur=user, texte=commentaire,
        type=CommentaireValidationType.APPROUVEE if statut == DemandeStatut.APPROUVEE else CommentaireValidationType.A_CORRIGER,
    )

    quoi = demande.libelle or (demande.document.nom if demande.document else "")
    verbe = "validé" if statut == DemandeStatut.APPROUVEE else "renvoyé pour modification"
    historique = DossierHistorique.objects.create(
        dossier=demande.dossier, type=HistoriqueType.VALIDATION, auteur=user,
        description=(f"« {quoi} » {verbe} par {user.get_full_name()}." if quoi else f"Validation : {verbe} par {user.get_full_name()}.")
        + (f" {commentaire}" if commentaire else ""),
    )
    diffuser_historique_dossier(demande.dossier_id, historique)
    notifier_utilisateur(demande.demandeur_id, {
        "evenement": "validation_repondue", "dossier_id": demande.dossier_id, "statut": statut,
        "par": user.get_full_name(), "demande_id": demande.id, "libelle": quoi, "commentaire": commentaire,
    })
    return Response(DemandeValidationSerializer(demande).data)


# Agenda — événements + planning hebdomadaire, un seul module pour tous les profils

def peut_voir_evenement(user, evenement):
    """Visibilité réelle (pas juste un filtre d'affichage) : un agenda est une
    donnée personnelle partagée à l'échelle de l'entreprise, donc on filtre
    vraiment côté serveur plutôt que de tout renvoyer."""
    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
    est_cdv_de_sa_division = (
        user.role in ("CDV", "CDM", "CDN", "VIP")
        and evenement.createur and evenement.createur.division_id == user.division_id
    )
    return bool(
        est_dg
        or evenement.createur_id == user.id
        or evenement.participants.filter(pk=user.id).exists()
        or est_cdv_de_sa_division
    )


def calculer_conflits(date_, heure_debut, heure_fin, personnes_ids, exclure_id=None):
    """Événements non annulés couvrant ce jour (y compris les événements sur
    plusieurs jours), impliquant au moins une des mêmes personnes (créateur
    ou participant), dont le créneau chevauche celui proposé — renvoyé en
    avertissement, jamais en blocage."""
    qs = Evenement.objects.filter(annule=False, date__lte=date_).filter(
        models.Q(date_fin__gte=date_) | models.Q(date_fin__isnull=True, date=date_),
    ).exclude(heure_fin__lte=heure_debut).exclude(heure_debut__gte=heure_fin)
    if exclure_id:
        qs = qs.exclude(pk=exclure_id)
    qs = qs.filter(models.Q(createur_id__in=personnes_ids) | models.Q(participants__id__in=personnes_ids)).distinct()
    return list(qs)


@api_view(["GET"])
def lister_evenements(request):
    """GET /evenements/ — filtré par visibilité réelle + filtres de recherche
    (date_debut, date_fin, type, participant, utilisateur, division)."""
    user = request.user
    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")

    if est_dg:
        qs = Evenement.objects.all()
    else:
        est_cdv = user.role in ("CDV", "CDM", "CDN", "VIP")
        condition = models.Q(createur_id=user.id) | models.Q(participants__id=user.id)
        if est_cdv:
            condition |= models.Q(createur__division_id=user.division_id)
        qs = Evenement.objects.filter(condition).distinct()

    params = request.query_params
    if params.get("date_debut"):
        # Un événement est visible dans la fenêtre si sa plage [date, date_fin]
        # chevauche la fenêtre — pas seulement si son jour de début y est.
        qs = qs.filter(
            models.Q(date_fin__gte=params["date_debut"]) | models.Q(date_fin__isnull=True, date__gte=params["date_debut"]),
        )
    if params.get("date_fin"):
        qs = qs.filter(date__lte=params["date_fin"])
    if params.get("type"):
        qs = qs.filter(type=params["type"])
    if params.get("participant"):
        qs = qs.filter(participants__id=params["participant"])
    if params.get("utilisateur"):
        qs = qs.filter(createur_id=params["utilisateur"])
    if params.get("division"):
        qs = qs.filter(createur__division_id=params["division"])

    qs = qs.distinct().select_related("contact", "dossier").prefetch_related("participants")
    return Response(EvenementSerializer(qs, many=True).data)


@api_view(["GET"])
def detail_evenement(request, evenement_id):
    evenement = Evenement.objects.get(pk=evenement_id)
    if not peut_voir_evenement(request.user, evenement):
        return Response({"detail": "Non autorisé."}, status=403)
    return Response(EvenementSerializer(evenement).data)


@api_view(["POST"])
def creer_evenement(request):
    """POST /evenements/creer/ — le créateur est forcé côté serveur. Les
    conflits horaires éventuels sont renvoyés en avertissement, pas bloqués."""
    serializer = EvenementSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    evenement = serializer.save(createur=request.user)

    personnes_ids = [request.user.id] + list(evenement.participants.values_list("id", flat=True))
    conflits = calculer_conflits(evenement.date, evenement.heure_debut, evenement.heure_fin, personnes_ids, exclure_id=evenement.id)
    return Response({**EvenementSerializer(evenement).data, "conflits": EvenementSerializer(conflits, many=True).data})


@api_view(["PUT"])
def modifier_evenement(request, evenement_id):
    """PUT /evenements/<evenement_id>/modifier/ — sert aussi à « reporter »
    un événement (il suffit de changer date/heure_debut/heure_fin)."""
    evenement = Evenement.objects.get(pk=evenement_id)
    user = request.user
    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
    est_cdv_de_sa_division = user.role in ("CDV", "CDM", "CDN", "VIP") and evenement.createur_id and evenement.createur.division_id == user.division_id
    if not (est_dg or est_cdv_de_sa_division or evenement.createur_id == user.id):
        return Response({"detail": "Vous n'êtes pas autorisé à modifier cet événement."}, status=403)

    serializer = EvenementSerializer(evenement, data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    evenement = serializer.save()

    personnes_ids = [evenement.createur_id] + list(evenement.participants.values_list("id", flat=True)) if evenement.createur_id else list(evenement.participants.values_list("id", flat=True))
    conflits = calculer_conflits(evenement.date, evenement.heure_debut, evenement.heure_fin, personnes_ids, exclure_id=evenement.id)
    return Response({**EvenementSerializer(evenement).data, "conflits": EvenementSerializer(conflits, many=True).data})


@api_view(["POST"])
def annuler_evenement(request, evenement_id):
    """POST /evenements/<evenement_id>/annuler/ — bascule l'annulation (même
    principe que l'archivage d'un dossier) ; distinct de la suppression."""
    evenement = Evenement.objects.get(pk=evenement_id)
    user = request.user
    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
    est_cdv_de_sa_division = user.role in ("CDV", "CDM", "CDN", "VIP") and evenement.createur_id and evenement.createur.division_id == user.division_id
    if not (est_dg or est_cdv_de_sa_division or evenement.createur_id == user.id):
        return Response({"detail": "Vous n'êtes pas autorisé à annuler cet événement."}, status=403)
    evenement.annule = not evenement.annule
    evenement.save()
    return Response(EvenementSerializer(evenement).data)


@api_view(["DELETE"])
def supprimer_evenement(request, evenement_id):
    """DELETE /evenements/<evenement_id>/ — suppression définitive, plus
    restreinte que l'annulation : créateur, DG ou CDV de sa division."""
    evenement = get_object_or_404(Evenement, pk=evenement_id)
    user = request.user
    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
    est_cdv_de_sa_division = user.role in ("CDV", "CDM", "CDN", "VIP") and evenement.createur_id and evenement.createur.division_id == user.division_id
    if not (est_dg or est_cdv_de_sa_division or evenement.createur_id == user.id):
        return Response({"detail": "Vous n'êtes pas autorisé à supprimer cet événement."}, status=403)
    evenement.delete()
    return Response(status=204)


# Atelier — collaboration en temps réel autour d'un dossier. Le fil mélange
# messages et historique (passations, validations, changements de statut) ;
# chaque action pousse aussi un événement WebSocket (voir crm/realtime.py).

GRAVITE_ORDRE = {Gravite.CRITIQUE: 3, Gravite.AVERTISSEMENT: 2, Gravite.INFORMATION: 1}


def _plus_grave_alerte_ouverte(dossier):
    ouvertes = [a for a in dossier.alertes.all() if a.statut != AlerteStatut.RESOLUE]
    if not ouvertes:
        return None
    return max(ouvertes, key=lambda a: (GRAVITE_ORDRE.get(a.gravite, 0), a.created_at))


@api_view(["GET"])
def lister_ateliers(request):
    """GET /ateliers/ — un atelier par dossier visible, avec le nombre de
    messages non lus, le dernier message, et l'alerte ouverte la plus
    grave."""
    user = request.user
    lectures = {l.dossier_id: l.lu_le for l in LectureAtelier.objects.filter(utilisateur=user)}
    resultats = []
    # Tout est chargé en lot (sinon ~3 à 4 requêtes par dossier).
    dossiers = Dossier.objects.prefetch_related(
        "prestations", "passations",
        Prefetch("messages_atelier", queryset=MessageAtelier.objects.select_related("auteur").prefetch_related(
            "pieces_jointes", Prefetch("reactions", queryset=ReactionMessage.objects.select_related("utilisateur")))),
        Prefetch("alertes", queryset=AlerteAtelier.objects.select_related("auteur", "responsable")),
    )
    for dossier in dossiers:
        if not peut_voir_atelier(user, dossier):
            continue
        if dossier.statut in STATUTS_CLOS:
            # Clôturé : l'atelier reste consultable depuis la fiche dossier,
            # mais disparaît de la liste (voir aussi les vues d'écriture
            # ci-dessous, qui le passent en lecture seule).
            continue
        messages = list(dossier.messages_atelier.all())  # Meta.ordering = -created_at
        dernier = messages[0] if messages else None
        lu_le = lectures.get(dossier.id)
        non_lus = len([m for m in messages if lu_le is None or m.created_at > lu_le])
        alerte = _plus_grave_alerte_ouverte(dossier)
        resultats.append({
            "dossier": {"id": dossier.id, "reference": dossier.reference, "titre": dossier.titre},
            "non_lus": non_lus,
            "dernier_message": MessageAtelierSerializer(dernier).data if dernier else None,
            "alerte": AlerteAtelierSerializer(alerte).data if alerte else None,
        })
    return Response(resultats)


@api_view(["GET"])
def fil_atelier(request, dossier_id):
    """GET /dossiers/<dossier_id>/atelier/fil/?avant=&limite= — messages et
    historique mélangés, triés par date décroissante. `avant` (datetime
    ISO) et `limite` (défaut 30) permettent de charger la suite."""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    if not peut_voir_atelier(request.user, dossier):
        return Response({"detail": "Non autorisé."}, status=403)

    limite = int(request.query_params.get("limite", 30))
    avant = parse_datetime(request.query_params["avant"]) if request.query_params.get("avant") else None

    messages_qs = dossier.messages_atelier.select_related("auteur").prefetch_related(
        "pieces_jointes", Prefetch("reactions", queryset=ReactionMessage.objects.select_related("utilisateur")))
    historique_qs = dossier.historique.all()
    if avant:
        messages_qs = messages_qs.filter(created_at__lt=avant)
        historique_qs = historique_qs.filter(created_at__lt=avant)

    items = [
        {"type": "message", "created_at": m.created_at.isoformat(), "data": MessageAtelierSerializer(m).data}
        for m in messages_qs
    ] + [
        {"type": "historique", "created_at": h.created_at.isoformat(), "data": DossierHistoriqueSerializer(h).data}
        for h in historique_qs
    ]
    items.sort(key=lambda i: i["created_at"], reverse=True)
    return Response(items[:limite])


@api_view(["POST"])
def envoyer_message_atelier(request, dossier_id):
    """POST /dossiers/<dossier_id>/atelier/messages/ — texte et pièces
    jointes (plusieurs fichiers sous la clé `fichiers`, multipart)."""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    user = request.user
    if not peut_voir_atelier(user, dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    if dossier.statut in STATUTS_CLOS:
        return Response({"detail": "Ce dossier est clôturé — l'atelier est en lecture seule."}, status=400)

    texte = (request.data.get("texte") or "").strip()
    fichiers = request.FILES.getlist("fichiers")
    if not texte and not fichiers:
        return Response({"detail": "Le message est vide."}, status=400)

    message = MessageAtelier.objects.create(
        dossier=dossier, auteur=user, texte=texte,
        annonce=str(request.data.get("annonce", "")).lower() in ("true", "1"),
    )
    for f in fichiers:
        piece = PieceJointeAtelier(message=message, fichier=f, nom_original=f.name, taille=f.size, type_mime=f.content_type or "")
        piece.full_clean()
        piece.save()

    payload = MessageAtelierSerializer(message).data
    diffuser_atelier(dossier.id, {"evenement": "message", "message": payload})

    # @mentions ("@Prénom Nom") correspondant à un participant de l'atelier ;
    # les autres participants reçoivent une notification "message" (c'est ce
    # qui fait sonner l'application mobile, voir crm/push.py).
    participants = atelier_participants(dossier)
    mentionnes = [
        p.id for p in participants
        if texte and p.id != user.id and re.search(rf"@{re.escape(p.get_full_name())}\b", texte, re.IGNORECASE)
    ]
    notifier_utilisateurs(mentionnes, {
        "evenement": "mention", "dossier_id": dossier.id, "dossier_reference": dossier.reference,
        "auteur": user.get_full_name(), "texte": texte,
    })
    notifier_utilisateurs(
        [p.id for p in participants if p.id != user.id and p.id not in mentionnes],
        {
            "evenement": "message", "dossier_id": dossier.id, "dossier_reference": dossier.reference,
            "dossier_titre": dossier.titre, "auteur": user.get_full_name(), "texte": texte[:200],
            "annonce": message.annonce, "message_id": message.id,
        },
    )
    return Response(payload)


@api_view(["GET"])
@authentication_classes(TELECHARGEMENT_AUTH)
def telecharger_piece_jointe_atelier(request, piece_id):
    """GET /atelier/pieces-jointes/<piece_id>/telecharger/ — stocké en
    privé (voir models.py#private_storage), donc on vérifie ici l'accès à
    l'atelier avant de renvoyer le fichier."""
    piece = get_object_or_404(PieceJointeAtelier.objects.select_related("message__dossier"), pk=piece_id)
    if not peut_voir_atelier(request.user, piece.message.dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    return FileResponse(piece.fichier.open("rb"), as_attachment=True, filename=piece.nom_original or piece.fichier.name)


@api_view(["POST"])
def reagir_message(request, message_id):
    """POST /atelier/messages/<message_id>/reagir/ — réagir une seconde
    fois avec le même emoji retire la réaction."""
    message = get_object_or_404(MessageAtelier.objects.select_related("dossier"), pk=message_id)
    user = request.user
    if not peut_voir_atelier(user, message.dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    if message.dossier.statut in STATUTS_CLOS:
        return Response({"detail": "Ce dossier est clôturé — l'atelier est en lecture seule."}, status=400)

    emoji = request.data.get("emoji")
    if not emoji:
        return Response({"detail": "L'emoji est obligatoire."}, status=400)

    existante = ReactionMessage.objects.filter(message=message, utilisateur=user, emoji=emoji).first()
    if existante:
        existante.delete()
        action = "retiree"
    else:
        ReactionMessage.objects.create(message=message, utilisateur=user, emoji=emoji)
        action = "ajoutee"

    reactions = ReactionMessageSerializer(message.reactions.all(), many=True).data
    diffuser_atelier(message.dossier_id, {"evenement": "reaction", "message_id": message.id, "action": action, "reactions": reactions})
    return Response({"action": action, "reactions": reactions})


@api_view(["POST"])
def marquer_atelier_lu(request, dossier_id):
    """POST /dossiers/<dossier_id>/atelier/lu/"""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    if not peut_voir_atelier(request.user, dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    LectureAtelier.objects.update_or_create(utilisateur=request.user, dossier=dossier)
    return Response({"detail": "Atelier marqué comme lu."})


@api_view(["GET", "POST"])
def signaler_alerte(request, dossier_id):
    """GET /dossiers/<dossier_id>/atelier/alertes/ — alertes non résolues du
    dossier, de la plus grave à la moins grave. POST — signaler un nouveau
    problème."""
    dossier = get_object_or_404(Dossier, pk=dossier_id)
    user = request.user
    if not peut_voir_atelier(user, dossier):
        return Response({"detail": "Non autorisé."}, status=403)

    if request.method == "GET":
        ouvertes = [a for a in dossier.alertes.all() if a.statut != AlerteStatut.RESOLUE]
        ouvertes.sort(key=lambda a: (GRAVITE_ORDRE.get(a.gravite, 0), a.created_at), reverse=True)
        return Response(AlerteAtelierSerializer(ouvertes, many=True).data)

    if dossier.statut in STATUTS_CLOS:
        return Response({"detail": "Ce dossier est clôturé — l'atelier est en lecture seule."}, status=400)

    titre = (request.data.get("titre") or "").strip()
    if not titre:
        return Response({"detail": "Le titre est obligatoire."}, status=400)

    alerte = AlerteAtelier.objects.create(
        dossier=dossier, titre=titre, description=request.data.get("description", ""),
        gravite=request.data.get("gravite", Gravite.INFORMATION), auteur=user,
    )
    payload = AlerteAtelierSerializer(alerte).data
    diffuser_atelier(dossier.id, {"evenement": "alerte", "alerte": payload})
    if alerte.gravite == Gravite.CRITIQUE:
        notifier_utilisateurs(
            [p.id for p in atelier_participants(dossier) if p.id != user.id],
            {"evenement": "alerte_critique", "dossier_id": dossier.id, "dossier_reference": dossier.reference, "titre": titre},
        )
    return Response(payload)


@api_view(["POST"])
def prendre_en_charge_alerte(request, alerte_id):
    """POST /atelier/alertes/<alerte_id>/prendre-en-charge/ — seule une
    alerte encore "signalée" (pas déjà prise en charge ni résolue) peut être
    prise en charge."""
    alerte = get_object_or_404(AlerteAtelier.objects.select_related("dossier"), pk=alerte_id)
    if not peut_voir_atelier(request.user, alerte.dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    if alerte.dossier.statut in STATUTS_CLOS:
        return Response({"detail": "Ce dossier est clôturé — l'atelier est en lecture seule."}, status=400)
    if alerte.statut != AlerteStatut.SIGNALEE:
        return Response({"detail": "Cette alerte a déjà été prise en charge ou résolue."}, status=400)
    alerte.statut = AlerteStatut.PRISE_EN_CHARGE
    alerte.responsable = request.user
    alerte.save()
    payload = AlerteAtelierSerializer(alerte).data
    diffuser_atelier(alerte.dossier_id, {"evenement": "alerte", "alerte": payload})
    return Response(payload)


@api_view(["POST"])
def resoudre_alerte(request, alerte_id):
    """POST /atelier/alertes/<alerte_id>/resoudre/ — réservé à la personne
    qui a pris en charge l'alerte (ou à la DG)."""
    alerte = get_object_or_404(AlerteAtelier.objects.select_related("dossier"), pk=alerte_id)
    user = request.user
    if not peut_voir_atelier(user, alerte.dossier):
        return Response({"detail": "Non autorisé."}, status=403)
    if alerte.dossier.statut in STATUTS_CLOS:
        return Response({"detail": "Ce dossier est clôturé — l'atelier est en lecture seule."}, status=400)
    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
    if not (est_dg or alerte.responsable_id == user.id):
        return Response({"detail": "Seule la personne qui a pris en charge cette alerte peut la résoudre."}, status=403)
    alerte.statut = AlerteStatut.RESOLUE
    alerte.save()
    payload = AlerteAtelierSerializer(alerte).data
    diffuser_atelier(alerte.dossier_id, {"evenement": "alerte", "alerte": payload})
    return Response(payload)


# Planning hebdomadaire de prospection

HEURES_CRENEAU = {Creneau.MATIN: ("08:00", "12:00"), Creneau.APRES_MIDI: ("14:00", "18:00")}


def lundi_de_la_semaine(d):
    return d - timedelta(days=d.weekday())


def peut_voir_planning(user, planning):
    return bool(
        user.is_superuser or user.role in ("ADMIN", "DG", "CDV") or planning.commercial_id == user.id
    )


def est_cdv(user):
    return bool(user.is_superuser or user.role in ("ADMIN", "DG", "CDV"))


@api_view(["GET"])
def obtenir_planning(request, semaine):
    """GET /plannings/<semaine>/?commercial=<id> — récupère (ou crée en
    brouillon) le planning de la semaine demandée. `semaine` est une date
    ISO quelconque de la semaine visée (normalisée au lundi). Sans
    `commercial`, c'est le planning de l'utilisateur connecté ; avec, seule
    la DG/l'ADMIN/la CDV peut consulter celui d'un autre commercial."""
    date_semaine = parse_date(semaine)
    if date_semaine is None:
        return Response({"detail": "Date de semaine invalide (attendu AAAA-MM-JJ)."}, status=400)
    lundi = lundi_de_la_semaine(date_semaine)

    commercial_id = request.query_params.get("commercial")
    if commercial_id and int(commercial_id) != request.user.id:
        if not est_cdv(request.user):
            return Response({"detail": "Non autorisé."}, status=403)
        commercial = get_object_or_404(User, pk=commercial_id)
    else:
        commercial = request.user

    planning, _ = Planning.objects.get_or_create(commercial=commercial, semaine=lundi)
    return Response(PlanningSerializer(planning).data)


@api_view(["PUT"])
def modifier_activites_planning(request, planning_id):
    """PUT /plannings/<planning_id>/activites/ — remplace la liste complète
    des activités (le front envoie toujours la liste souhaitée en entier).
    Si le planning est déjà validé, la CDV est prévenue de la modification."""
    planning = get_object_or_404(Planning, pk=planning_id)
    if not peut_voir_planning(request.user, planning):
        return Response({"detail": "Non autorisé."}, status=403)

    planning.activites.all().delete()
    for a in request.data:
        serializer = ActivitePlanningSerializer(data={**a, "planning": planning_id})
        serializer.is_valid(raise_exception=True)
        serializer.save()

    if planning.etat == PlanningEtat.VALIDE:
        notifier_utilisateurs(
            [u.id for u in User.objects.filter(role="CDV")],
            {
                "evenement": "planning_modifie", "planning_id": planning.id,
                "commercial": planning.commercial.get_full_name(), "semaine": str(planning.semaine),
            },
        )
    return Response(PlanningSerializer(planning).data)


@api_view(["POST"])
def soumettre_planning(request, planning_id):
    """POST /plannings/<planning_id>/soumettre/ — réservé au commercial
    propriétaire du planning."""
    planning = get_object_or_404(Planning, pk=planning_id)
    if planning.commercial_id != request.user.id:
        return Response({"detail": "Seul le commercial concerné peut soumettre ce planning."}, status=403)
    planning.etat = PlanningEtat.SOUMIS
    planning.soumis_le = timezone.now()
    planning.save()
    notifier_utilisateurs(
        [u.id for u in User.objects.filter(role="CDV")],
        {"evenement": "planning_soumis", "planning_id": planning.id, "commercial": planning.commercial.get_full_name()},
    )
    return Response(PlanningSerializer(planning).data)


@api_view(["POST"])
def valider_planning(request, planning_id):
    """POST /plannings/<planning_id>/valider/ — réservé à la CDV. Crée un
    Evenement dans l'agenda du commercial pour chaque visite client
    planifiée."""
    planning = get_object_or_404(Planning.objects.select_related("commercial"), pk=planning_id)
    if not est_cdv(request.user):
        return Response({"detail": "Seule la CDV peut valider un planning."}, status=403)

    planning.etat = PlanningEtat.VALIDE
    planning.save()

    for activite in planning.activites.filter(type=ActiviteType.VISITE_CLIENT):
        jour_date = planning.semaine + timedelta(days=activite.jour)
        heure_debut, heure_fin = HEURES_CRENEAU[activite.creneau]
        Evenement.objects.create(
            titre=activite.cible or (str(activite.contact) if activite.contact else "Visite client"),
            type=TypeEvenement.VISITE_COMMERCIALE, date=jour_date, heure_debut=heure_debut, heure_fin=heure_fin,
            contact=activite.contact, createur=planning.commercial,
        )
    notifier_utilisateur(planning.commercial_id, {
        "evenement": "planning_valide", "planning_id": planning.id, "semaine": str(planning.semaine),
    })
    return Response(PlanningSerializer(planning).data)


@api_view(["POST"])
def renvoyer_planning(request, planning_id):
    """POST /plannings/<planning_id>/renvoyer/ — réservé à la CDV, motif obligatoire."""
    planning = get_object_or_404(Planning, pk=planning_id)
    if not est_cdv(request.user):
        return Response({"detail": "Seule la CDV peut renvoyer un planning."}, status=403)
    commentaire = (request.data.get("commentaire") or "").strip()
    if not commentaire:
        return Response({"detail": "Le commentaire est obligatoire."}, status=400)
    planning.etat = PlanningEtat.A_REVOIR
    planning.commentaire_cdv = commentaire
    planning.save()
    notifier_utilisateur(planning.commercial_id, {
        "evenement": "planning_a_revoir", "planning_id": planning.id, "commentaire": commentaire,
    })
    return Response(PlanningSerializer(planning).data)


@api_view(["PUT"])
def realiser_activite_planning(request, activite_id):
    """PUT /activites-planning/<activite_id>/realiser/ — marque une
    activité réalisée ou non, avec son compte-rendu. Un compte-rendu sur une
    activité liée à un contact crée une Interaction sur ce contact."""
    activite = get_object_or_404(ActivitePlanning.objects.select_related("planning", "contact"), pk=activite_id)
    planning = activite.planning
    if not peut_voir_planning(request.user, planning):
        return Response({"detail": "Non autorisé."}, status=403)

    activite.realisee = request.data.get("realisee")
    compte_rendu = (request.data.get("compte_rendu") or "").strip()
    activite.compte_rendu = compte_rendu
    activite.save()

    if compte_rendu and activite.contact_id:
        Interaction.objects.create(
            contact=activite.contact, type=InteractionType.RENCONTRE, auteur=request.user, resume=compte_rendu,
        )
    if planning.etat == PlanningEtat.VALIDE:
        notifier_utilisateurs(
            [u.id for u in User.objects.filter(role="CDV")],
            {
                "evenement": "planning_modifie", "planning_id": planning.id,
                "commercial": planning.commercial.get_full_name(), "semaine": str(planning.semaine),
            },
        )
    return Response(ActivitePlanningSerializer(activite).data)


@api_view(["POST"])
def creer_prospect_depuis_activite(request, activite_id):
    """POST /activites-planning/<activite_id>/creer-prospect/ — crée une
    nouvelle entreprise comme prospect à partir d'une activité de
    prospection, et la rattache à l'activité."""
    activite = get_object_or_404(ActivitePlanning.objects.select_related("planning"), pk=activite_id)
    planning = activite.planning
    if not peut_voir_planning(request.user, planning):
        return Response({"detail": "Non autorisé."}, status=403)

    nom = (request.data.get("nom") or activite.cible or "").strip()
    if not nom:
        return Response({"detail": "Le nom de l'entreprise est obligatoire."}, status=400)

    contact = Contact.objects.create(
        type=request.data.get("type", ContactType.PME), statut=ContactStatut.PROSPECT, organisation=nom,
        commercial_responsable=planning.commercial, cree_par=request.user,
    )
    activite.contact = contact
    activite.save()
    return Response(ActivitePlanningSerializer(activite).data)


# Chiffre d'affaires — calculé sur les montants des prestations enregistrés
# dans les dossiers (pas de module proforma/facture, voir étape 5).

def categorie_ca(dossier):
    """Règle de classification du CA d'un dossier : « réalisé » = en attente
    de facture ou terminé, « perdu » = annulé, sinon « potentiel »."""
    if dossier.statut == "ANNULEE":
        return "perdu"
    if dossier.statut in STATUTS_REALISES:
        return "realise"
    return "potentiel"


def date_reference_ca(dossier):
    """Date qui fait compter un dossier dans une période. Un dossier réalisé
    compte au jour où il l'est devenu (`realise_le`) — c'est ce qui fait le
    « CA généré » du mois, pour les objectifs comme pour la page Finance ;
    les autres (potentiel, perdu) comptent à leur date de création. Sans
    `realise_le` (données anciennes), on retombe sur la date de création."""
    if dossier.realise_le and categorie_ca(dossier) == "realise":
        return dossier.realise_le
    return dossier.created_at.date()


def dossiers_dans_annees(annees):
    """Dossiers susceptibles de compter dans ces années (créés ou réalisés)."""
    return Dossier.objects.filter(models.Q(created_at__year__in=annees) | models.Q(realise_le__year__in=annees))


@api_view(["GET"])
def chiffre_affaires(request):
    """GET /ca/?debut=&fin=&commercial= — CA potentiel/réalisé/perdu par
    commercial propriétaire, calculé sur les montants des prestations. DG/
    ADMIN/CDV/ASCOM voient tout (filtrable par `commercial`) ; un commercial
    ne voit que le sien."""
    user = request.user
    debut = parse_date(request.query_params["debut"]) if request.query_params.get("debut") else None
    fin = parse_date(request.query_params["fin"]) if request.query_params.get("fin") else None
    commercial_filtre = request.query_params.get("commercial")

    if voit_tout(user):
        if commercial_filtre:
            dossiers_qs = Dossier.objects.filter(commercial_proprietaire_id=commercial_filtre)
        else:
            dossiers_qs = Dossier.objects.exclude(commercial_proprietaire__isnull=True)
    elif user.role in ROLES_COMMERCIAL:
        dossiers_qs = Dossier.objects.filter(commercial_proprietaire_id=user.id)
    else:
        return Response({"detail": "Non autorisé."}, status=403)

    dossiers_qs = dossiers_qs.select_related("commercial_proprietaire").prefetch_related("prestations")

    par_commercial = {}
    for dossier in dossiers_qs:
        d = date_reference_ca(dossier)
        if debut and d < debut:
            continue
        if fin and d > fin:
            continue

        cid = dossier.commercial_proprietaire_id
        if cid not in par_commercial:
            par_commercial[cid] = {
                "commercial": cid, "commercial_name": dossier.commercial_proprietaire.nom_affiche(),
                "ca_potentiel": Decimal("0"), "nb_potentiel": 0,
                "ca_realise": Decimal("0"), "nb_realise": 0,
                "ca_perdu": Decimal("0"), "nb_perdu": 0,
            }
        montant = sum((p.montant for p in dossier.prestations.all()), Decimal("0"))
        categorie = categorie_ca(dossier)
        par_commercial[cid][f"ca_{categorie}"] += montant
        par_commercial[cid][f"nb_{categorie}"] += 1

    resultats = list(par_commercial.values())
    total = {
        "ca_potentiel": sum((r["ca_potentiel"] for r in resultats), Decimal("0")),
        "nb_potentiel": sum(r["nb_potentiel"] for r in resultats),
        "ca_realise": sum((r["ca_realise"] for r in resultats), Decimal("0")),
        "nb_realise": sum(r["nb_realise"] for r in resultats),
        "ca_perdu": sum((r["ca_perdu"] for r in resultats), Decimal("0")),
        "nb_perdu": sum(r["nb_perdu"] for r in resultats),
    }
    return Response({"par_commercial": resultats, "total": total})
