"""API de l'application mobile IMAN Atelier.

- GET  /auth/me/            profil de l'utilisateur connecté
- POST /appareils/          enregistre le jeton Expo Push du téléphone
- POST /appareils/retirer/  le retire (déconnexion)
- POST /mobile/contacts/    crée un contact (et son interlocuteur) depuis le
                            téléphone — affecté au commercial qui le crée
- GET  /mobile/synchro/     tout ce dont l'application a besoin au démarrage,
                            en une seule requête (réseau mobile) : dossiers
                            visibles avec non-lus, alertes ouvertes,
                            validations et passations à traiter, tâches,
                            agenda des 15 prochains jours, annuaire.

Les messages d'un atelier se chargent à l'ouverture via
/dossiers/<id>/atelier/fil/ (déjà utilisé par le web).
"""

import json
from datetime import timedelta

from django.db import models
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from django.db import transaction
from django.db.models.functions import Lower

from .models import (
    Contact, ContactSource, ContactStatut, ContactType, Personne,
    AlerteAtelier, AlerteStatut, AppareilMobile, DemandeStatut, DemandeValidation, Dossier, Evenement,
    LectureAtelier, Passation, PassationStatut, Tache, TacheStatut, User,
)
from .permissions import ROLES_COMMERCIAL, atelier_participants, peut_voir_atelier, peut_voir_contact, voit_tout
from .serializers import AlerteAtelierSerializer, MessageAtelierSerializer


def _utilisateur(u):
    return {
        "id": u.id, "first_name": u.first_name, "last_name": u.last_name, "email": u.email,
        "role": u.role, "role_display": u.get_role_display() if u.role else None,
        "division": u.division_id, "division_name": u.division.name if u.division else None,
        "profile_picture": u.profile_picture.url if u.profile_picture else None,
    }


@api_view(["GET"])
def moi(request):
    return Response(_utilisateur(request.user))


@api_view(["POST"])
def enregistrer_appareil(request):
    jeton = (request.data.get("jeton_expo") or "").strip()
    if not jeton:
        return Response({"detail": "Jeton manquant."}, status=400)
    appareil, _ = AppareilMobile.objects.update_or_create(
        jeton_expo=jeton,
        defaults={"utilisateur": request.user, "plateforme": request.data.get("plateforme", ""), "actif": True},
    )
    return Response({"id": appareil.id, "actif": appareil.actif})


@api_view(["POST"])
def retirer_appareil(request):
    AppareilMobile.objects.filter(jeton_expo=request.data.get("jeton_expo", ""), utilisateur=request.user).delete()
    return Response(status=204)


def _nom(u):
    return u.get_full_name() if u else None


# Rôles qui enregistrent des contacts depuis le mobile (comme sur le web :
# commerciaux, CDM pour les contacts sans commercial, et l'encadrement).
ROLES_CONTACTS = set(ROLES_COMMERCIAL) | {"CDM", "CDV", "DG", "ASCOM", "ADMIN"}


def _objectif_mobile(user):
    """Objectif de CA du mois en cours, résumé pour le bandeau du mobile :
    l'agence pour la DG / CDV / ASCOM, son portefeuille pour un commercial."""
    from .rapports import aujourd_hui
    from .views_objectifs import avancement, voit_equipe
    if not (voit_equipe(user) or user.role in ROLES_COMMERCIAL):
        return None
    j = aujourd_hui()
    a = avancement(j.year, j.month, user)
    ligne = a.get("global") if voit_equipe(user) else (a["portefeuilles"][0] if a["portefeuilles"] else None)
    fixe = a["objectif_fixe"] if voit_equipe(user) else bool(ligne and ligne.get("a_un_objectif"))
    if not ligne or not fixe:
        return None
    return {
        "libelle": a["libelle"], "date_limite": a["date_limite"], "jours_restants": a["jours_restants"],
        "cible": ligne["cible"], "genere": ligne["genere"], "reste": ligne["reste"], "taux": ligne["taux"],
        "portee": "agence" if voit_equipe(user) else "portefeuille",
    }


def peut_gerer_contacts(user):
    return bool(user.is_superuser or user.role in ROLES_CONTACTS)


def _contact_leger(c):
    principal = next(iter(c.personnes.all()), None)
    return {
        "id": c.id, "nom": str(c), "type": c.type, "logo": c.logo.url if c.logo else None, "type_display": c.get_type_display(),
        "statut": c.statut, "statut_display": c.get_statut_display(), "secteur": c.secteur,
        "telephone": c.telephone, "email": c.email, "ville": c.ville, "adresse": c.adresse, "notes": c.notes,
        "commercial_responsable": c.commercial_responsable_id,
        "commercial_name": c.commercial_responsable.nom_affiche() if c.commercial_responsable else None,
        "interlocuteur": {
            "nom": str(principal), "fonction": principal.fonction, "telephone": principal.telephone,
            "email": principal.email,
        } if principal else None,
        "created_at": c.created_at,
    }


