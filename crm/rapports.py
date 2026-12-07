"""Rapports commerciaux hebdomadaires et mensuels — logique métier.

Reprend le template papier « RAPPORT HEBDOMADAIRE SUR LES VENTES ET LES
PROSPECTIONS » : une ligne par client (besoin, action, proforma, facture,
commentaires), puis les indicateurs :
  a = somme des proformas                       → POTENTIEL CA
  b = nb proformas / nb prospects               → TAUX DE PROPOSITION
  c = (potentiel CA S / potentiel CA S-1) - 1   → INDICATEUR D'AGRESSIVITÉ
  d = réel CA S / réel CA S-1                   → INDICATEUR DE PROGRESSION
où S-1 est la période précédente (semaine ou mois) du même commercial.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Q

from .models import (
    ActiviteType, ContactStatut, Dossier, DossierStatut, LigneRapport, Planning, Rapport, RapportAction, RapportType,
)

SEGMENTS = {
    "RIS": "RIS — Institutions",
    "RCC": "RCC — Grandes entreprises",
    "RCB": "RCB — PME",
}


def segment_de(user):
    return SEGMENTS.get(user.role or "", user.get_role_display() if user.role else "—")


def periode_pour(type_rapport, d):
    """Période (début, fin) contenant la date `d`. Hebdomadaire : du lundi
    au samedi (comme le template, ex. « Du 24 au 29 Août »). Mensuel : du
    1er au dernier jour du mois."""
    if type_rapport == RapportType.MENSUEL:
        debut = d.replace(day=1)
        suivant = (debut + timedelta(days=32)).replace(day=1)
        return debut, suivant - timedelta(days=1)
    lundi = d - timedelta(days=d.weekday())
    return lundi, lundi + timedelta(days=5)


def periode_precedente(rapport):
    if rapport.type == RapportType.MENSUEL:
        return periode_pour(RapportType.MENSUEL, rapport.periode_debut - timedelta(days=1))
    return periode_pour(RapportType.HEBDOMADAIRE, rapport.periode_debut - timedelta(days=7))


MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


def libelle_periode(rapport):
    if rapport.type == RapportType.MENSUEL:
        return f"{MOIS[rapport.periode_debut.month - 1].capitalize()} {rapport.periode_debut.year}"
    d, f = rapport.periode_debut, rapport.periode_fin
    if d.month == f.month:
        return f"Du {d.day} au {f.day} {MOIS[f.month - 1]} {f.year}"
    return f"Du {d.day} {MOIS[d.month - 1]} au {f.day} {MOIS[f.month - 1]} {f.year}"


def _totaux(lignes):
    potentiel = sum((l.montant_proforma for l in lignes), Decimal("0"))
    reel = sum((l.montant_facture for l in lignes), Decimal("0"))
    nb_proformas = len([l for l in lignes if l.montant_proforma > 0])
    nb_prospects = len({(l.contact_id or l.client.strip().lower()) for l in lignes if l.client.strip()})
    return potentiel, reel, nb_proformas, nb_prospects


def indicateurs(rapport):
    lignes = list(rapport.lignes.all())
    potentiel, reel, nb_proformas, nb_prospects = _totaux(lignes)

    debut_prec, _ = periode_precedente(rapport)
    precedent = Rapport.objects.filter(
        commercial_id=rapport.commercial_id, type=rapport.type, periode_debut=debut_prec,
    ).prefetch_related("lignes").first()
    potentiel_prec = reel_prec = None
    if precedent:
        potentiel_prec, reel_prec, _, _ = _totaux(list(precedent.lignes.all()))

    def ratio(a, b):
        return float(a) / float(b) if b else None

    agressivite = ratio(potentiel, potentiel_prec) - 1 if potentiel_prec else None
    return {
        "potentiel_ca": potentiel,
        "reel_ca": reel,
        "nb_proformas": nb_proformas,
        "nb_prospects": nb_prospects,
        "taux_proposition": ratio(nb_proformas, nb_prospects),
        "potentiel_ca_precedent": potentiel_prec,
        "reel_ca_precedent": reel_prec,
        "indicateur_agressivite": agressivite,
        "indicateur_progression": ratio(reel, reel_prec) if reel_prec else None,
        "rapport_precedent": precedent.id if precedent else None,
    }


def _montant_dossier(dossier):
    return sum((p.montant for p in dossier.prestations.all()), Decimal("0"))


def _action_dossier(dossier, montant):
    if dossier.statut in (DossierStatut.EN_ATTENTE_FACTURE, DossierStatut.TERMINE):
        return RapportAction.FACTURE
    if montant > 0:
        return RapportAction.PROFORMA
    if dossier.contact.statut == ContactStatut.PROSPECT:
        return RapportAction.PROSPECTION
    return RapportAction.SUIVI


def _commentaire_dossier(dossier, debut, fin):
    morceaux = [dossier.get_statut_display()]
    dernier_suivi = dossier.historique.filter(created_at__date__range=(debut, fin)).exclude(type="CREATION").first()
    if dernier_suivi:
        morceaux.append(dernier_suivi.description)
    if dossier.prochaine_action:
        morceaux.append(f"Prochaine action : {dossier.prochaine_action}")
    return ". ".join(m.rstrip(".") for m in morceaux if m) + "."


def generer_lignes(rapport):
    """Lignes proposées pour la période : chaque dossier du commercial qui a
    bougé sur la période (création, suivi, interaction, prestation), puis les
    prospections/visites de son planning qui ne correspondent à aucun de ces
    dossiers. Le commercial complète ou corrige ensuite à la main."""
    u, debut, fin = rapport.commercial, rapport.periode_debut, rapport.periode_fin
    # La semaine du rapport va du lundi au samedi (comme le template), mais
    # une activité du dimanche compte dans la semaine qui se termine —
    # sinon elle n'apparaîtrait dans aucun rapport.
    if rapport.type == RapportType.HEBDOMADAIRE:
        fin = fin + timedelta(days=1)
    dossiers = (
        Dossier.objects.filter(Q(commercial_proprietaire=u) | Q(responsable=u) | Q(cree_par=u))
        .filter(
            Q(created_at__date__range=(debut, fin))
            | Q(historique__created_at__date__range=(debut, fin))
            | Q(interactions__created_at__date__range=(debut, fin))
            | Q(prestations__created_at__date__range=(debut, fin))
        )
        .exclude(statut=DossierStatut.ANNULEE)
        .select_related("contact")
        .prefetch_related("prestations")
        .distinct()
        .order_by("created_at")
    )

    lignes = []
    contacts_couverts = set()
    for dossier in dossiers:
        montant = _montant_dossier(dossier)
        action = _action_dossier(dossier, montant)
        prestations = ", ".join(p.nom for p in dossier.prestations.all())
        lignes.append(LigneRapport(
            rapport=rapport, contact=dossier.contact, dossier=dossier, client=str(dossier.contact)[:200],
            besoin=f"{dossier.titre}" + (f" — {prestations}" if prestations else ""),
            action=action,
            montant_proforma=montant if action in (RapportAction.PROFORMA, RapportAction.FACTURE) else 0,
            montant_facture=montant if action == RapportAction.FACTURE else 0,
            commentaire=_commentaire_dossier(dossier, debut, fin),
        ))
        contacts_couverts.add(dossier.contact_id)

    plannings = Planning.objects.filter(commercial=u, semaine__range=(debut - timedelta(days=6), fin))
    for planning in plannings:
        for a in planning.activites.select_related("contact").filter(
            type__in=(ActiviteType.PROSPECTION, ActiviteType.VISITE_CLIENT),
        ):
            jour = planning.semaine + timedelta(days=a.jour)
            if not (debut <= jour <= fin) or a.realisee is False:
                continue
            if a.contact_id and a.contact_id in contacts_couverts:
                continue
            libelle = str(a.contact) if a.contact else (a.cible or "").strip()
            if not libelle or libelle.upper() == "PROSPECTION":
                continue
            lignes.append(LigneRapport(
                rapport=rapport, contact=a.contact, client=libelle[:200],
                besoin="", commentaire=a.compte_rendu,
                action=RapportAction.VISITE if a.type == ActiviteType.VISITE_CLIENT else RapportAction.PROSPECTION,
            ))
            if a.contact_id:
                contacts_couverts.add(a.contact_id)

    for i, ligne in enumerate(lignes, start=1):
        ligne.ordre = i
    return lignes


def preremplir(rapport):
    rapport.lignes.all().delete()
    LigneRapport.objects.bulk_create(generer_lignes(rapport))


def aujourd_hui():
    return date.today()


# ---------------------------------------------------------------------------
# Génération automatique
# ---------------------------------------------------------------------------
# Hebdomadaire : chaque vendredi à 17 h (heure de Niamey), pour chaque
# portefeuille (chaque commercial RIS / RCC / RCB actif), rapport de la
# semaine du lundi au samedi. Mensuel : le dernier jour du mois à 17 h.
# Le serveur s'en charge tout seul (crm/planificateur.py, vérification toutes
# les 15 minutes).
# `generer_rapports_dus()` est idempotente : elle crée les rapports dont la
# date de génération est passée et qui n'existent pas encore (sur une fenêtre
# de quelques semaines, pour rattraper un serveur éteint un vendredi). Elle
# est appelée à la consultation des rapports et par la commande
# `python manage.py generer_rapports` (à planifier si on veut l'heure exacte).

SEMAINES_RATTRAPEES = 6
MOIS_RATTRAPES = 3
FUSEAU = "Africa/Niamey"
HEURE_GENERATION = 17  # en fin de journée, pour inclure les activités du jour


def maintenant_local():
    from zoneinfo import ZoneInfo

    from django.utils import timezone
    return timezone.now().astimezone(ZoneInfo(FUSEAU))


def date_generation(type_rapport, debut, fin):
    """Vendredi de la semaine, ou dernier jour du mois."""
    return debut + timedelta(days=4) if type_rapport == RapportType.HEBDOMADAIRE else fin


def periodes_dues(aujourdhui):
    """(type, début, fin) de toutes les périodes dont la date de génération
    est passée, dans la fenêtre de rattrapage."""
    periodes = []
    vendredi = aujourdhui - timedelta(days=(aujourdhui.weekday() - 4) % 7)
    for k in range(SEMAINES_RATTRAPEES):
        lundi = vendredi - timedelta(days=4 + 7 * k)
        periodes.append((RapportType.HEBDOMADAIRE, lundi, lundi + timedelta(days=5)))
    debut_mois = aujourdhui.replace(day=1)
    for k in range(MOIS_RATTRAPES + 1):
        debut, fin = periode_pour(RapportType.MENSUEL, debut_mois)
        if fin <= aujourdhui:
            periodes.append((RapportType.MENSUEL, debut, fin))
        debut_mois = (debut_mois - timedelta(days=1)).replace(day=1)
    return periodes


def generer_rapports_dus(aujourdhui=None, notifier=True, depuis_arrivee=True):
    """Crée les rapports dus manquants. Renvoie la liste des rapports créés."""
    from django.utils import timezone

    from .models import Rapport, User
    from .permissions import ROLES_COMMERCIAL

    heure_passee = True
    if aujourdhui is None:
        maintenant = maintenant_local()
        aujourdhui, heure_passee = maintenant.date(), maintenant.hour >= HEURE_GENERATION
    commerciaux = list(User.objects.filter(role__in=ROLES_COMMERCIAL, is_active=True))
    if not commerciaux:
        return []
    # Le jour même (vendredi / fin de mois), on attend 17 h.
    periodes = [p for p in periodes_dues(aujourdhui)
                if heure_passee or date_generation(*p) < aujourdhui]
    existants = set(Rapport.objects.filter(
        commercial__in=commerciaux, periode_debut__in={p[1] for p in periodes},
    ).values_list("commercial_id", "type", "periode_debut"))
    crees = []
    for c in commerciaux:
        arrivee = c.date_joined.date() if c.date_joined else None
        for type_rapport, debut, fin in periodes:
            if (c.id, type_rapport, debut) in existants:
                continue
            # Pas de rapport pour une période terminée avant l'arrivée du commercial.
            if depuis_arrivee and arrivee and fin < arrivee:
                continue
            rapport, cree = Rapport.objects.get_or_create(
                commercial=c, type=type_rapport, periode_debut=debut,
                defaults={"periode_fin": fin, "genere_le": timezone.now()},
            )
            if cree:
                preremplir(rapport)
                crees.append(rapport)
    if notifier and crees:
        from .realtime import notifier_utilisateur
        for r in crees:
            # Seuls les rapports de la période qui vient de se clore sont signalés
            # (pas ceux rattrapés sur des semaines anciennes).
            if (aujourdhui - date_generation(r.type, r.periode_debut, r.periode_fin)).days <= 2:
                notifier_utilisateur(r.commercial_id, {
                    "evenement": "rapport_genere", "rapport_id": r.id, "type": r.type,
                    "periode": libelle_periode(r),
                })
    return crees
