from decimal import Decimal

from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from .models import (
    ActivitePlanning, AlerteAtelier, Contact, DemandeValidation, DocumentDossier, Dossier, DossierHistorique,
    Division, Evenement, Interaction, InteractionPieceJointe, MessageAtelier, Passation, Personne,
    PieceJointeAtelier, Planning, Prestation, ReactionMessage, Tache, User,
)


class EmailTokenObtainPairSerializer(TokenObtainPairSerializer):
    """Ajoute le rôle, la division et le nom dans le token, pour que le
    front sache vers quel dashboard rediriger juste après la connexion."""

    @classmethod
    def ajouter_claims(cls, token, user):
        token["role"] = user.role
        token["role_display"] = user.get_role_display() if user.role else None
        token["division"] = user.division.name if user.division else None
        token["first_name"] = user.first_name
        token["last_name"] = user.last_name
        token["profile_picture"] = user.profile_picture.url if user.profile_picture else None
        token["is_superuser"] = user.is_superuser

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        cls.ajouter_claims(token, user)
        return token


class TokenRefreshAvecClaimsSerializer(TokenRefreshSerializer):
    """Comme TokenRefreshSerializer, mais recharge rôle/division/nom/photo
    depuis la base à chaque renouvellement de jeton — sinon une modification
    de profil (voir /auth/profil/) ou un changement fait par un admin ne se
    refléterait qu'à la prochaine connexion complète."""

    def validate(self, attrs):
        data = super().validate(attrs)
        refresh = RefreshToken(attrs["refresh"])
        try:
            user = User.objects.get(pk=refresh["user_id"])
        except User.DoesNotExist:
            return data
        access = AccessToken(data["access"])
        EmailTokenObtainPairSerializer.ajouter_claims(access, user)
        data["access"] = str(access)
        return data


class DivisionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Division
        fields = ["id", "name"]


class UserSerializer(serializers.ModelSerializer):
    role_display = serializers.CharField(source="get_role_display", read_only=True)
    division_name = serializers.SerializerMethodField()
    password = serializers.CharField(write_only=True, required=False)

    class Meta:
        model = User
        fields = ["id","email","first_name", "last_name", "password","role","role_display", "division","division_name","profile_picture", "is_active","date_joined",
        ]
        read_only_fields = ["id", "date_joined"]

    def get_division_name(self, obj):
        return obj.division.name if obj.division else None

    def create(self, validated_data):
        password = validated_data.pop("password", None)
        user = User(**validated_data)
        user.set_password(password or "1234")
        user.save()
        return user

    def update(self, instance, validated_data):
        password = validated_data.pop("password", None)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        if password:
            instance.set_password(password)
        instance.save()
        return instance


# Contacts — carnet de relations de l'agence

class PersonneSerializer(serializers.ModelSerializer):
    class Meta:
        model = Personne
        fields = "__all__"


class InteractionPieceJointeSerializer(serializers.ModelSerializer):
    # Liste explicite qui exclut `fichier` : ce champ n'a pas de `.url`
    # utilisable (stockage privé, jamais servi directement) — le front
    # télécharge via l'id, pas via une URL de fichier.
    class Meta:
        model = InteractionPieceJointe
        fields = ["id", "interaction", "nom_original", "taille", "type_mime", "ajoute_par", "created_at"]


class InteractionSerializer(serializers.ModelSerializer):
    pieces_jointes = InteractionPieceJointeSerializer(many=True, read_only=True)

    class Meta:
        model = Interaction
        fields = "__all__"


# Dossiers — affaires commerciales et partenariats

class TacheSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tache
        fields = "__all__"


class PrestationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Prestation
        fields = "__all__"


class DossierHistoriqueSerializer(serializers.ModelSerializer):
    class Meta:
        model = DossierHistorique
        fields = "__all__"


class DocumentDossierSerializer(serializers.ModelSerializer):
    # Même exception que InteractionPieceJointeSerializer : on exclut
    # `fichier`, stockage privé sans `.url` exploitable.
    class Meta:
        model = DocumentDossier
        fields = ["id", "dossier", "nom", "categorie", "depose_par", "created_at"]


class PassationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Passation
        fields = "__all__"


class DemandeValidationSerializer(serializers.ModelSerializer):
    class Meta:
        model = DemandeValidation
        fields = "__all__"


class DossierSerializer(serializers.ModelSerializer):
    prestations = PrestationSerializer(many=True, read_only=True)
    historique = DossierHistoriqueSerializer(many=True, read_only=True)
    documents = DocumentDossierSerializer(many=True, read_only=True)
    taches = TacheSerializer(many=True, read_only=True)
    passations = PassationSerializer(many=True, read_only=True)
    demandes_validation = DemandeValidationSerializer(many=True, read_only=True)
    interactions = InteractionSerializer(many=True, read_only=True)
    # Chiffre d'affaires du dossier — somme des montants de ses prestations
    # (voir étape 5, aucun module proforma/facture séparé).
    montant_total = serializers.SerializerMethodField()
    # Nom du client inclus directement : évite au front un appel par dossier.
    contact_name = serializers.SerializerMethodField()

    class Meta:
        model = Dossier
        fields = "__all__"

    def get_contact_name(self, obj):
        c = obj.contact
        return (c.organisation or c.nom_particulier) if c else None

    def get_montant_total(self, obj):
        return sum((p.montant for p in obj.prestations.all()), Decimal("0"))


class ContactSerializer(serializers.ModelSerializer):
    # Juste pour afficher les interlocuteurs et l'historique avec le contact :
    # read_only, donc ça ne touche pas à la création/modification d'un contact.
    personnes = PersonneSerializer(many=True, read_only=True)
    interactions = InteractionSerializer(many=True, read_only=True)
    dossiers = DossierSerializer(many=True, read_only=True)
    taches = TacheSerializer(many=True, read_only=True)

    class Meta:
        model = Contact
        fields = "__all__"