def contacts_visibles(user):
    if not peut_gerer_contacts(user):
        return []
    qs = Contact.objects.filter(archived=False).select_related("commercial_responsable").prefetch_related("personnes")
    if voit_tout(user):
        return list(qs)
    return [c for c in qs if peut_voir_contact(user, c)]


@api_view(["POST"])
def creer_contact_mobile(request):
    """Crée un contact et son interlocuteur principal en une fois. Un
    commercial en devient automatiquement responsable ; pour les autres
    rôles, le contact reste sans commercial (à affecter sur le web). Refuse
    un doublon (même nom d'organisation ou de particulier), même s'il est
    suivi par un autre commercial."""
    user = request.user
    if not peut_gerer_contacts(user):
        return Response({"detail": "Votre profil ne permet pas d'enregistrer des contacts."}, status=403)
    d = request.data
    type_contact = d.get("type")
    if type_contact not in ContactType.values:
        return Response({"detail": "Choisissez la nature du contact."}, status=400)
    particulier = type_contact == ContactType.PARTICULIER
    nom = (d.get("nom") or "").strip()
    if not nom:
        return Response({"detail": "Le nom est obligatoire."}, status=400)
    telephone = (d.get("telephone") or "").strip()
    email = (d.get("email") or "").strip()
    if not telephone and not email:
        return Response({"detail": "Indiquez au moins un téléphone ou un email."}, status=400)

    champ = "nom_particulier" if particulier else "organisation"
    existant = (
        Contact.objects.annotate(n=Lower(champ)).filter(n=nom.lower()).select_related("commercial_responsable").first()
    )
    if existant:
        suivi = existant.commercial_responsable.get_full_name() if existant.commercial_responsable else None
        return Response({
            "detail": f"« {existant} » existe déjà" + (f", suivi par {suivi}." if suivi else "."),
            "contact_id": existant.id,
        }, status=409)

    source = d.get("source") if d.get("source") in ContactSource.values else ContactSource.PROSPECTION
    statut = d.get("statut") if d.get("statut") in ("PROSPECT", "CLIENT", "PARTENAIRE") else ContactStatut.PROSPECT
    with transaction.atomic():
        contact = Contact.objects.create(
            type=type_contact, statut=statut, logo=request.FILES.get("logo"),
            organisation=None if particulier else nom, nom_particulier=nom if particulier else None,
            secteur=(d.get("secteur") or "").strip()[:100], telephone=telephone[:30], email=email,
            ville=(d.get("ville") or "").strip()[:100], adresse=(d.get("adresse") or "").strip()[:255],
            source=source, notes=(d.get("notes") or "").strip(),
            commercial_responsable=user if user.role in ROLES_COMMERCIAL else None,
            division=user.division if user.role in ROLES_COMMERCIAL else None,
            cree_par=user,
        )
        # Envoi multipart (avec logo) : l'interlocuteur arrive en JSON texte
        i = d.get("interlocuteur") or {}
        if isinstance(i, str):
            try:
                i = json.loads(i)
            except ValueError:
                i = {}
        nom_i = (i.get("nom") or "").strip()
        if not particulier and (nom_i or (i.get("telephone") or "").strip() or (i.get("email") or "").strip()):
            prenom, _, reste = nom_i.partition(" ")
            Personne.objects.create(
                contact=contact, prenom=prenom, nom=reste, fonction=(i.get("fonction") or "").strip()[:150],
                telephone=(i.get("telephone") or "").strip()[:30], email=(i.get("email") or "").strip(),
                principal=True,
            )
    contact = Contact.objects.select_related("commercial_responsable").prefetch_related("personnes").get(pk=contact.pk)
    return Response(_contact_leger(contact), status=201)


