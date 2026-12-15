"""Authentification et API."""
from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenBlacklistView

from .views_finance import finance
from .views_objectifs import fixer_objectif, objectifs_annee, objectifs_du_mois, repartir_objectif
from .views_validations import (
    commenter_validation, detail_validation, mes_validations, nouvelle_version_validation, relancer_validation,
)
from .views_mobile import creer_contact_mobile, enregistrer_appareil, moi, retirer_appareil, synchro
from .views_rapports import detail_rapport, lister_rapports, modifier_rapport, preremplir_rapport
from .views import (
    DivisionViewSet, EmailTokenObtainPairView, EmailTokenRefreshView, UserViewSet,
    affecter_contact, ajouter_note_dossier, ajouter_pieces_jointes, ajouter_suivi_dossier, annuler_evenement,
    archiver_dossier, changer_mon_mot_de_passe, chiffre_affaires, creer_contact, creer_dossier, creer_evenement,
    creer_interaction, creer_interaction_dossier, creer_prestation, creer_prospect_depuis_activite,
    creer_tache_dossier, creer_tache_libre, definir_personnes,
    demander_validation, deposer_document_dossier, detail_contact, detail_dossier, detail_evenement,
    envoyer_message_atelier, fil_atelier, lister_ateliers, lister_contacts, lister_demandes_validation,
    lister_dossiers, lister_evenements, lister_passations_en_attente, lister_taches, marquer_atelier_lu,
    modifier_activites_planning, modifier_contact, modifier_dossier, modifier_evenement, modifier_mon_profil,
    modifier_prestation, modifier_tache, obtenir_planning, prendre_en_charge_alerte, prendre_en_charge_passation,
    reaffecter_contact, reaffecter_dossier, reagir_message, realiser_activite_planning, renvoyer_passation,
    renvoyer_planning, repondre_demande_validation, resoudre_alerte, signaler_alerte, soumettre_planning,
    supprimer_document_dossier, supprimer_evenement, supprimer_piece_jointe, supprimer_prestation, supprimer_tache,
    telecharger_document_dossier, telecharger_piece_jointe, telecharger_piece_jointe_atelier, transmettre_dossier,
    valider_planning,
)

router = DefaultRouter()
router.register("users", UserViewSet, basename="user")
router.register("divisions", DivisionViewSet, basename="division")

