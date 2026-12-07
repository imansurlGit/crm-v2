from django.conf import settings
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.files.storage import FileSystemStorage
from django.core.validators import FileExtensionValidator
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver

# Stockage des pièces jointes / documents sensibles — hors de MEDIA_ROOT, donc
# jamais servi par le static() public monté dans config/urls.py.
private_storage = FileSystemStorage(location=settings.PRIVATE_MEDIA_ROOT)


def valider_taille_fichier(fichier):
    from django.core.exceptions import ValidationError
    max_bytes = settings.INTERACTION_ATTACHMENT_MAX_SIZE_MB * 1024 * 1024
    if fichier.size > max_bytes:
        raise ValidationError(f"Le fichier dépasse la taille maximale autorisée ({settings.INTERACTION_ATTACHMENT_MAX_SIZE_MB} Mo).")


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("L'adresse email est obligatoire.")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        return self._create_user(email, password, **extra_fields)

    def get_by_natural_key(self, email):
        return self.get(**{self.model.USERNAME_FIELD: email})


class Division(models.Model):
    name = models.CharField("nom", max_length=100, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Role(models.TextChoices):
    ADMIN = "ADMIN", "Administrateur"
    DG = "DG", "Directeur Général"
    ADCH = "ADCH", "Assistante DG"
    CDV = "CDV", "Chef de Division Ventes"
    CDM = "CDM", "Chef de Division Marketing"
    CDN = "CDN", "Chef de Division Numérique"
    VIP = "VIP", "Chef de Division Visibilité, Infrastructure et Production"
    CG = "CG", "Comptable Général"
    RCC = "RCC", "RCC"
    RCB = "RCB", "RCB"
    RIS = "RIS", "RIS"
    ASCOM = "ASCOM", "Assistant(e) Commercial(e)"
    SPI = "SPI", "Chargé(e) de Partenariat"
    GRAPHISTE = "GRAPHISTE", "Graphiste"
    DEVELOPPEUR = "DEVELOPPEUR", "Développeur"
    RDW = "RDW", "Responsable Développement Web"
    RSI = "RSI", "Responsable Système d'Information"


class User(AbstractUser):
    username = None
    email = models.EmailField("adresse email", unique=True)
    role = models.CharField("fonction", max_length=30, choices=Role.choices, null=True, blank=True)
    division = models.ForeignKey(
        Division,
        verbose_name="division",
        related_name="users",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    profile_picture = models.ImageField(
        "photo de profil", upload_to="profile_pictures/", blank=True, null=True
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()

    def __str__(self):
        return self.get_full_name() or self.email

    def nom_affiche(self):
        """Nom tel que l'agence le présente : les commerciaux par leur
        portefeuille d'abord — « RIS (Chamsya) ». Même règle que le front
        (lib/profils.ts#nomAvecPortefeuille). Pour les messages et mentions
        de l'atelier, on garde get_full_name()."""
        nom = self.get_full_name() or self.email
        return f"{self.role} ({nom})" if self.role in ("RIS", "RCC", "RCB") else nom


# Contacts — carnet de relations de l'agence (prospects, clients, partenaires)

class ContactType(models.TextChoices):
    PME = "PME", "PME"
    GRANDE_ENTREPRISE = "GRANDE_ENTREPRISE", "Grande entreprise"
    INSTITUTION = "INSTITUTION", "Institution"
    PARTICULIER = "PARTICULIER", "Particulier"


class ContactStatut(models.TextChoices):
    PROSPECT = "PROSPECT", "Prospect"
    CLIENT = "CLIENT", "Client"
    PARTENAIRE = "PARTENAIRE", "Partenaire"
    INACTIF = "INACTIF", "Inactif"


class ContactSource(models.TextChoices):
    PROSPECTION = "PROSPECTION", "Prospection"
    RECOMMANDATION = "RECOMMANDATION", "Recommandation"
    RESEAUX_SOCIAUX = "RESEAUX_SOCIAUX", "Réseaux sociaux"
    RESEAU_PROFESSIONNEL = "RESEAU_PROFESSIONNEL", "Réseau professionnel"
    AUTRE = "AUTRE", "Autre"


class Contact(models.Model):
    type = models.CharField("nature", max_length=20, choices=ContactType.choices)
    statut = models.CharField("statut", max_length=20, choices=ContactStatut.choices, default=ContactStatut.PROSPECT)
    organisation = models.CharField("organisation", max_length=200, blank=True, null=True)
    nom_particulier = models.CharField("nom et prénom", max_length=200, blank=True, null=True)
    logo = models.ImageField("logo", upload_to="contact_logos/", blank=True, null=True)
    secteur = models.CharField("secteur d'activité", max_length=100, blank=True)
    telephone = models.CharField("téléphone principal", max_length=30, blank=True)
    email = models.EmailField("email", blank=True)
    ville = models.CharField("ville / localité", max_length=100, blank=True)
    adresse = models.CharField("adresse", max_length=255, blank=True)
    source = models.CharField("source du contact", max_length=30, choices=ContactSource.choices, default=ContactSource.AUTRE)
    notes = models.TextField("notes", blank=True)
    commercial_responsable = models.ForeignKey(
        User, verbose_name="commercial responsable", related_name="contacts_geres",
        on_delete=models.SET_NULL, null=True, blank=True,
    )
    
    division = models.ForeignKey(
        Division, verbose_name="division", related_name="contacts",
        on_delete=models.SET_NULL, null=True, blank=True,
    )
    collaborateurs_autorises = models.ManyToManyField(
        User, verbose_name="collaborateurs autorisés", related_name="contacts_autorises", blank=True,
    )
    # Rempli à la création (voir views.py#creer_contact) — pas de source pour
    # backfiller les contacts déjà existants (aucun historique de contact),
    # donc laissé vide pour ceux-là.
    cree_par = models.ForeignKey(
        User, verbose_name="créé par", related_name="contacts_crees", on_delete=models.SET_NULL, null=True, blank=True,
    )
    archived = models.BooleanField("archivé", default=False)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "contact"

    def __str__(self):
        return self.organisation or self.nom_particulier or f"Contact #{self.pk}"


class Personne(models.Model):
    """Interlocuteur rattaché à un contact organisation (le principal
    correspond aux coordonnées affichées en tête de fiche)."""

    contact = models.ForeignKey(Contact, verbose_name="contact", related_name="personnes", on_delete=models.CASCADE)
    prenom = models.CharField("prénom", max_length=100)
    nom = models.CharField("nom", max_length=100)
    fonction = models.CharField("fonction", max_length=150, blank=True)
    telephone = models.CharField("téléphone direct", max_length=30, blank=True)
    email = models.EmailField("email professionnel", blank=True)
    principal = models.BooleanField("interlocuteur principal", default=False)

    class Meta:
        ordering = ["-principal", "nom"]
        verbose_name = "interlocuteur"
        verbose_name_plural = "interlocuteurs"

    def __str__(self):
        return f"{self.prenom} {self.nom}".strip()


class InteractionType(models.TextChoices):
    APPEL = "APPEL", "Appel"
    MESSAGE = "MESSAGE", "Message"
    EMAIL = "EMAIL", "Email"
    RENCONTRE = "RENCONTRE", "Rencontre"
    REUNION = "REUNION", "Réunion"
    AUTRE = "AUTRE", "Autre"
    REAFFECTATION = "REAFFECTATION", "Réaffectation"  # système uniquement, jamais dans le formulaire


class Interaction(models.Model):
    """Un échange (appel, email, message, rencontre) — rattaché à un
    dossier depuis que les échanges s'y consignent (voir fiche dossier,
    onglet Interactions) ; `contact` reste renseigné en parallèle (repris du
    dossier) pour les usages historiques côté contact (réaffectation,
    compte-rendu de planning) qui ne portent pas de dossier précis."""

    contact = models.ForeignKey(Contact, verbose_name="contact", related_name="interactions", on_delete=models.CASCADE)
    dossier = models.ForeignKey(
        "Dossier", verbose_name="dossier", related_name="interactions", on_delete=models.CASCADE, null=True, blank=True,
    )
    type = models.CharField("type", max_length=20, choices=InteractionType.choices)
    auteur = models.ForeignKey(
        User, verbose_name="auteur", related_name="interactions", on_delete=models.SET_NULL, null=True, blank=True,
    )
    objet = models.CharField("objet", max_length=255, blank=True)
    resume = models.TextField("résumé")
    resultat = models.TextField("résultat / réponse obtenue", blank=True)
    prochaine_action = models.CharField("prochaine action", max_length=255, blank=True)
    date_relance = models.DateField("date de relance", null=True, blank=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "interaction"

    def __str__(self):
        return self.resume[:50]


class InteractionPieceJointe(models.Model):
    interaction = models.ForeignKey(Interaction, verbose_name="interaction", related_name="pieces_jointes", on_delete=models.CASCADE)
    fichier = models.FileField(
        "fichier", upload_to="interactions/%Y/%m/", storage=private_storage,
        validators=[FileExtensionValidator(settings.ALLOWED_ATTACHMENT_EXTENSIONS), valider_taille_fichier],
    )
    nom_original = models.CharField("nom original", max_length=255, blank=True)
    taille = models.PositiveIntegerField("taille (octets)", default=0)
    type_mime = models.CharField("type MIME", max_length=100, blank=True)
    ajoute_par = models.ForeignKey(
        User, verbose_name="ajouté par", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "pièce jointe"
        verbose_name_plural = "pièces jointes"

    def __str__(self):
        return self.nom_original or self.fichier.name


def supprimer_fichier_si_orphelin(fichier):
    """Supprime le fichier du disque, sauf s'il sert encore à une autre
    pièce (ex. le document d'exemple partagé par toute la démo)."""
    if not fichier or not fichier.name:
        return
    nom = fichier.name
    for modele in (InteractionPieceJointe, DocumentDossier, PieceJointeAtelier):
        if modele.objects.filter(fichier=nom).exists():
            return
    fichier.delete(save=False)


@receiver(post_delete, sender=InteractionPieceJointe)
def supprimer_fichier_piece_jointe(sender, instance, **kwargs):
    supprimer_fichier_si_orphelin(instance.fichier)



class DemandeStatut(models.TextChoices):
    EN_ATTENTE = "EN_ATTENTE", "En attente"
    APPROUVEE = "APPROUVEE", "Approuvée"
    REFUSEE = "REFUSEE", "Refusée"


# Dossiers — affaires commerciales et partenariats (Contact → Interactions →
# Dossier → Prestations → Tâches). Un dossier n'est jamais recréé : un
# changement de statut est une valeur de plus du même champ `statut`, sur la
# même ligne, ce qui élimine toute duplication par construction.

class Priorite(models.TextChoices):
    BASSE = "BASSE", "Basse"
    NORMALE = "NORMALE", "Normale"
    HAUTE = "HAUTE", "Haute"
    URGENTE = "URGENTE", "Urgente"


class DossierCategorie(models.TextChoices):
    CLIENT = "CLIENT", "Client"
    PARTENARIAT = "PARTENARIAT", "Partenariat"
    INTERNE = "INTERNE", "Interne"
    PROSPECTION = "PROSPECTION", "Prospection"
    AUTRE = "AUTRE", "Autre"


class DossierStatut(models.TextChoices):
    PRIS_EN_CHARGE = "PRIS_EN_CHARGE", "Dossier pris en charge"
    EN_COURS_DE_COMMENCEMENT = "EN_COURS_DE_COMMENCEMENT", "En cours de commencement"
    CONCEPTION = "CONCEPTION", "Conception"
    CONCEPTION_NUMERIQUE = "CONCEPTION_NUMERIQUE", "Conception numérique"
    ATTENTE_DE_VALIDATION = "ATTENTE_DE_VALIDATION", "Attente de validation"
    EN_ATTENTE = "EN_ATTENTE", "En attente"
    PRODUCTION = "PRODUCTION", "Production"
    EN_COURS_DE_LIVRAISON = "EN_COURS_DE_LIVRAISON", "En cours de livraison"
    UNE_PARTIE_LIVREE = "UNE_PARTIE_LIVREE", "Une partie livrée"
    EN_ATTENTE_FACTURE = "EN_ATTENTE_FACTURE", "En attente facture"
    EN_COURS_DE_FINITION = "EN_COURS_DE_FINITION", "En cours de finition"
    STANDBY = "STANDBY", "Standby"
    TERMINE = "TERMINE", "Terminé"
    ANNULEE = "ANNULEE", "Annulée"


# Un dossier Terminé ou Annulée est considéré clos (archivable) — remplace
# l'ancien champ séparé `statut_dossier` (StatutOperationnel), supprimé.
STATUTS_CLOS = {DossierStatut.TERMINE, DossierStatut.ANNULEE}
# Statuts dont le CA compte comme « réalisé » (voir crm/views.py#categorie_ca).
STATUTS_REALISES = {DossierStatut.EN_ATTENTE_FACTURE, DossierStatut.TERMINE}


class Dossier(models.Model):
    reference = models.CharField("référence", max_length=30, unique=True, blank=True)
    contact = models.ForeignKey(Contact, verbose_name="contact", related_name="dossiers", on_delete=models.PROTECT)
    categorie = models.CharField("catégorie", max_length=20, choices=DossierCategorie.choices, default=DossierCategorie.AUTRE)
    titre = models.CharField("intitulé", max_length=200)
    description_besoin = models.TextField("description du besoin", blank=True)
    statut = models.CharField("statut", max_length=30, choices=DossierStatut.choices, default=DossierStatut.PRIS_EN_CHARGE)
    priorite = models.CharField("priorité", max_length=20, choices=Priorite.choices, default=Priorite.NORMALE)
    prochaine_action = models.CharField("prochaine action", max_length=255, blank=True)
    livrables_cles = models.TextField("livrables clés", blank=True)
    commentaire = models.TextField("commentaire", blank=True)
    date_limite = models.DateField("date limite", null=True, blank=True)
    # "Qui a la balle en ce moment" — mis à jour à chaque passation (voir
    # Passation ci-dessous), distinct du commercial propriétaire ci-dessous.
    responsable = models.ForeignKey(
        User, verbose_name="responsable actuel", related_name="dossiers", on_delete=models.SET_NULL, null=True, blank=True,
    )
    division = models.ForeignKey(
        Division, verbose_name="division actuelle", related_name="dossiers", on_delete=models.SET_NULL, null=True, blank=True,
    )
    # Commercial qui porte le CA de son portefeuille — fixe, ne change pas au
    # gré des passations (contrairement à `responsable`/`division`).
    commercial_proprietaire = models.ForeignKey(
        User, verbose_name="commercial propriétaire", related_name="dossiers_proprietaire",
        on_delete=models.SET_NULL, null=True, blank=True,
    )
    # Rempli à la création (voir views.py#creer_dossier) — pour les dossiers
    # déjà existants, backfillé depuis l'auteur de l'historique CREATION
    # (voir la migration 0023).
    cree_par = models.ForeignKey(
        User, verbose_name="créé par", related_name="dossiers_crees", on_delete=models.SET_NULL, null=True, blank=True,
    )
    archived = models.BooleanField("archivé", default=False)
    # Date à laquelle le dossier est devenu « réalisé » (en attente de facture
    # ou terminé) : c'est elle qui fait compter son CA dans un mois (objectifs,
    # Finance) — voir crm/views.py#date_reference_ca. Tenue à jour dans save().
    realise_le = models.DateField("réalisé le", null=True, blank=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "dossier"

    def __str__(self):
        return f"{self.reference} — {self.titre}"

    def save(self, *args, **kwargs):
        from django.utils import timezone
        realise = self.statut in STATUTS_REALISES
        if realise and not self.realise_le:
            self.realise_le = timezone.localdate()
        elif not realise and self.realise_le:
            self.realise_le = None
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"realise_le"}
        super().save(*args, **kwargs)


class PrestationStatut(models.TextChoices):
    A_FAIRE = "A_FAIRE", "À faire"
    EN_COURS = "EN_COURS", "En cours"
    TERMINEE = "TERMINEE", "Terminée"


class PrestationCategorie(models.TextChoices):
    """Les "8 métiers" de l'agence."""

    CONCEPTION_GRAPHIQUE = "CONCEPTION_GRAPHIQUE", "Conception graphique"
    PRODUCTION_AUDIOVISUELLE = "PRODUCTION_AUDIOVISUELLE", "Production audiovisuelle"
    MARKETING_DIGITAL = "MARKETING_DIGITAL", "Marketing digital"
    IMPRESSION = "IMPRESSION", "Impression"
    EVENEMENTIEL = "EVENEMENTIEL", "Événementiel"
    RELATIONS_PRESSE = "RELATIONS_PRESSE", "Relations presse"
    DEVELOPPEMENT_WEB = "DEVELOPPEMENT_WEB", "Développement web"
    COMMUNITY_MANAGEMENT = "COMMUNITY_MANAGEMENT", "Community management"


class Prestation(models.Model):
    dossier = models.ForeignKey(Dossier, verbose_name="dossier", related_name="prestations", on_delete=models.CASCADE)
    nom = models.CharField("nom", max_length=200)
    categorie = models.CharField(
        "métier", max_length=30, choices=PrestationCategorie.choices, default=PrestationCategorie.CONCEPTION_GRAPHIQUE,
    )
    division = models.ForeignKey(
        Division, verbose_name="division", related_name="prestations", on_delete=models.SET_NULL, null=True, blank=True,
    )
    collaborateur = models.ForeignKey(
        User, verbose_name="collaborateur", related_name="prestations_assignees",
        on_delete=models.SET_NULL, null=True, blank=True,
    )
    montant = models.DecimalField("montant", max_digits=14, decimal_places=0, default=0)
    statut = models.CharField("statut", max_length=20, choices=PrestationStatut.choices, default=PrestationStatut.A_FAIRE)
    echeance = models.DateField("date d'échéance", null=True, blank=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "prestation"

    def __str__(self):
        return self.nom


class TacheStatut(models.TextChoices):
    A_FAIRE = "A_FAIRE", "À faire"
    EN_COURS = "EN_COURS", "En cours"
    TERMINEE = "TERMINEE", "Terminée"
    BLOQUEE = "BLOQUEE", "Bloquée"


class Tache(models.Model):
    """Une tâche est rattachée au dossier ou au contact, jamais à une
    prestation — un graphiste/poseur n'a pas de compte pour porter une
    tâche en son nom, le suivi par prestation se fait au niveau de
    `Prestation.statut` directement."""

    dossier = models.ForeignKey(
        Dossier, verbose_name="dossier", related_name="taches", on_delete=models.CASCADE, null=True, blank=True,
    )
    contact = models.ForeignKey(
        Contact, verbose_name="contact", related_name="taches", on_delete=models.CASCADE, null=True, blank=True,
    )
    titre = models.CharField("titre", max_length=200)
    responsable = models.ForeignKey(
        User, verbose_name="responsable", related_name="taches", on_delete=models.SET_NULL, null=True, blank=True,
    )
    statut = models.CharField("statut", max_length=20, choices=TacheStatut.choices, default=TacheStatut.A_FAIRE)
    echeance = models.DateField("échéance", null=True, blank=True)
    priorite = models.CharField("priorité", max_length=20, choices=Priorite.choices, default=Priorite.NORMALE)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "tâche"

    def __str__(self):
        return self.titre


class HistoriqueType(models.TextChoices):
    CREATION = "CREATION", "Création"
    MODIFICATION = "MODIFICATION", "Modification"
    TRANSFERT = "TRANSFERT", "Transfert"  # legacy, conservé pour l'historique déjà en base
    PASSATION = "PASSATION", "Passation"
    VALIDATION = "VALIDATION", "Validation"
    NOTE = "NOTE", "Note"
    SUIVI = "SUIVI", "Suivi"


class DossierHistorique(models.Model):
    """Le type SUIVI porte en plus un compte-rendu (description) et, si une
    prochaine action a été préparée, un instantané figé de celle-ci
    (titre/échéance/responsable) même si la tâche générée (tache_creee)
    change ensuite de statut ou de responsable — l'historique reste fidèle
    à ce qui a été décidé au moment du suivi."""

    dossier = models.ForeignKey(Dossier, verbose_name="dossier", related_name="historique", on_delete=models.CASCADE)
    prestation = models.ForeignKey(
        Prestation, verbose_name="prestation concernée", related_name="suivis",
        on_delete=models.SET_NULL, null=True, blank=True,
    )
    type = models.CharField("type", max_length=20, choices=HistoriqueType.choices, default=HistoriqueType.NOTE)
    auteur = models.ForeignKey(
        User, verbose_name="auteur", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    description = models.TextField("description")
    prochaine_action = models.CharField("prochaine action", max_length=255, blank=True)
    prochaine_action_echeance = models.DateField("échéance de la prochaine action", null=True, blank=True)
    prochaine_action_responsable = models.ForeignKey(
        User, verbose_name="responsable de la prochaine action", related_name="+",
        on_delete=models.SET_NULL, null=True, blank=True,
    )
    tache_creee = models.ForeignKey(
        Tache, verbose_name="tâche créée", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "historique de dossier"
        verbose_name_plural = "historiques de dossier"

    def __str__(self):
        return self.description[:50]


class DocumentCategorie(models.TextChoices):
    DEVIS = "DEVIS", "Devis"
    CONTRAT = "CONTRAT", "Contrat"
    FACTURE = "FACTURE", "Facture"
    COMPTE_RENDU = "COMPTE_RENDU", "Compte rendu"
    PRESENTATION = "PRESENTATION", "Présentation"
    VISUEL = "VISUEL", "Visuel"
    AUTRE = "AUTRE", "Autre"


class DocumentDossier(models.Model):
    dossier = models.ForeignKey(Dossier, verbose_name="dossier", related_name="documents", on_delete=models.CASCADE)
    fichier = models.FileField(
        "fichier", upload_to="dossier_documents/%Y/%m/", storage=private_storage,
        validators=[FileExtensionValidator(settings.ALLOWED_ATTACHMENT_EXTENSIONS), valider_taille_fichier],
    )
    nom = models.CharField("nom", max_length=200)
    categorie = models.CharField("catégorie", max_length=20, choices=DocumentCategorie.choices, default=DocumentCategorie.AUTRE)
    depose_par = models.ForeignKey(
        User, verbose_name="déposé par", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "document de dossier"
        verbose_name_plural = "documents de dossier"

    def __str__(self):
        return self.nom


@receiver(post_delete, sender=DocumentDossier)
def supprimer_fichier_document_dossier(sender, instance, **kwargs):
    supprimer_fichier_si_orphelin(instance.fichier)


class PassationStatut(models.TextChoices):
    EN_ATTENTE = "EN_ATTENTE", "En attente"
    PRISE_EN_CHARGE = "PRISE_EN_CHARGE", "Prise en charge"
    RENVOYEE = "RENVOYEE", "Renvoyée"


class Passation(models.Model):
    """« Passer la balle » à une autre division — sans approbation : la
    division destinataire prend directement en charge, ou renvoie (motif
    obligatoire). Remplace l'ancien DossierTransferRequest (qui avait une
    logique d'approbation ne correspondant pas à ce flux)."""

    dossier = models.ForeignKey(Dossier, verbose_name="dossier", related_name="passations", on_delete=models.CASCADE)
    division_origine = models.ForeignKey(
        Division, verbose_name="division d'origine", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    division_destination = models.ForeignKey(
        Division, verbose_name="division destinataire", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    destinataire = models.ForeignKey(
        User, verbose_name="destinataire", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    consigne = models.TextField("consigne")
    echeance = models.DateField("échéance", null=True, blank=True)
    statut = models.CharField("statut", max_length=20, choices=PassationStatut.choices, default=PassationStatut.EN_ATTENTE)
    motif_renvoi = models.TextField("motif du renvoi", blank=True)
    auteur = models.ForeignKey(
        User, verbose_name="auteur", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "passation de dossier"

    def __str__(self):
        return f"Passation {self.dossier} → {self.division_destination}"


class DemandeValidation(models.Model):
    """Demande de validation d'un document (existant sur le dossier, ou
    simple libellé libre) auprès d'un valideur quelconque — contrairement à
    la Passation, ce flux garde une vraie logique d'approbation, d'où la
    réutilisation de DemandeStatut."""

    dossier = models.ForeignKey(Dossier, verbose_name="dossier", related_name="demandes_validation", on_delete=models.CASCADE)
    document = models.ForeignKey(
        DocumentDossier, verbose_name="document", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    libelle = models.CharField("libellé", max_length=255, blank=True)
    prestation = models.ForeignKey(
        Prestation, verbose_name="prestation concernée", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    demandeur = models.ForeignKey(
        User, verbose_name="demandeur", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    valideur = models.ForeignKey(
        User, verbose_name="valideur", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    echeance = models.DateField("échéance", null=True, blank=True)
    statut = models.CharField("statut", max_length=20, choices=DemandeStatut.choices, default=DemandeStatut.EN_ATTENTE)
    commentaire = models.TextField("commentaire", blank=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "demande de validation"

    def __str__(self):
        return f"Validation {self.dossier} — {self.libelle or self.document}"


class VersionValidation(models.Model):
    """Version successive du document soumis à validation : v1 à la
    demande, puis une nouvelle version à chaque correction déposée après un
    renvoi pour modification. La demande pointe toujours sur la dernière."""

    demande = models.ForeignKey(DemandeValidation, verbose_name="demande", related_name="versions", on_delete=models.CASCADE)
    numero = models.PositiveSmallIntegerField("numéro")
    document = models.ForeignKey(
        DocumentDossier, verbose_name="document", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    auteur = models.ForeignKey(User, verbose_name="auteur", related_name="+", on_delete=models.SET_NULL, null=True, blank=True)
    note = models.TextField("note", blank=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-numero"]
        verbose_name = "version de document à valider"


class CommentaireValidationType(models.TextChoices):
    COMMENTAIRE = "COMMENTAIRE", "Commentaire"
    APPROUVEE = "APPROUVEE", "Validé"
    A_CORRIGER = "A_CORRIGER", "Renvoyé pour modification"
    NOUVELLE_VERSION = "NOUVELLE_VERSION", "Nouvelle version"
    RELANCE = "RELANCE", "Relance"


class CommentaireValidation(models.Model):
    """Fil d'échanges sur une demande de validation : commentaires libres et
    trace des décisions, relances et nouvelles versions."""

    demande = models.ForeignKey(DemandeValidation, verbose_name="demande", related_name="commentaires", on_delete=models.CASCADE)
    auteur = models.ForeignKey(User, verbose_name="auteur", related_name="+", on_delete=models.SET_NULL, null=True, blank=True)
    type = models.CharField("type", max_length=20, choices=CommentaireValidationType.choices,
                            default=CommentaireValidationType.COMMENTAIRE)
    texte = models.TextField("texte", blank=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        verbose_name = "commentaire de validation"


# Atelier — espace de collaboration en temps réel autour d'un dossier
# (messagerie, réactions, alertes). Voir crm/permissions.py#atelier_participants
# pour le calcul des participants, et crm/consumers.py pour la diffusion
# WebSocket des événements.

class MessageAtelier(models.Model):
    dossier = models.ForeignKey(Dossier, verbose_name="dossier", related_name="messages_atelier", on_delete=models.CASCADE)
    auteur = models.ForeignKey(
        User, verbose_name="auteur", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    texte = models.TextField("texte", blank=True)
    annonce = models.BooleanField("annonce", default=False)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "message d'atelier"

    def __str__(self):
        return self.texte[:50] or f"Message #{self.pk}"


class PieceJointeAtelier(models.Model):
    message = models.ForeignKey(MessageAtelier, verbose_name="message", related_name="pieces_jointes", on_delete=models.CASCADE)
    fichier = models.FileField(
        "fichier", upload_to="atelier/%Y/%m/", storage=private_storage,
        validators=[FileExtensionValidator(settings.ALLOWED_ATTACHMENT_EXTENSIONS), valider_taille_fichier],
    )
    nom_original = models.CharField("nom original", max_length=255, blank=True)
    taille = models.PositiveIntegerField("taille (octets)", default=0)
    type_mime = models.CharField("type MIME", max_length=100, blank=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "pièce jointe d'atelier"
        verbose_name_plural = "pièces jointes d'atelier"

    def __str__(self):
        return self.nom_original or self.fichier.name


@receiver(post_delete, sender=PieceJointeAtelier)
def supprimer_fichier_piece_jointe_atelier(sender, instance, **kwargs):
    supprimer_fichier_si_orphelin(instance.fichier)


class ReactionMessage(models.Model):
    message = models.ForeignKey(MessageAtelier, verbose_name="message", related_name="reactions", on_delete=models.CASCADE)
    utilisateur = models.ForeignKey(User, verbose_name="utilisateur", related_name="+", on_delete=models.CASCADE)
    emoji = models.CharField("emoji", max_length=16)

    class Meta:
        verbose_name = "réaction"
        unique_together = ("message", "utilisateur", "emoji")

    def __str__(self):
        return f"{self.emoji} par {self.utilisateur}"


class LectureAtelier(models.Model):
    """Dernière lecture de l'atelier d'un dossier par un utilisateur — sert
    à calculer le nombre de messages non lus."""

    utilisateur = models.ForeignKey(User, verbose_name="utilisateur", related_name="+", on_delete=models.CASCADE)
    dossier = models.ForeignKey(Dossier, verbose_name="dossier", related_name="+", on_delete=models.CASCADE)
    lu_le = models.DateTimeField("lu le", auto_now=True)

    class Meta:
        verbose_name = "lecture d'atelier"
        unique_together = ("utilisateur", "dossier")

    def __str__(self):
        return f"{self.utilisateur} — {self.dossier} — {self.lu_le}"


class Gravite(models.TextChoices):
    INFORMATION = "INFORMATION", "Information"
    AVERTISSEMENT = "AVERTISSEMENT", "Avertissement"
    CRITIQUE = "CRITIQUE", "Critique"


class AlerteStatut(models.TextChoices):
    SIGNALEE = "SIGNALEE", "Signalée"
    PRISE_EN_CHARGE = "PRISE_EN_CHARGE", "Prise en charge"
    RESOLUE = "RESOLUE", "Résolue"


class AlerteAtelier(models.Model):
    dossier = models.ForeignKey(Dossier, verbose_name="dossier", related_name="alertes", on_delete=models.CASCADE)
    titre = models.CharField("titre", max_length=200)
    description = models.TextField("description", blank=True)
    gravite = models.CharField("gravité", max_length=20, choices=Gravite.choices, default=Gravite.INFORMATION)
    auteur = models.ForeignKey(
        User, verbose_name="auteur", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    statut = models.CharField("statut", max_length=20, choices=AlerteStatut.choices, default=AlerteStatut.SIGNALEE)
    responsable = models.ForeignKey(
        User, verbose_name="responsable", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "alerte d'atelier"

    def __str__(self):
        return f"{self.titre} ({self.gravite})"


# Agenda — un seul module pour tous les profils (événements + planning
# hebdomadaire des commerciaux). Le planning n'est pas une deuxième table
# d'événements : c'est Evenement filtré par semaine — purement informatif,
# sans statut de soumission/validation séparé.

class TypeEvenement(models.TextChoices):
    REUNION_INTERNE = "REUNION_INTERNE", "Réunion interne"
    REUNION_EXTERNE = "REUNION_EXTERNE", "Réunion externe"
    RDV_CLIENT = "RDV_CLIENT", "Rendez-vous client"
    RDV_PROSPECT = "RDV_PROSPECT", "Rendez-vous prospect"
    VISITE_COMMERCIALE = "VISITE_COMMERCIALE", "Visite commerciale"
    PROSPECTION_TERRAIN = "PROSPECTION_TERRAIN", "Prospection terrain"
    SORTIE_PRO = "SORTIE_PRO", "Sortie professionnelle"
    EVENEMENT = "EVENEMENT", "Événement"
    FORMATION = "FORMATION", "Formation"
    AUTRE = "AUTRE", "Autre"


class Evenement(models.Model):
    titre = models.CharField("intitulé", max_length=200)
    type = models.CharField("type", max_length=30, choices=TypeEvenement.choices, default=TypeEvenement.AUTRE)
    date = models.DateField("date")
    date_fin = models.DateField("date de fin (événement sur plusieurs jours)", null=True, blank=True)
    heure_debut = models.TimeField("heure de début")
    heure_fin = models.TimeField("heure de fin")
    lieu = models.CharField("lieu / adresse", max_length=255, blank=True)
    participants = models.ManyToManyField(
        User, verbose_name="participants", related_name="evenements_participant", blank=True,
    )
    contact = models.ForeignKey(
        Contact, verbose_name="contact associé", related_name="evenements", on_delete=models.SET_NULL, null=True, blank=True,
    )
    dossier = models.ForeignKey(
        Dossier, verbose_name="dossier associé", related_name="evenements", on_delete=models.SET_NULL, null=True, blank=True,
    )
    description = models.TextField("description / objectif", blank=True)
    rappel_minutes_avant = models.PositiveIntegerField("rappel (minutes avant)", null=True, blank=True)
    createur = models.ForeignKey(
        User, verbose_name="créateur", related_name="evenements_crees", on_delete=models.SET_NULL, null=True, blank=True,
    )
    annule = models.BooleanField("annulé", default=False)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["date", "heure_debut"]
        verbose_name = "événement"

    def __str__(self):
        return f"{self.titre} — {self.date}"


# Planning hebdomadaire de prospection — cycle complet : le commercial
# planifie sa semaine (brouillon), la soumet, la CDV valide (les visites
# deviennent de vrais Evenement) ou renvoie avec un commentaire.

class PlanningEtat(models.TextChoices):
    BROUILLON = "BROUILLON", "Brouillon"
    SOUMIS = "SOUMIS", "Soumis"
    VALIDE = "VALIDE", "Validé"
    A_REVOIR = "A_REVOIR", "À revoir"


class Planning(models.Model):
    commercial = models.ForeignKey(User, verbose_name="commercial", related_name="plannings", on_delete=models.CASCADE)
    semaine = models.DateField("semaine (lundi)")
    etat = models.CharField("état", max_length=20, choices=PlanningEtat.choices, default=PlanningEtat.BROUILLON)
    soumis_le = models.DateTimeField("soumis le", null=True, blank=True)
    commentaire_cdv = models.TextField("commentaire de la CDV", blank=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-semaine"]
        verbose_name = "planning hebdomadaire"
        unique_together = ("commercial", "semaine")

    def __str__(self):
        return f"Planning {self.commercial} — semaine du {self.semaine}"


class ActiviteType(models.TextChoices):
    PROSPECTION = "PROSPECTION", "Prospection"
    VISITE_CLIENT = "VISITE_CLIENT", "Visite client"
    SUIVI_CLIENTS = "SUIVI_CLIENTS", "Suivi clients"
    ADMINISTRATION = "ADMINISTRATION", "Administration"
    RAPPORT_PLANNING = "RAPPORT_PLANNING", "Rapport planning"


class Creneau(models.TextChoices):
    MATIN = "MATIN", "Matin"
    APRES_MIDI = "APRES_MIDI", "Après-midi"


class ActivitePlanning(models.Model):
    planning = models.ForeignKey(Planning, verbose_name="planning", related_name="activites", on_delete=models.CASCADE)
    jour = models.PositiveSmallIntegerField("jour (0=lundi … 4=vendredi)")
    creneau = models.CharField("créneau", max_length=20, choices=Creneau.choices)
    type = models.CharField("type", max_length=20, choices=ActiviteType.choices, default=ActiviteType.PROSPECTION)
    contact = models.ForeignKey(
        Contact, verbose_name="contact", related_name="activites_planning", on_delete=models.SET_NULL, null=True, blank=True,
    )
    cible = models.CharField("cible", max_length=255, blank=True)
    # Tri-état : null = pas encore renseigné, True/False = réalisée ou non.
    realisee = models.BooleanField("réalisée", null=True, blank=True, default=None)
    compte_rendu = models.TextField("compte-rendu", blank=True)

    class Meta:
        ordering = ["jour", "creneau"]
        verbose_name = "activité de planning"
        verbose_name_plural = "activités de planning"

    def __str__(self):
        return f"{self.get_type_display()} — {self.cible or self.contact}"


# Rapports commerciaux — hebdomadaire et mensuel, sur le modèle du « RAPPORT
# HEBDOMADAIRE SUR LES VENTES ET LES PROSPECTIONS » (template papier de la
# direction commerciale). Le commercial le prépare (pré-rempli depuis ses
# dossiers et son planning), le soumet ; la CDV le vise (signature DVC) et la
# DG le valide (signature DC). Les indicateurs a/b/c/d du template sont
# calculés côté serveur (voir crm/rapports.py#indicateurs).

class RapportType(models.TextChoices):
    HEBDOMADAIRE = "HEBDOMADAIRE", "Hebdomadaire"
    MENSUEL = "MENSUEL", "Mensuel"


class Rapport(models.Model):
    commercial = models.ForeignKey(User, verbose_name="commercial", related_name="rapports", on_delete=models.CASCADE)
    type = models.CharField("type", max_length=20, choices=RapportType.choices, default=RapportType.HEBDOMADAIRE)
    periode_debut = models.DateField("début de période")
    periode_fin = models.DateField("fin de période")
    observations_generales = models.TextField("observations générales", blank=True)
    # Généré automatiquement (vendredi / fin de mois) — voir crm/rapports.py.
    genere_le = models.DateTimeField("généré le", null=True, blank=True)
    actualise_le = models.DateTimeField("actualisé le", null=True, blank=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)
    updated_at = models.DateTimeField("modifié le", auto_now=True)

    class Meta:
        ordering = ["-periode_debut", "commercial__first_name"]
        verbose_name = "rapport commercial"
        verbose_name_plural = "rapports commerciaux"
        unique_together = ("commercial", "type", "periode_debut")

    def __str__(self):
        return f"Rapport {self.get_type_display().lower()} {self.commercial} — {self.periode_debut}"


class RapportAction(models.TextChoices):
    PROSPECTION = "PROSPECTION", "Prospection"
    VISITE = "VISITE", "Visite / rendez-vous"
    PROFORMA = "PROFORMA", "Proforma"
    FACTURE = "FACTURE", "Facture"
    RELANCE = "RELANCE", "Relance"
    SUIVI = "SUIVI", "Suivi"
    AUTRE = "AUTRE", "Autre"


class LigneRapport(models.Model):
    rapport = models.ForeignKey(Rapport, verbose_name="rapport", related_name="lignes", on_delete=models.CASCADE)
    ordre = models.PositiveIntegerField("ordre", default=0)
    contact = models.ForeignKey(
        Contact, verbose_name="client", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    dossier = models.ForeignKey(
        Dossier, verbose_name="dossier", related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    client = models.CharField("client (libellé)", max_length=200)
    besoin = models.TextField("besoin", blank=True)
    action = models.CharField("action", max_length=20, choices=RapportAction.choices, default=RapportAction.PROSPECTION)
    montant_proforma = models.DecimalField("montant proforma", max_digits=14, decimal_places=0, default=0)
    montant_facture = models.DecimalField("montant facturé", max_digits=14, decimal_places=0, default=0)
    commentaire = models.TextField("commentaires & observations", blank=True)

    class Meta:
        ordering = ["ordre", "id"]
        verbose_name = "ligne de rapport"

    def __str__(self):
        return f"{self.client} — {self.get_action_display()}"


# Appareils mobiles — jeton Expo Push de chaque téléphone connecté à
# l'application IMAN Atelier, pour envoyer des notifications même quand
# l'application est fermée (voir crm/push.py).

class AppareilMobile(models.Model):
    utilisateur = models.ForeignKey(User, verbose_name="utilisateur", related_name="appareils", on_delete=models.CASCADE)
    jeton_expo = models.CharField("jeton Expo Push", max_length=255, unique=True)
    plateforme = models.CharField("plateforme", max_length=20, blank=True)
    actif = models.BooleanField("actif", default=True)
    created_at = models.DateTimeField("enregistré le", auto_now_add=True)
    derniere_utilisation = models.DateTimeField("dernière utilisation", auto_now=True)

    class Meta:
        verbose_name = "appareil mobile"
        verbose_name_plural = "appareils mobiles"

    def __str__(self):
        return f"{self.utilisateur} — {self.plateforme or 'mobile'}"


# Objectifs de chiffre d'affaires — la DG fixe l'objectif du mois, la CDV le
# répartit par portefeuille (chaque commercial RIS / RCC / RCB). Avancement :
# crm/views_objectifs.py (même définition du CA que la page Finance).

class ObjectifMensuel(models.Model):
    annee = models.PositiveSmallIntegerField("année")
    mois = models.PositiveSmallIntegerField("mois")
    montant = models.DecimalField("objectif de CA (FCFA)", max_digits=14, decimal_places=0)
    fixe_par = models.ForeignKey(User, verbose_name="fixé par", related_name="+", on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)
    updated_at = models.DateTimeField("modifié le", auto_now=True)

    class Meta:
        ordering = ["-annee", "-mois"]
        unique_together = ("annee", "mois")
        verbose_name = "objectif mensuel de CA"
        verbose_name_plural = "objectifs mensuels de CA"

    def __str__(self):
        return f"Objectif {self.mois:02d}/{self.annee} — {self.montant} FCFA"


class ObjectifPortefeuille(models.Model):
    objectif = models.ForeignKey(ObjectifMensuel, verbose_name="objectif du mois", related_name="repartition", on_delete=models.CASCADE)
    commercial = models.ForeignKey(User, verbose_name="commercial (portefeuille)", related_name="objectifs", on_delete=models.CASCADE)
    montant = models.DecimalField("objectif (FCFA)", max_digits=14, decimal_places=0)
    reparti_par = models.ForeignKey(User, verbose_name="réparti par", related_name="+", on_delete=models.SET_NULL, null=True, blank=True)
    updated_at = models.DateTimeField("modifié le", auto_now=True)

    class Meta:
        unique_together = ("objectif", "commercial")
        verbose_name = "objectif de portefeuille"
        verbose_name_plural = "objectifs de portefeuille"

    def __str__(self):
        return f"{self.objectif} — {self.commercial}"
