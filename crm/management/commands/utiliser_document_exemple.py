"""Remplace tous les fichiers de la démo par un seul document d'exemple
réaliste (un devis IMAN sur papier à en-tête : crm/demo/document-exemple-iman.pdf).

    python manage.py utiliser_document_exemple

Concerne les documents des dossiers (devis, BAT, factures…). Avec
--pieces-jointes, aussi les pièces jointes des échanges avec les contacts et
celles de l'atelier. Le fichier est copié une seule fois dans
private_media ; toutes les pièces pointent dessus. Les noms affichés gardent
leur libellé, seule l'extension devient .pdf. Les anciens fichiers ne sont
pas effacés (ajoutez --nettoyer pour supprimer ceux qui ne servent plus).
"""

from pathlib import Path

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction

from crm.models import DocumentDossier, InteractionPieceJointe, PieceJointeAtelier, private_storage

SOURCE = Path(__file__).resolve().parents[2] / "demo" / "document-exemple-iman.pdf"
CHEMIN = "exemple/document-exemple-iman.pdf"


def installer_document_exemple():
    """Copie le document d'exemple dans le stockage privé (une seule fois)
    et renvoie son chemin relatif."""
    contenu = SOURCE.read_bytes()
    if private_storage.exists(CHEMIN):
        with private_storage.open(CHEMIN, "rb") as f:
            if f.read() == contenu:
                return CHEMIN
        private_storage.delete(CHEMIN)
    return private_storage.save(CHEMIN, ContentFile(contenu))


def en_pdf(nom):
    if not nom:
        return nom
    base = nom.rsplit(".", 1)[0] if "." in nom.rsplit("/", 1)[-1] else nom
    return f"{base}.pdf"


def utiliser_partout(pieces_jointes=False):
    """Fait pointer toutes les pièces vers le document d'exemple. Renvoie
    (nombre de pièces modifiées, anciens chemins)."""
    chemin = installer_document_exemple()
    taille = SOURCE.stat().st_size
    anciens, total = set(), 0
    with transaction.atomic():
        for doc in DocumentDossier.objects.exclude(fichier=chemin):
            anciens.add(doc.fichier.name)
            DocumentDossier.objects.filter(pk=doc.pk).update(fichier=chemin)
            total += 1
        for modele in ((InteractionPieceJointe, PieceJointeAtelier) if pieces_jointes else ()):
            for piece in modele.objects.exclude(fichier=chemin):
                anciens.add(piece.fichier.name)
                modele.objects.filter(pk=piece.pk).update(
                    fichier=chemin, taille=taille, type_mime="application/pdf",
                    nom_original=en_pdf(piece.nom_original) or "document-exemple-iman.pdf",
                )
                total += 1
    anciens.discard(""); anciens.discard(None); anciens.discard(chemin)
    return total, anciens


class Command(BaseCommand):
    help = "Utilise le document d'exemple (devis IMAN) pour tous les fichiers de la démo."

    def add_arguments(self, parser):
        parser.add_argument("--pieces-jointes", action="store_true",
                            help="Remplace aussi les pièces jointes des échanges et de l'atelier.")
        parser.add_argument("--nettoyer", action="store_true", help="Supprime les anciens fichiers devenus inutiles.")

    def handle(self, *args, **options):
        total, anciens = utiliser_partout(pieces_jointes=options["pieces_jointes"])
        self.stdout.write(self.style.SUCCESS(f"{total} pièce(s) pointent maintenant sur {CHEMIN}."))
        if options["nettoyer"]:
            supprimes = 0
            for nom in anciens:
                if private_storage.exists(nom):
                    private_storage.delete(nom); supprimes += 1
            self.stdout.write(f"{supprimes} ancien(s) fichier(s) supprimé(s).")
        elif anciens:
            self.stdout.write(f"{len(anciens)} ancien(s) fichier(s) laissé(s) sur le disque (--nettoyer pour les supprimer).")
