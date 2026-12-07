"""Suivi financier de la DG — chiffre d'affaires par portefeuille et par
métier, découpé par trimestre, semestre ou mois, pour une année donnée.

Même définition du CA que le reste de l'application (voir
crm/views.py#categorie_ca et #date_reference_ca) : somme des montants des
prestations des dossiers ; « réalisé » = dossier en attente de facture ou
terminé, « perdu » = annulé, sinon « potentiel » ; un dossier réalisé compte
dans la période où il l'est devenu, les autres à leur date de création.

Portefeuille = segment du commercial propriétaire du dossier (RIS
institutions, RCC grandes entreprises, RCB PME), avec le détail par
commercial. Métier = catégorie de la prestation (les 8 métiers de l'agence).
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db.models import Min
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import Dossier, PrestationCategorie
from .permissions import ROLES_COMMERCIAL
from .rapports import SEGMENTS
from .views import categorie_ca, date_reference_ca, dossiers_dans_annees

BASES = ("realise", "potentiel", "perdu")

DECOUPAGES = {
    "trimestre": [
        ("T1", "1er trimestre", 1, 3), ("T2", "2e trimestre", 4, 6),
        ("T3", "3e trimestre", 7, 9), ("T4", "4e trimestre", 10, 12),
    ],
    "semestre": [("S1", "1er semestre", 1, 6), ("S2", "2e semestre", 7, 12)],
    "mois": [
        (f"M{m:02d}", nom, m, m) for m, nom in enumerate(
            ["Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août",
             "Septembre", "Octobre", "Novembre", "Décembre"], start=1,
        )
    ],
}

PORTEFEUILLES_HORS_COMMERCIAL = {"AUTRE": "Autres porteurs (direction, divisions)", "NON_AFFECTE": "Non affecté"}


def peut_voir_finance(user):
    return bool(user.is_superuser or user.role in ("DG", "ADCH", "ADMIN"))


def _vide():
    return {b: Decimal("0") for b in BASES}


def _ajouter(cible, base, montant):
    cible[base] += montant


@api_view(["GET"])
def finance(request):
    """GET /finance/?annee=2026&decoupage=trimestre|semestre|mois"""
    if not peut_voir_finance(request.user):
        return Response({"detail": "Réservé à la Direction Générale."}, status=403)

    try:
        annee = int(request.query_params.get("annee") or date.today().year)
    except ValueError:
        return Response({"detail": "Année invalide."}, status=400)
    decoupage = request.query_params.get("decoupage") or "trimestre"
    if decoupage not in DECOUPAGES:
        return Response({"detail": "Découpage invalide (trimestre, semestre ou mois)."}, status=400)
    periodes = DECOUPAGES[decoupage]

    def cle_periode(d):
        for cle, _, m1, m2 in periodes:
            if m1 <= d.month <= m2:
                return cle
        return None

    premiere = Dossier.objects.aggregate(d=Min("created_at"))["d"]
    annees = list(range(premiere.year if premiere else annee, max(date.today().year, annee) + 1))

    dossiers = (
        dossiers_dans_annees((annee, annee - 1))
        .select_related("commercial_proprietaire", "contact")
        .prefetch_related("prestations")
    )

    total = _vide()
    total_prec = _vide()
    nb_dossiers = defaultdict(int)
    par_periode = {cle: _vide() for cle, *_ in periodes}
    portefeuilles = {}
    metiers = {
        c: {"cle": c, "libelle": l, "total": _vide(), "periodes": {cle: _vide() for cle, *_ in periodes}, "nb_prestations": 0}
        for c, l in PrestationCategorie.choices
    }
    clients = {}

    for dossier in dossiers:
        d = date_reference_ca(dossier)
        base = categorie_ca(dossier)
        montant_dossier = sum((p.montant for p in dossier.prestations.all()), Decimal("0"))
        if d.year == annee - 1:
            _ajouter(total_prec, base, montant_dossier)
            continue
        cle = cle_periode(d)
        nb_dossiers[base] += 1
        _ajouter(total, base, montant_dossier)
        _ajouter(par_periode[cle], base, montant_dossier)

        # Portefeuille (segment du commercial propriétaire) puis commercial.
        c = dossier.commercial_proprietaire
        if c is None:
            seg = "NON_AFFECTE"
        else:
            seg = c.role if c.role in ROLES_COMMERCIAL else "AUTRE"
        pf = portefeuilles.setdefault(seg, {
            "cle": seg, "libelle": SEGMENTS.get(seg) or PORTEFEUILLES_HORS_COMMERCIAL[seg],
            "total": _vide(), "periodes": {k: _vide() for k, *_ in periodes}, "commerciaux": {}, "nb_dossiers": 0,
        })
        _ajouter(pf["total"], base, montant_dossier)
        _ajouter(pf["periodes"][cle], base, montant_dossier)
        pf["nb_dossiers"] += 1
        if c is not None:
            com = pf["commerciaux"].setdefault(c.id, {
                "id": c.id, "nom": c.nom_affiche(), "total": _vide(),
                "periodes": {k: _vide() for k, *_ in periodes}, "nb_dossiers": 0,
            })
            _ajouter(com["total"], base, montant_dossier)
            _ajouter(com["periodes"][cle], base, montant_dossier)
            com["nb_dossiers"] += 1

        # Métier : chaque prestation compte dans sa propre catégorie.
        for p in dossier.prestations.all():
            m = metiers.get(p.categorie)
            if m is None:
                continue
            _ajouter(m["total"], base, p.montant)
            _ajouter(m["periodes"][cle], base, p.montant)
            m["nb_prestations"] += 1

        client = clients.setdefault(dossier.contact_id, {"id": dossier.contact_id, "nom": str(dossier.contact), **_vide()})
        client[base] += montant_dossier

    ordre_pf = ["RIS", "RCC", "RCB", "AUTRE", "NON_AFFECTE"]
    par_portefeuille = []
    for seg in ordre_pf:
        if seg in portefeuilles:
            pf = portefeuilles[seg]
            pf["commerciaux"] = sorted(pf["commerciaux"].values(), key=lambda x: -x["total"]["realise"])
            par_portefeuille.append(pf)

    return Response({
        "annee": annee,
        "decoupage": decoupage,
        "annees_disponibles": annees,
        "periodes": [{"cle": cle, "libelle": lib} for cle, lib, *_ in periodes],
        "totaux": {**total, "nb_dossiers": dict(nb_dossiers)},
        "totaux_annee_precedente": total_prec,
        "par_periode": [{"cle": cle, **v} for cle, v in par_periode.items()],
        "par_portefeuille": par_portefeuille,
        "par_metier": sorted(metiers.values(), key=lambda m: -(m["total"]["realise"] + m["total"]["potentiel"])),
        "top_clients": sorted(clients.values(), key=lambda c: -(c["realise"] + c["potentiel"]))[:10],
    })