@api_view(["GET"])
def synchro(request):
    user = request.user
    maintenant = timezone.now()
    aujourdhui = maintenant.date()

    lectures = {l.dossier_id: l.lu_le for l in LectureAtelier.objects.filter(utilisateur=user)}
    dossiers_qs = (
        Dossier.objects.filter(archived=False)
        .select_related("contact", "division", "responsable", "commercial_proprietaire")
        .prefetch_related("prestations__division", "prestations__collaborateur", "messages_atelier", "alertes", "passations")
    )
    dossiers = []
    visibles = []
    for d in dossiers_qs:
        if not peut_voir_atelier(user, d):
            continue
        visibles.append(d.id)
        messages = list(d.messages_atelier.all())  # le plus récent d'abord
        lu = lectures.get(d.id)
        non_lus = len([m for m in messages if m.auteur_id != user.id and (lu is None or m.created_at > lu)])
        dossiers.append({
            "id": d.id, "reference": d.reference, "titre": d.titre,
            "contact_name": str(d.contact), "statut": d.statut, "statut_display": d.get_statut_display(),
            "priorite": d.priorite, "division": d.division_id, "division_name": d.division.name if d.division else None,
            "responsable": d.responsable_id, "responsable_name": _nom(d.responsable),
            "commercial_proprietaire": d.commercial_proprietaire_id,
            "prochaine_action": d.prochaine_action, "date_limite": d.date_limite,
            "participants": list(atelier_participants(d).values_list("id", flat=True)),
            "prestations": [
                {
                    "id": p.id, "nom": p.nom, "categorie": p.categorie, "division_name": p.division.name if p.division else None,
                    "collaborateur_name": _nom(p.collaborateur), "statut": p.statut, "montant": p.montant, "echeance": p.echeance,
                }
                for p in d.prestations.all()
            ],
            "non_lus": non_lus,
            "dernier_message": MessageAtelierSerializer(messages[0]).data if messages else None,
            "created_at": d.created_at,
        })

    alertes = AlerteAtelier.objects.filter(dossier_id__in=visibles).exclude(statut=AlerteStatut.RESOLUE)

    est_dg = user.is_superuser or user.role in ("ADMIN", "DG")
    validations_qs = DemandeValidation.objects.filter(statut=DemandeStatut.EN_ATTENTE).select_related(
        "dossier", "demandeur", "valideur", "document",
    )
    if not est_dg:
        validations_qs = validations_qs.filter(models.Q(valideur=user) | models.Q(demandeur=user))
    validations = [
        {
            "id": v.id, "dossier": v.dossier_id, "dossier_reference": v.dossier.reference, "libelle": v.libelle,
            "document": v.document_id, "document_nom": v.document.nom if v.document else None,
            "demandeur": v.demandeur_id, "demandeur_name": _nom(v.demandeur),
            "valideur": v.valideur_id, "valideur_name": _nom(v.valideur),
            "echeance": v.echeance, "statut": v.statut, "commentaire": v.commentaire, "created_at": v.created_at,
        }
        for v in validations_qs
    ]

    passations_qs = Passation.objects.filter(statut=PassationStatut.EN_ATTENTE).select_related(
        "dossier", "division_origine", "division_destination", "auteur",
    )
    if not est_dg:
        passations_qs = passations_qs.filter(models.Q(destinataire=user) | models.Q(division_destination_id=user.division_id))
    passations = [
        {
            "id": p.id, "dossier": p.dossier_id, "dossier_reference": p.dossier.reference, "dossier_titre": p.dossier.titre,
            "division_origine_name": p.division_origine.name if p.division_origine else None,
            "division_destination_name": p.division_destination.name if p.division_destination else None,
            "auteur": p.auteur_id, "auteur_name": _nom(p.auteur), "consigne": p.consigne, "echeance": p.echeance,
            "created_at": p.created_at,
        }
        for p in passations_qs
    ]

    taches = [
        {
            "id": t.id, "titre": t.titre, "dossier": t.dossier_id, "dossier_reference": t.dossier.reference if t.dossier else None,
            "responsable": t.responsable_id, "statut": t.statut, "echeance": t.echeance, "priorite": t.priorite,
        }
        for t in Tache.objects.filter(responsable=user).exclude(statut=TacheStatut.TERMINEE).select_related("dossier")
    ]

    fin = aujourdhui + timedelta(days=15)
    evenements_qs = Evenement.objects.filter(annule=False, date__lte=fin).filter(
        models.Q(date_fin__gte=aujourdhui) | models.Q(date_fin__isnull=True, date__gte=aujourdhui),
    )
    if not est_dg:
        evenements_qs = evenements_qs.filter(models.Q(createur=user) | models.Q(participants=user)).distinct()
    evenements = [
        {
            "id": e.id, "titre": e.titre, "type": e.type, "type_display": e.get_type_display(), "date": e.date,
            "date_fin": e.date_fin, "heure_debut": e.heure_debut, "heure_fin": e.heure_fin, "lieu": e.lieu,
            "dossier": e.dossier_id, "createur": e.createur_id,
            "participants": list(e.participants.values_list("id", flat=True)),
        }
        for e in evenements_qs.prefetch_related("participants")
    ]

    return Response({
        "moi": _utilisateur(user),
        "utilisateurs": [_utilisateur(u) for u in User.objects.filter(is_active=True).select_related("division")],
        "dossiers": dossiers,
        "alertes": AlerteAtelierSerializer(alertes, many=True).data,
        "validations": validations,
        "passations": passations,
        "taches": taches,
        "evenements": evenements,
        "contacts": [_contact_leger(c) for c in contacts_visibles(user)],
        "peut_gerer_contacts": peut_gerer_contacts(user),
        "objectif": _objectif_mobile(user),
        "horodatage": maintenant,
    })