urlpatterns = [
    path("auth/token/", EmailTokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("auth/token/refresh/", EmailTokenRefreshView.as_view(), name="token_refresh"),
    # Déconnexion : le refresh token est révoqué (liste noire), il ne peut plus servir.
    path("auth/token/blacklist/", TokenBlacklistView.as_view(), name="token_blacklist"),
    # Paramètres du compte de l'utilisateur connecté (photo, nom, mot de passe).
    path("auth/profil/", modifier_mon_profil, name="modifier-mon-profil"),
    path("auth/mot-de-passe/", changer_mon_mot_de_passe, name="changer-mon-mot-de-passe"),

    path("contacts/", lister_contacts, name="contact-lister"),
    path("contacts/creer/", creer_contact, name="contact-creer"),
    path("contacts/<int:contact_id>/", detail_contact, name="contact-detail"),
    path("contacts/<int:contact_id>/modifier/", modifier_contact, name="contact-modifier"),
    path("contacts/<int:contact_id>/affecter/", affecter_contact, name="contact-affecter"),
    path("contacts/<int:contact_id>/reaffecter/", reaffecter_contact, name="contact-reaffecter"),
    path("contacts/<int:contact_id>/personnes/", definir_personnes, name="contact-definir-personnes"),

    path("interactions/creer/", creer_interaction, name="interaction-creer"),
    path("interactions/<int:interaction_id>/pieces-jointes/", ajouter_pieces_jointes, name="interaction-pieces-jointes-ajouter"),
    path("interactions/pieces-jointes/<int:piece_id>/telecharger/", telecharger_piece_jointe, name="piece-jointe-telecharger"),
    path("interactions/pieces-jointes/<int:piece_id>/", supprimer_piece_jointe, name="piece-jointe-supprimer"),

    path("validations/", mes_validations, name="validations"),
    path("validations/<int:demande_id>/", detail_validation, name="validation-detail"),
    path("validations/<int:demande_id>/commentaires/", commenter_validation, name="validation-commenter"),
    path("validations/<int:demande_id>/relancer/", relancer_validation, name="validation-relancer"),
    path("validations/<int:demande_id>/nouvelle-version/", nouvelle_version_validation, name="validation-nouvelle-version"),
    path("dossiers/", lister_dossiers, name="dossier-lister"),
    path("dossiers/creer/", creer_dossier, name="dossier-creer"),
    path("dossiers/passations-en-attente/", lister_passations_en_attente, name="dossier-passations-en-attente"),
    path("dossiers/passations/<int:passation_id>/prendre-en-charge/", prendre_en_charge_passation, name="dossier-passation-prendre-en-charge"),
    path("dossiers/passations/<int:passation_id>/renvoyer/", renvoyer_passation, name="dossier-passation-renvoyer"),
    path("dossiers/demandes-validation/", lister_demandes_validation, name="dossier-demandes-validation-lister"),
    path("dossiers/demandes-validation/<int:demande_id>/repondre/", repondre_demande_validation, name="dossier-demande-validation-repondre"),
    path("dossiers/<int:dossier_id>/", detail_dossier, name="dossier-detail"),
    path("dossiers/<int:dossier_id>/modifier/", modifier_dossier, name="dossier-modifier"),
    path("dossiers/<int:dossier_id>/archiver/", archiver_dossier, name="dossier-archiver"),
    path("dossiers/<int:dossier_id>/reaffecter/", reaffecter_dossier, name="dossier-reaffecter"),
    path("dossiers/<int:dossier_id>/transmettre/", transmettre_dossier, name="dossier-transmettre"),
    path("dossiers/<int:dossier_id>/demander-validation/", demander_validation, name="dossier-demander-validation"),
    path("dossiers/<int:dossier_id>/historique/", ajouter_note_dossier, name="dossier-historique-ajouter"),
    path("dossiers/<int:dossier_id>/suivi/", ajouter_suivi_dossier, name="dossier-suivi-ajouter"),
    path("dossiers/<int:dossier_id>/interactions/creer/", creer_interaction_dossier, name="dossier-interaction-creer"),
    path("dossiers/<int:dossier_id>/taches/creer/", creer_tache_dossier, name="dossier-tache-creer"),

    path("dossiers/<int:dossier_id>/prestations/creer/", creer_prestation, name="prestation-creer"),
    path("prestations/<int:prestation_id>/modifier/", modifier_prestation, name="prestation-modifier"),
    path("prestations/<int:prestation_id>/", supprimer_prestation, name="prestation-supprimer"),
    path("taches/", lister_taches, name="tache-lister"),
    path("taches/creer/", creer_tache_libre, name="tache-creer-libre"),
    path("taches/<int:tache_id>/modifier/", modifier_tache, name="tache-modifier"),
    path("taches/<int:tache_id>/", supprimer_tache, name="tache-supprimer"),

    path("dossiers/<int:dossier_id>/documents/", deposer_document_dossier, name="document-dossier-deposer"),
    path("dossiers/documents/<int:document_id>/telecharger/", telecharger_document_dossier, name="document-dossier-telecharger"),
    path("dossiers/documents/<int:document_id>/", supprimer_document_dossier, name="document-dossier-supprimer"),

    path("ateliers/", lister_ateliers, name="atelier-lister"),
    path("dossiers/<int:dossier_id>/atelier/fil/", fil_atelier, name="atelier-fil"),
    path("dossiers/<int:dossier_id>/atelier/messages/", envoyer_message_atelier, name="atelier-message-envoyer"),
    path("dossiers/<int:dossier_id>/atelier/lu/", marquer_atelier_lu, name="atelier-marquer-lu"),
    path("dossiers/<int:dossier_id>/atelier/alertes/", signaler_alerte, name="atelier-alerte-signaler"),
    path("atelier/messages/<int:message_id>/reagir/", reagir_message, name="atelier-message-reagir"),
    path("atelier/pieces-jointes/<int:piece_id>/telecharger/", telecharger_piece_jointe_atelier, name="atelier-piece-jointe-telecharger"),
    path("atelier/alertes/<int:alerte_id>/prendre-en-charge/", prendre_en_charge_alerte, name="atelier-alerte-prendre-en-charge"),
    path("atelier/alertes/<int:alerte_id>/resoudre/", resoudre_alerte, name="atelier-alerte-resoudre"),

    path("evenements/", lister_evenements, name="evenement-lister"),
    path("evenements/creer/", creer_evenement, name="evenement-creer"),
    path("evenements/<int:evenement_id>/", detail_evenement, name="evenement-detail"),
    path("evenements/<int:evenement_id>/modifier/", modifier_evenement, name="evenement-modifier"),
    path("evenements/<int:evenement_id>/annuler/", annuler_evenement, name="evenement-annuler"),
    path("evenements/<int:evenement_id>/supprimer/", supprimer_evenement, name="evenement-supprimer"),

    path("plannings/<str:semaine>/", obtenir_planning, name="planning-obtenir"),
    path("plannings/<int:planning_id>/activites/", modifier_activites_planning, name="planning-activites-modifier"),
    path("plannings/<int:planning_id>/soumettre/", soumettre_planning, name="planning-soumettre"),
    path("plannings/<int:planning_id>/valider/", valider_planning, name="planning-valider"),
    path("plannings/<int:planning_id>/renvoyer/", renvoyer_planning, name="planning-renvoyer"),
    path("activites-planning/<int:activite_id>/realiser/", realiser_activite_planning, name="activite-planning-realiser"),
    path("activites-planning/<int:activite_id>/creer-prospect/", creer_prospect_depuis_activite, name="activite-planning-creer-prospect"),

    path("ca/", chiffre_affaires, name="chiffre-affaires"),
    path("finance/", finance, name="finance"),

    path("objectifs/", objectifs_du_mois, name="objectifs"),
    path("objectifs/annee/", objectifs_annee, name="objectifs-annee"),
    path("objectifs/fixer/", fixer_objectif, name="objectifs-fixer"),
    path("objectifs/repartir/", repartir_objectif, name="objectifs-repartir"),
    path("rapports/", lister_rapports, name="rapport-lister"),
    path("rapports/<int:rapport_id>/", detail_rapport, name="rapport-detail"),
    path("rapports/<int:rapport_id>/modifier/", modifier_rapport, name="rapport-modifier"),
    path("rapports/<int:rapport_id>/preremplir/", preremplir_rapport, name="rapport-preremplir"),

    path("auth/me/", moi, name="auth-me"),
    path("appareils/", enregistrer_appareil, name="appareil-enregistrer"),
    path("appareils/retirer/", retirer_appareil, name="appareil-retirer"),
    path("mobile/synchro/", synchro, name="mobile-synchro"),
    path("mobile/contacts/", creer_contact_mobile, name="mobile-contact-creer"),

    path("", include(router.urls)),
]
