"""Objectifs de chiffre d'affaires.

La DG fixe l'objectif de CA du mois ; la CDV le répartit par portefeuille
(chaque commercial RIS / RCC / RCB). Le tableau de bord montre, pour le mois
en cours : CA cible, CA généré, reste à générer, et le temps restant avant la
date limite (le dernier jour du mois).

CA généré = même règle que la page Finance (crm/views.py#categorie_ca et
#date_reference_ca) : montants des prestations des dossiers devenus
« réalisés » (en attente de facture ou terminés) dans le mois, par commercial
propriétaire du dossier. Le « potentiel » (dossiers ouverts créés dans le mois)
est donné à titre indicatif.

GET  /objectifs/?annee=&mois=        avancement du mois (défaut : mois en cours)
GET  /objectifs/annee/?annee=        les 12 mois de l'année (cible / généré)
PUT  /objectifs/fixer/               {annee, mois, montant} — DG
PUT  /objectifs/repartir/            {annee, mois, repartition: [{commercial, montant}]} — CDV (ou DG)
"""

import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import ObjectifMensuel, ObjectifPortefeuille, User
from .permissions import ROLES_COMMERCIAL
from .rapports import aujourd_hui, segment_de
from .realtime import notifier_utilisateur, notifier_utilisateurs
from .views import categorie_ca, date_reference_ca, dossiers_dans_annees

MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]


def peut_fixer(user):
    return bool(user.is_superuser or user.role in ("DG", "ADCH", "ADMIN"))


def peut_repartir(user):
    return bool(user.is_superuser or user.role in ("CDV", "DG", "ADCH", "ADMIN"))


def voit_equipe(user):
    return bool(user.is_superuser or user.role in ("DG", "ADCH", "ADMIN", "CDV", "ASCOM"))


def libelle_mois(annee, mois):
    return f"{MOIS[mois - 1].capitalize()} {annee}"


def fcfa(montant):
    return f"{int(montant):,}".replace(",", " ") + " FCFA"


def _montant(valeur):
    try:
        m = Decimal(str(valeur if valeur not in (None, "") else "0")).quantize(Decimal("1"))
    except (InvalidOperation, ValueError):
        return None
    return m if m >= 0 else None


def _periode(request_data):
    aujourdhui = aujourd_hui()
    try:
        annee = int(request_data.get("annee") or aujourdhui.year)
        mois = int(request_data.get("mois") or aujourdhui.month)
    except (TypeError, ValueError):
        return None
    if not (1 <= mois <= 12 and 2000 <= annee <= 2100):
        return None
    return annee, mois


def ca_par_commercial(annee, mois_debut, mois_fin=None):
    """{(mois, commercial_id): {"realise", "potentiel"}} entre mois_debut et
    mois_fin de l'année, chaque dossier compté à sa date de référence."""
    mois_fin = mois_fin or mois_debut
    res = defaultdict(lambda: {"realise": Decimal("0"), "potentiel": Decimal("0")})
    for d in dossiers_dans_annees((annee,)).prefetch_related("prestations"):
        cat = categorie_ca(d)
        ref = date_reference_ca(d)
        if cat == "perdu" or ref.year != annee or not (mois_debut <= ref.month <= mois_fin):
            continue
        montant = sum((p.montant for p in d.prestations.all()), Decimal("0"))
        res[(ref.month, d.commercial_proprietaire_id)][cat] += montant
    return res


def _ligne(cible, realise, potentiel):
    cible = cible or Decimal("0")
    return {
        "cible": cible, "genere": realise, "reste": max(cible - realise, Decimal("0")),
        "potentiel": potentiel, "taux": float(realise / cible) if cible else None,
    }


def avancement(annee, mois, user):
    """Avancement du mois, filtré selon ce que l'utilisateur peut voir."""
    aujourdhui = aujourd_hui()
    date_limite = date(annee, mois, calendar.monthrange(annee, mois)[1])
    objectif = (ObjectifMensuel.objects.filter(annee=annee, mois=mois)
                .select_related("fixe_par").prefetch_related("repartition__commercial").first())
    ca = ca_par_commercial(annee, mois)
    commerciaux = list(User.objects.filter(role__in=ROLES_COMMERCIAL, is_active=True).order_by("role", "first_name"))
    objectifs = {o.commercial_id: o for o in objectif.repartition.all()} if objectif else {}
    # Un commercial désactivé qui avait un objectif reste affiché.
    for o in objectifs.values():
        if o.commercial not in commerciaux:
            commerciaux.append(o.commercial)

    portefeuilles = []
    for c in commerciaux:
        if not voit_equipe(user) and c.id != user.id:
            continue
        v = ca.get((mois, c.id), {"realise": Decimal("0"), "potentiel": Decimal("0")})
        o = objectifs.get(c.id)
        portefeuilles.append({
            "commercial": c.id, "nom": c.nom_affiche(), "role": c.role, "segment": segment_de(c),
            **_ligne(o.montant if o else None, v["realise"], v["potentiel"]),
            "a_un_objectif": o is not None,
        })

    total_realise = sum((v["realise"] for (m, _), v in ca.items() if m == mois), Decimal("0"))
    total_potentiel = sum((v["potentiel"] for (m, _), v in ca.items() if m == mois), Decimal("0"))
    reparti = sum((o.montant for o in objectifs.values()), Decimal("0"))
    data = {
        "annee": annee, "mois": mois, "libelle": libelle_mois(annee, mois),
        "date_limite": date_limite,
        "jours_restants": (date_limite - aujourdhui).days + 1 if aujourdhui <= date_limite else 0,
        "termine": aujourdhui > date_limite,
        "objectif_fixe": objectif is not None,
        "fixe_par": objectif.fixe_par.get_full_name() if objectif and objectif.fixe_par else None,
        "mis_a_jour": objectif.updated_at if objectif else None,
        "portefeuilles": portefeuilles,
        "peut_fixer": peut_fixer(user),
        "peut_repartir": peut_repartir(user),
    }
    if voit_equipe(user):
        data["global"] = _ligne(objectif.montant if objectif else None, total_realise, total_potentiel)
        data["reparti"] = reparti
        data["non_reparti"] = (objectif.montant - reparti) if objectif else Decimal("0")
    return data