# Atelier — collaboration en temps réel autour d'un dossier

class PieceJointeAtelierSerializer(serializers.ModelSerializer):
    # Même exception que InteractionPieceJointeSerializer : stockage privé,
    # pas de `.url` exploitable — le front télécharge via l'id.
    class Meta:
        model = PieceJointeAtelier
        fields = ["id", "message", "nom_original", "taille", "type_mime", "created_at"]


class ReactionMessageSerializer(serializers.ModelSerializer):
    utilisateur_name = serializers.SerializerMethodField()

    class Meta:
        model = ReactionMessage
        fields = ["id", "message", "utilisateur", "utilisateur_name", "emoji"]

    def get_utilisateur_name(self, obj):
        return obj.utilisateur.get_full_name()


class MessageAtelierSerializer(serializers.ModelSerializer):
    auteur_name = serializers.SerializerMethodField()
    pieces_jointes = PieceJointeAtelierSerializer(many=True, read_only=True)
    reactions = ReactionMessageSerializer(many=True, read_only=True)

    class Meta:
        model = MessageAtelier
        fields = ["id", "dossier", "auteur", "auteur_name", "texte", "annonce", "created_at", "pieces_jointes", "reactions"]

    def get_auteur_name(self, obj):
        return obj.auteur.get_full_name() if obj.auteur else None


class AlerteAtelierSerializer(serializers.ModelSerializer):
    auteur_name = serializers.SerializerMethodField()
    responsable_name = serializers.SerializerMethodField()
    gravite_display = serializers.CharField(source="get_gravite_display", read_only=True)
    statut_display = serializers.CharField(source="get_statut_display", read_only=True)

    class Meta:
        model = AlerteAtelier
        fields = [
            "id", "dossier", "titre", "description", "gravite", "gravite_display", "auteur", "auteur_name",
            "statut", "statut_display", "responsable", "responsable_name", "created_at",
        ]

    def get_auteur_name(self, obj):
        return obj.auteur.get_full_name() if obj.auteur else None

    def get_responsable_name(self, obj):
        return obj.responsable.get_full_name() if obj.responsable else None


# Agenda

class EvenementSerializer(serializers.ModelSerializer):
    # Inclus pour éviter au front un appel par événement.
    contact_name = serializers.SerializerMethodField()
    dossier_reference = serializers.SerializerMethodField()

    class Meta:
        model = Evenement
        fields = "__all__"

    def get_contact_name(self, obj):
        c = obj.contact
        return (c.organisation or c.nom_particulier) if c else None

    def get_dossier_reference(self, obj):
        return obj.dossier.reference if obj.dossier_id else None


# Planning hebdomadaire de prospection

class ActivitePlanningSerializer(serializers.ModelSerializer):
    contact_name = serializers.SerializerMethodField()
    type_display = serializers.CharField(source="get_type_display", read_only=True)
    creneau_display = serializers.CharField(source="get_creneau_display", read_only=True)

    class Meta:
        model = ActivitePlanning
        fields = ["id", "planning", "jour", "creneau", "creneau_display", "type", "type_display", "contact", "contact_name", "cible", "realisee", "compte_rendu"]

    def get_contact_name(self, obj):
        if not obj.contact:
            return None
        return obj.contact.organisation or obj.contact.nom_particulier


class PlanningSerializer(serializers.ModelSerializer):
    activites = ActivitePlanningSerializer(many=True, read_only=True)
    commercial_name = serializers.SerializerMethodField()
    etat_display = serializers.CharField(source="get_etat_display", read_only=True)

    class Meta:
        model = Planning
        fields = ["id", "commercial", "commercial_name", "semaine", "etat", "etat_display", "soumis_le", "commentaire_cdv", "created_at", "activites"]

    def get_commercial_name(self, obj):
        return obj.commercial.nom_affiche()


# Rapports commerciaux (hebdomadaire / mensuel)

class LigneRapportSerializer(serializers.ModelSerializer):
    action_display = serializers.CharField(source="get_action_display", read_only=True)
    dossier_reference = serializers.SerializerMethodField()

    class Meta:
        from .models import LigneRapport
        model = LigneRapport
        fields = [
            "id", "ordre", "contact", "dossier", "dossier_reference", "client", "besoin", "action", "action_display",
            "montant_proforma", "montant_facture", "commentaire",
        ]

    def get_dossier_reference(self, obj):
        return obj.dossier.reference if obj.dossier else None


class RapportSerializer(serializers.ModelSerializer):
    lignes = LigneRapportSerializer(many=True, read_only=True)
    commercial_name = serializers.SerializerMethodField()
    commercial_role = serializers.CharField(source="commercial.role", read_only=True)
    segment = serializers.SerializerMethodField()
    type_display = serializers.CharField(source="get_type_display", read_only=True)
    periode_libelle = serializers.SerializerMethodField()
    indicateurs = serializers.SerializerMethodField()

    class Meta:
        from .models import Rapport
        model = Rapport
        fields = [
            "id", "commercial", "commercial_name", "commercial_role", "segment", "type", "type_display",
            "periode_debut", "periode_fin", "periode_libelle", "observations_generales",
            "genere_le", "actualise_le", "created_at", "updated_at", "lignes", "indicateurs",
        ]

    def get_commercial_name(self, obj):
        return obj.commercial.nom_affiche()

    def get_segment(self, obj):
        from .rapports import segment_de
        return segment_de(obj.commercial)

    def get_periode_libelle(self, obj):
        from .rapports import libelle_periode
        return libelle_periode(obj)

    def get_indicateurs(self, obj):
        from .rapports import indicateurs
        return indicateurs(obj)
