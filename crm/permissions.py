"""Règles de visibilité centralisées — qui voit quoi, appliquées aux listes,
aux détails et à toutes les actions (Atelier compris). Un seul fichier pour
éviter toute incohérence entre les vues.
"""

ROLES_COMMERCIAL = ("RIS", "RCC", "RCB")
ROLES_CHEF_DIVISION = ("CDM", "CDN", "VIP")
ROLES_VOIT_TOUT = ("DG", "ADMIN", "ADCH", "CDV", "ASCOM")


def voit_tout(user):
    """DG, ADMIN, ADCH, CDV et ASCOM voient tous les dossiers et contacts."""
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in ROLES_VOIT_TOUT))


def est_dg_ou_admin(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in ("DG", "ADMIN", "ADCH")))


def _divisions_concernees(dossier):
    """Divisions ayant une prestation ou une passation (origine ou
    destination) sur ce dossier — en plus de sa division actuelle."""
    # .all() (et non values_list) pour profiter d'un éventuel prefetch_related.
    ids = {p.division_id for p in dossier.prestations.all()}
    for pa in dossier.passations.all():
        ids.update((pa.division_origine_id, pa.division_destination_id))
    ids.discard(None)
    return ids


def peut_voir_dossier(user, dossier):
    """DG/ADMIN/CDV/ASCOM : tout. Commercial (RIS/RCC/RCB) : les dossiers
    qu'il a créés ou qui lui sont affectés (propriétaire ou responsable
    actuel). Chef de division (CDM/CDN/VIP) : les dossiers où sa division a
    la balle, une prestation ou une passation."""
    if not user or not user.is_authenticated:
        return False
    if voit_tout(user):
        return True
    if user.role in ROLES_COMMERCIAL:
        return bool(
            dossier.commercial_proprietaire_id == user.id
            or dossier.responsable_id == user.id
            or dossier.cree_par_id == user.id
        )
    if user.role in ROLES_CHEF_DIVISION:
        if dossier.division_id and dossier.division_id == user.division_id:
            return True
        return user.division_id in _divisions_concernees(dossier)
    return False


def peut_voir_contact(user, contact):
    """DG/ADMIN/CDV/ASCOM : tout. N'importe qui voit les contacts qu'il a
    créés lui-même (ex. le CDM, qui crée des contacts sans commercial —
    voir étape 3), même si son rôle n'a par ailleurs pas accès aux contacts.
    Commercial : en plus, les contacts qui lui sont affectés."""
    if not user or not user.is_authenticated:
        return False
    if voit_tout(user):
        return True
    if contact.cree_par_id == user.id:
        return True
    if user.role in ROLES_COMMERCIAL:
        return contact.commercial_responsable_id == user.id
    return False


def atelier_participants(dossier):
    """Utilisateurs qui participent à l'atelier d'un dossier : la DG, le
    créateur du dossier, le commercial propriétaire, le responsable actuel,
    et les chefs des divisions qui ont une prestation ou une passation sur
    le dossier."""
    from .models import User
    ids = set(User.objects.filter(role="DG").values_list("id", flat=True))
    if dossier.cree_par_id:
        ids.add(dossier.cree_par_id)
    if dossier.commercial_proprietaire_id:
        ids.add(dossier.commercial_proprietaire_id)
    if dossier.responsable_id:
        ids.add(dossier.responsable_id)
    division_ids = _divisions_concernees(dossier)
    chef_ids = User.objects.filter(role__in=ROLES_CHEF_DIVISION, division_id__in=division_ids).values_list("id", flat=True)
    ids.update(chef_ids)
    return User.objects.filter(id__in=ids)


def peut_voir_atelier(user, dossier):
    """L'accès à l'atelier suit la même règle que la visibilité du dossier
    — la liste de `atelier_participants` sert à qui est affiché/notifié par
    défaut, pas à qui peut consulter (un ADMIN voit tout sans être du tout
    "participant", par exemple)."""
    return peut_voir_dossier(user, dossier)