@api_view(["GET"])
def objectifs_du_mois(request):
    periode = _periode(request.query_params)
    if not periode:
        return Response({"detail": "Période invalide."}, status=400)
    user = request.user
    if not (voit_equipe(user) or user.role in ROLES_COMMERCIAL):
        return Response({"detail": "Non autorisé."}, status=403)
    return Response(avancement(*periode, user))


@api_view(["GET"])
def objectifs_annee(request):
    """Les 12 mois : cible et CA généré (équipe entière)."""
    user = request.user
    if not voit_equipe(user):
        return Response({"detail": "Non autorisé."}, status=403)
    try:
        annee = int(request.query_params.get("annee") or aujourd_hui().year)
    except ValueError:
        return Response({"detail": "Année invalide."}, status=400)
    objectifs = {o.mois: o for o in ObjectifMensuel.objects.filter(annee=annee).prefetch_related("repartition")}
    ca = ca_par_commercial(annee, 1, 12)
    mois = []
    for m in range(1, 13):
        realise = sum((v["realise"] for (mm, _), v in ca.items() if mm == m), Decimal("0"))
        potentiel = sum((v["potentiel"] for (mm, _), v in ca.items() if mm == m), Decimal("0"))
        o = objectifs.get(m)
        mois.append({
            "mois": m, "libelle": MOIS[m - 1].capitalize(),
            **_ligne(o.montant if o else None, realise, potentiel),
            "objectif_fixe": o is not None,
            "reparti": sum((r.montant for r in o.repartition.all()), Decimal("0")) if o else Decimal("0"),
        })
    return Response({"annee": annee, "mois": mois})


@api_view(["PUT"])
def fixer_objectif(request):
    """La DG fixe (ou corrige) l'objectif de CA du mois."""
    user = request.user
    if not peut_fixer(user):
        return Response({"detail": "Seule la Direction Générale fixe l'objectif du mois."}, status=403)
    periode = _periode(request.data)
    montant = _montant(request.data.get("montant"))
    if not periode or montant is None or montant <= 0:
        return Response({"detail": "Indiquez un mois et un montant positif."}, status=400)
    annee, mois = periode
    objectif, cree = ObjectifMensuel.objects.update_or_create(
        annee=annee, mois=mois, defaults={"montant": montant, "fixe_par": user},
    )
    cdv = list(User.objects.filter(role="CDV", is_active=True).values_list("id", flat=True))
    notifier_utilisateurs(cdv, {
        "evenement": "objectif_fixe", "annee": annee, "mois": libelle_mois(annee, mois), "montant": fcfa(montant),
    })
    return Response(avancement(annee, mois, user), status=201 if cree else 200)


@api_view(["PUT"])
def repartir_objectif(request):
    """La CDV répartit l'objectif du mois entre les portefeuilles. La liste
    envoyée remplace la répartition (montant 0 ou absent = pas d'objectif)."""
    user = request.user
    if not peut_repartir(user):
        return Response({"detail": "Seule la CDV (ou la DG) répartit les objectifs."}, status=403)
    periode = _periode(request.data)
    if not periode:
        return Response({"detail": "Période invalide."}, status=400)
    annee, mois = periode
    objectif = ObjectifMensuel.objects.filter(annee=annee, mois=mois).first()
    if not objectif:
        return Response({"detail": "La DG n'a pas encore fixé l'objectif de ce mois."}, status=400)

    lignes = request.data.get("repartition")
    if not isinstance(lignes, list):
        return Response({"detail": "Répartition manquante."}, status=400)
    commerciaux = {c.id: c for c in User.objects.filter(role__in=ROLES_COMMERCIAL)}
    voulus = {}
    for l in lignes:
        try:
            cid = int(l.get("commercial"))
        except (TypeError, ValueError, AttributeError):
            return Response({"detail": "Commercial invalide."}, status=400)
        if cid not in commerciaux:
            return Response({"detail": "Seuls les portefeuilles commerciaux (RIS, RCC, RCB) reçoivent un objectif."}, status=400)
        m = _montant(l.get("montant"))
        if m is None:
            return Response({"detail": "Montant invalide."}, status=400)
        voulus[cid] = m

    anciens = {o.commercial_id: o.montant for o in objectif.repartition.all()}
    with transaction.atomic():
        for cid, m in voulus.items():
            if m > 0:
                ObjectifPortefeuille.objects.update_or_create(
                    objectif=objectif, commercial_id=cid, defaults={"montant": m, "reparti_par": user},
                )
            else:
                ObjectifPortefeuille.objects.filter(objectif=objectif, commercial_id=cid).delete()
    for cid, m in voulus.items():
        if m > 0 and anciens.get(cid) != m:
            notifier_utilisateur(cid, {
                "evenement": "objectif_reparti", "annee": annee, "mois": libelle_mois(annee, mois), "montant": fcfa(m),
            })
    return Response(avancement(annee, mois, user))
