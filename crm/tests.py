import itertools
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APITestCase

from .models import (
    AlerteStatut, Contact, ContactStatut, ContactType, Dossier, DossierCategorie, DossierStatut, Division,
    Evenement, HistoriqueType, Interaction, MessageAtelier, DossierHistorique, Tache, User,
)
from .permissions import atelier_participants, peut_voir_atelier

_compteur_reference = itertools.count(1)


def creer_utilisateur(email, role, division=None, **kwargs):
    return User.objects.create_user(email=email, password="x", role=role, division=division, **kwargs)


def creer_contact(commercial_responsable=None, cree_par=None):
    return Contact.objects.create(
        type=ContactType.PME, statut=ContactStatut.CLIENT, organisation="Acme",
        commercial_responsable=commercial_responsable, cree_par=cree_par,
    )


def creer_dossier(contact, responsable=None, commercial_proprietaire=None, division=None, createur=None):
    dossier = Dossier.objects.create(
        reference=f"DOS-TEST-{next(_compteur_reference):04d}",
        contact=contact, titre="Campagne test", categorie=DossierCategorie.CLIENT,
        statut=DossierStatut.PRIS_EN_CHARGE, responsable=responsable,
        commercial_proprietaire=commercial_proprietaire, division=division, cree_par=createur,
    )
    DossierHistorique.objects.create(
        dossier=dossier, type=HistoriqueType.CREATION, auteur=createur, description="Dossier créé.",
    )
    return dossier


class AtelierPermissionsTests(APITestCase):
    def setUp(self):
        self.division_ventes = Division.objects.create(name="Ventes")
        self.division_marketing = Division.objects.create(name="Marketing")
        self.dg = creer_utilisateur("dg@iman.ne", "DG")
        self.commercial = creer_utilisateur("ris@iman.ne", "RIS", division=self.division_ventes)
        self.autre_commercial = creer_utilisateur("rcb@iman.ne", "RCB", division=self.division_ventes)
        self.cdm = creer_utilisateur("cdm@iman.ne", "CDM", division=self.division_marketing)
        self.contact = creer_contact(commercial_responsable=self.commercial)
        self.dossier = creer_dossier(
            self.contact, responsable=self.commercial, commercial_proprietaire=self.commercial,
            division=self.division_ventes, createur=self.commercial,
        )

    def test_dg_voit_tout(self):
        self.assertTrue(peut_voir_atelier(self.dg, self.dossier))

    def test_commercial_proprietaire_voit_son_dossier(self):
        self.assertTrue(peut_voir_atelier(self.commercial, self.dossier))

    def test_autre_commercial_ne_voit_pas(self):
        self.assertFalse(peut_voir_atelier(self.autre_commercial, self.dossier))

    def test_chef_division_sans_prestation_ne_voit_pas(self):
        self.assertFalse(peut_voir_atelier(self.cdm, self.dossier))

    def test_chef_division_avec_prestation_voit(self):
        self.dossier.prestations.create(nom="Création graphique", division=self.division_marketing)
        self.assertTrue(peut_voir_atelier(self.cdm, self.dossier))

    def test_participants_atelier(self):
        participants = atelier_participants(self.dossier)
        self.assertIn(self.dg, participants)
        self.assertIn(self.commercial, participants)
        self.assertNotIn(self.autre_commercial, participants)


class AtelierApiTests(APITestCase):
    def setUp(self):
        self.division = Division.objects.create(name="Ventes")
        self.commercial = creer_utilisateur("ris2@iman.ne", "RIS", division=self.division)
        self.autre = creer_utilisateur("rcb2@iman.ne", "RCB", division=self.division)
        self.contact = creer_contact(commercial_responsable=self.commercial)
        self.dossier = creer_dossier(
            self.contact, responsable=self.commercial, commercial_proprietaire=self.commercial,
            division=self.division, createur=self.commercial,
        )

    def test_dossier_inexistant_renvoie_404_pas_500(self):
        self.client.force_authenticate(self.commercial)
        resp = self.client.get("/api/v1/dossiers/999999/atelier/fil/")
        self.assertEqual(resp.status_code, 404)

    def test_non_participant_ne_peut_pas_lire_le_fil(self):
        self.client.force_authenticate(self.autre)
        resp = self.client.get(f"/api/v1/dossiers/{self.dossier.id}/atelier/fil/")
        self.assertEqual(resp.status_code, 403)

    def test_envoyer_et_lire_message(self):
        self.client.force_authenticate(self.commercial)
        resp = self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/messages/", {"texte": "Bonjour"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(MessageAtelier.objects.filter(dossier=self.dossier).count(), 1)

        resp = self.client.get(f"/api/v1/dossiers/{self.dossier.id}/atelier/fil/")
        self.assertEqual(resp.status_code, 200)
        types = {item["type"] for item in resp.data}
        self.assertIn("message", types)
        self.assertIn("historique", types)  # l'entrée CREATION du setUp

    def test_piece_jointe_televersee_est_telechargeable(self):
        self.client.force_authenticate(self.commercial)
        fichier = SimpleUploadedFile("plan.pdf", b"contenu", content_type="application/pdf")
        resp = self.client.post(
            f"/api/v1/dossiers/{self.dossier.id}/atelier/messages/", {"texte": "Voir pièce jointe", "fichiers": [fichier]},
        )
        self.assertEqual(resp.status_code, 200)
        piece_id = resp.data["pieces_jointes"][0]["id"]

        resp = self.client.get(f"/api/v1/atelier/pieces-jointes/{piece_id}/telecharger/")
        self.assertEqual(resp.status_code, 200)

        self.client.force_authenticate(self.autre)
        resp = self.client.get(f"/api/v1/atelier/pieces-jointes/{piece_id}/telecharger/")
        self.assertEqual(resp.status_code, 403)

    def test_message_vide_refuse(self):
        self.client.force_authenticate(self.commercial)
        resp = self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/messages/", {"texte": ""})
        self.assertEqual(resp.status_code, 400)

    def test_reaction_toggle(self):
        self.client.force_authenticate(self.commercial)
        self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/messages/", {"texte": "Bonjour"})
        message = MessageAtelier.objects.first()

        resp = self.client.post(f"/api/v1/atelier/messages/{message.id}/reagir/", {"emoji": "👍"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["action"], "ajoutee")

        resp = self.client.post(f"/api/v1/atelier/messages/{message.id}/reagir/", {"emoji": "👍"})
        self.assertEqual(resp.data["action"], "retiree")

    def test_lister_ateliers_non_lus(self):
        self.client.force_authenticate(self.commercial)
        self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/messages/", {"texte": "Un message"})

        resp = self.client.get("/api/v1/ateliers/")
        atelier = next(a for a in resp.data if a["dossier"]["id"] == self.dossier.id)
        self.assertEqual(atelier["non_lus"], 1)

        self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/lu/")
        resp = self.client.get("/api/v1/ateliers/")
        atelier = next(a for a in resp.data if a["dossier"]["id"] == self.dossier.id)
        self.assertEqual(atelier["non_lus"], 0)

    def test_signaler_prendre_en_charge_resoudre_alerte(self):
        self.client.force_authenticate(self.commercial)
        resp = self.client.post(
            f"/api/v1/dossiers/{self.dossier.id}/atelier/alertes/",
            {"titre": "Retard fournisseur", "gravite": "CRITIQUE"},
        )
        self.assertEqual(resp.status_code, 200)
        alerte_id = resp.data["id"]
        self.assertEqual(resp.data["statut"], "SIGNALEE")

        resp = self.client.post(f"/api/v1/atelier/alertes/{alerte_id}/prendre-en-charge/")
        self.assertEqual(resp.data["statut"], AlerteStatut.PRISE_EN_CHARGE)

        resp = self.client.post(f"/api/v1/atelier/alertes/{alerte_id}/resoudre/")
        self.assertEqual(resp.data["statut"], AlerteStatut.RESOLUE)

    def test_lister_alertes_ouvertes_du_dossier(self):
        self.client.force_authenticate(self.commercial)
        self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/alertes/", {"titre": "Mineur", "gravite": "INFORMATION"})
        self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/alertes/", {"titre": "Urgent", "gravite": "CRITIQUE"})

        resp = self.client.get(f"/api/v1/dossiers/{self.dossier.id}/atelier/alertes/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 2)
        self.assertEqual(resp.data[0]["titre"], "Urgent")  # la plus grave en premier

        resolue_id = resp.data[1]["id"]
        self.client.post(f"/api/v1/atelier/alertes/{resolue_id}/prendre-en-charge/")
        self.client.post(f"/api/v1/atelier/alertes/{resolue_id}/resoudre/")
        resp = self.client.get(f"/api/v1/dossiers/{self.dossier.id}/atelier/alertes/")
        self.assertEqual(len(resp.data), 1)  # l'alerte résolue n'apparaît plus

    def test_prendre_en_charge_une_alerte_deja_prise_est_refuse(self):
        dg = creer_utilisateur("dg8@iman.ne", "DG")
        self.client.force_authenticate(self.commercial)
        resp = self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/alertes/", {"titre": "X", "gravite": "AVERTISSEMENT"})
        alerte_id = resp.data["id"]
        self.client.post(f"/api/v1/atelier/alertes/{alerte_id}/prendre-en-charge/")

        self.client.force_authenticate(dg)
        resp = self.client.post(f"/api/v1/atelier/alertes/{alerte_id}/prendre-en-charge/")
        self.assertEqual(resp.status_code, 400)

    def test_seule_la_personne_responsable_peut_resoudre(self):
        # ADCH voit tout (voit_tout) mais n'est pas DG/ADMIN : ne peut donc
        # pas résoudre à la place du responsable qui a pris en charge.
        adch = creer_utilisateur("adch@iman.ne", "ADCH")
        self.client.force_authenticate(self.commercial)
        resp = self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/alertes/", {"titre": "X", "gravite": "AVERTISSEMENT"})
        alerte_id = resp.data["id"]
        self.client.post(f"/api/v1/atelier/alertes/{alerte_id}/prendre-en-charge/")

        self.client.force_authenticate(adch)
        resp = self.client.post(f"/api/v1/atelier/alertes/{alerte_id}/resoudre/")
        self.assertEqual(resp.status_code, 403)

        self.client.force_authenticate(self.commercial)
        resp = self.client.post(f"/api/v1/atelier/alertes/{alerte_id}/resoudre/")
        self.assertEqual(resp.status_code, 200)

    def test_dg_peut_resoudre_a_la_place_du_responsable(self):
        dg = creer_utilisateur("dg7@iman.ne", "DG")
        self.client.force_authenticate(self.commercial)
        resp = self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/alertes/", {"titre": "X", "gravite": "AVERTISSEMENT"})
        alerte_id = resp.data["id"]
        self.client.post(f"/api/v1/atelier/alertes/{alerte_id}/prendre-en-charge/")

        self.client.force_authenticate(dg)
        resp = self.client.post(f"/api/v1/atelier/alertes/{alerte_id}/resoudre/")
        self.assertEqual(resp.status_code, 200)

    def test_alerte_sur_dossier_inexistant_404(self):
        self.client.force_authenticate(self.commercial)
        resp = self.client.post("/api/v1/dossiers/999999/atelier/alertes/", {"titre": "X"})
        self.assertEqual(resp.status_code, 404)

    def test_transmettre_puis_prendre_en_charge_diffuse_historique(self):
        """Vérifie que les vues existantes (passation) restent fonctionnelles
        et créent bien l'historique attendu dans le fil de l'atelier."""
        autre_division = Division.objects.create(name="Marketing")
        self.client.force_authenticate(self.commercial)
        resp = self.client.post(
            f"/api/v1/dossiers/{self.dossier.id}/transmettre/",
            {"division_destination": autre_division.id, "consigne": "À vous de jouer"},
        )
        self.assertEqual(resp.status_code, 200)
        self.dossier.refresh_from_db()
        self.assertTrue(
            DossierHistorique.objects.filter(dossier=self.dossier, type=HistoriqueType.PASSATION).exists()
        )

    def test_modifier_dossier_inexistant_404(self):
        self.client.force_authenticate(self.commercial)
        resp = self.client.put("/api/v1/dossiers/999999/modifier/", {"statut": "PRODUCTION"})
        self.assertEqual(resp.status_code, 404)


class VisibiliteDossiersTests(APITestCase):
    """Étape 2 — un commercial ne voit que ses dossiers, un chef de
    division ceux où sa division intervient, DG/ADMIN/CDV/ASCOM voient tout."""

    def setUp(self):
        self.div_a = Division.objects.create(name="Division A")
        self.div_b = Division.objects.create(name="Division B")
        self.dg = creer_utilisateur("dg2@iman.ne", "DG")
        self.ascom = creer_utilisateur("ascom@iman.ne", "ASCOM")
        self.ris = creer_utilisateur("ris3@iman.ne", "RIS", division=self.div_a)
        self.rcb = creer_utilisateur("rcb3@iman.ne", "RCB", division=self.div_a)
        self.cdm = creer_utilisateur("cdm2@iman.ne", "CDM", division=self.div_b)

        self.contact_ris = creer_contact(commercial_responsable=self.ris, cree_par=self.ris)
        self.dossier_ris = creer_dossier(
            self.contact_ris, responsable=self.ris, commercial_proprietaire=self.ris,
            division=self.div_a, createur=self.ris,
        )

    def test_rcb_ne_voit_pas_le_dossier_de_ris(self):
        self.client.force_authenticate(self.rcb)
        resp = self.client.get("/api/v1/dossiers/")
        self.assertNotIn(self.dossier_ris.id, [d["id"] for d in resp.data])

    def test_ris_voit_son_propre_dossier(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.get("/api/v1/dossiers/")
        self.assertIn(self.dossier_ris.id, [d["id"] for d in resp.data])

    def test_dg_et_ascom_voient_tout(self):
        for user in (self.dg, self.ascom):
            self.client.force_authenticate(user)
            resp = self.client.get("/api/v1/dossiers/")
            self.assertIn(self.dossier_ris.id, [d["id"] for d in resp.data])

    def test_cdm_sans_prestation_ne_voit_pas(self):
        self.client.force_authenticate(self.cdm)
        resp = self.client.get("/api/v1/dossiers/")
        self.assertNotIn(self.dossier_ris.id, [d["id"] for d in resp.data])
        resp = self.client.get(f"/api/v1/dossiers/{self.dossier_ris.id}/")
        self.assertEqual(resp.status_code, 403)

    def test_cdm_avec_prestation_voit(self):
        self.dossier_ris.prestations.create(nom="Création graphique", division=self.div_b)
        self.client.force_authenticate(self.cdm)
        resp = self.client.get(f"/api/v1/dossiers/{self.dossier_ris.id}/")
        self.assertEqual(resp.status_code, 200)

    def test_rcb_ne_peut_pas_modifier_le_dossier_de_ris(self):
        self.client.force_authenticate(self.rcb)
        resp = self.client.put(f"/api/v1/dossiers/{self.dossier_ris.id}/modifier/", {"titre": "Détourné"})
        self.assertEqual(resp.status_code, 403)

    def test_creer_dossier_renseigne_cree_par(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.post(
            "/api/v1/dossiers/creer/", {"contact": self.contact_ris.id, "titre": "Nouveau dossier"}, format="json",
        )
        self.assertEqual(resp.status_code, 200)
        dossier = Dossier.objects.get(pk=resp.data["id"])
        self.assertEqual(dossier.cree_par_id, self.ris.id)


class VisibiliteContactsTests(APITestCase):
    def setUp(self):
        self.dg = creer_utilisateur("dg3@iman.ne", "DG")
        self.ris = creer_utilisateur("ris4@iman.ne", "RIS")
        self.rcb = creer_utilisateur("rcb4@iman.ne", "RCB")
        self.cdm = creer_utilisateur("cdm3@iman.ne", "CDM")
        self.contact_ris = creer_contact(commercial_responsable=self.ris, cree_par=self.ris)

    def test_rcb_ne_voit_pas_le_contact_de_ris(self):
        self.client.force_authenticate(self.rcb)
        resp = self.client.get("/api/v1/contacts/")
        self.assertNotIn(self.contact_ris.id, [c["id"] for c in resp.data])
        resp = self.client.get(f"/api/v1/contacts/{self.contact_ris.id}/")
        self.assertEqual(resp.status_code, 403)

    def test_ris_voit_son_contact(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.get(f"/api/v1/contacts/{self.contact_ris.id}/")
        self.assertEqual(resp.status_code, 200)

    def test_cdm_voit_le_contact_qu_il_a_cree_sans_affectation(self):
        """Un contact créé par le CDM reste non affecté (pas de commercial),
        mais son créateur doit pouvoir le consulter."""
        contact_cdm = creer_contact(commercial_responsable=None, cree_par=self.cdm)
        self.client.force_authenticate(self.cdm)
        resp = self.client.get(f"/api/v1/contacts/{contact_cdm.id}/")
        self.assertEqual(resp.status_code, 200)

    def test_filtre_non_affectes(self):
        contact_cdm = creer_contact(commercial_responsable=None, cree_par=self.cdm)
        self.client.force_authenticate(self.dg)
        resp = self.client.get("/api/v1/contacts/?non_affectes=1")
        ids = [c["id"] for c in resp.data]
        self.assertIn(contact_cdm.id, ids)
        self.assertNotIn(self.contact_ris.id, ids)

    def test_creer_contact_renseigne_cree_par(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.post("/api/v1/contacts/creer/", {"type": "PME", "organisation": "Test", "statut": "PROSPECT"})
        self.assertEqual(resp.status_code, 200)
        contact = Contact.objects.get(pk=resp.data["id"])
        self.assertEqual(contact.cree_par_id, self.ris.id)

    def test_contact_inexistant_404(self):
        self.client.force_authenticate(self.dg)
        resp = self.client.get("/api/v1/contacts/999999/")
        self.assertEqual(resp.status_code, 404)


class AffectationContactsTests(APITestCase):
    """Étape 3 — affectation manuelle, pas de répartition automatique."""

    def setUp(self):
        self.dg = creer_utilisateur("dg4@iman.ne", "DG")
        self.cdv = creer_utilisateur("cdv1@iman.ne", "CDV")
        self.ascom = creer_utilisateur("ascom2@iman.ne", "ASCOM")
        self.cdm = creer_utilisateur("cdm4@iman.ne", "CDM")
        self.ris = creer_utilisateur("ris5@iman.ne", "RIS")
        self.rcb = creer_utilisateur("rcb5@iman.ne", "RCB")
        self.contact_non_affecte = creer_contact(commercial_responsable=None, cree_par=self.cdm)

    def test_cdv_affecte_un_contact_non_affecte(self):
        self.client.force_authenticate(self.cdv)
        resp = self.client.post(
            f"/api/v1/contacts/{self.contact_non_affecte.id}/affecter/", {"commercial": self.ris.id}, format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.contact_non_affecte.refresh_from_db()
        self.assertEqual(self.contact_non_affecte.commercial_responsable_id, self.ris.id)

    def test_ascom_affecte_un_contact_non_affecte(self):
        self.client.force_authenticate(self.ascom)
        resp = self.client.post(
            f"/api/v1/contacts/{self.contact_non_affecte.id}/affecter/", {"commercial": self.rcb.id}, format="json",
        )
        self.assertEqual(resp.status_code, 200)

    def test_commercial_ne_peut_pas_affecter(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.post(
            f"/api/v1/contacts/{self.contact_non_affecte.id}/affecter/", {"commercial": self.rcb.id}, format="json",
        )
        self.assertEqual(resp.status_code, 403)

    def test_affecter_un_contact_deja_affecte_refuse(self):
        contact = creer_contact(commercial_responsable=self.ris)
        self.client.force_authenticate(self.cdv)
        resp = self.client.post(f"/api/v1/contacts/{contact.id}/affecter/", {"commercial": self.rcb.id}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_cdv_reaffecte_un_contact_deja_affecte(self):
        contact = creer_contact(commercial_responsable=self.ris)
        self.client.force_authenticate(self.cdv)
        resp = self.client.post(
            f"/api/v1/contacts/{contact.id}/reaffecter/", {"commercial_souhaite": self.rcb.id, "motif": "Charge"}, format="json",
        )
        self.assertEqual(resp.status_code, 200)
        contact.refresh_from_db()
        self.assertEqual(contact.commercial_responsable_id, self.rcb.id)

    def test_cdm_ne_peut_pas_reaffecter(self):
        """CDM n'est ni DG ni CDV — réaffectation directe réservée à ces deux-là."""
        contact = creer_contact(commercial_responsable=self.ris)
        self.client.force_authenticate(self.cdm)
        resp = self.client.post(
            f"/api/v1/contacts/{contact.id}/reaffecter/", {"commercial_souhaite": self.rcb.id, "motif": "Charge"}, format="json",
        )
        self.assertEqual(resp.status_code, 403)

    def test_ascom_ne_peut_pas_reaffecter_un_contact_deja_affecte(self):
        """L'ASCOM répartit les non-affectés mais ne réaffecte jamais un contact déjà attribué."""
        contact = creer_contact(commercial_responsable=self.ris)
        self.client.force_authenticate(self.ascom)
        resp = self.client.post(
            f"/api/v1/contacts/{contact.id}/reaffecter/", {"commercial_souhaite": self.rcb.id, "motif": "Charge"}, format="json",
        )
        self.assertEqual(resp.status_code, 403)

    def test_filtre_non_affectes_sur_lister_contacts(self):
        creer_contact(commercial_responsable=self.ris)
        self.client.force_authenticate(self.dg)
        resp = self.client.get("/api/v1/contacts/?non_affectes=1")
        ids = [c["id"] for c in resp.data]
        self.assertIn(self.contact_non_affecte.id, ids)

    def test_affecter_dossier_inexistant_404(self):
        self.client.force_authenticate(self.cdv)
        resp = self.client.post("/api/v1/contacts/999999/affecter/", {"commercial": self.ris.id}, format="json")
        self.assertEqual(resp.status_code, 404)

    def test_demande_reaffectation_endpoints_supprimes(self):
        self.client.force_authenticate(self.dg)
        resp = self.client.post("/api/v1/contacts/demander-reaffectation/", {}, format="json")
        self.assertEqual(resp.status_code, 404)


class RelanceInteractionTests(APITestCase):
    def setUp(self):
        self.ris = creer_utilisateur("ris6@iman.ne", "RIS")
        self.contact = creer_contact(commercial_responsable=self.ris)

    def test_interaction_avec_date_relance_cree_une_tache(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.post(
            "/api/v1/interactions/creer/",
            {"contact": self.contact.id, "type": "APPEL", "resume": "Appel de prospection", "date_relance": "2026-12-15"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        tache = Tache.objects.get(contact=self.contact)
        self.assertEqual(str(tache.echeance), "2026-12-15")
        self.assertEqual(tache.responsable_id, self.ris.id)

    def test_interaction_sans_date_relance_ne_cree_pas_de_tache(self):
        self.client.force_authenticate(self.ris)
        self.client.post(
            "/api/v1/interactions/creer/",
            {"contact": self.contact.id, "type": "APPEL", "resume": "Appel sans relance"},
            format="json",
        )
        self.assertEqual(Tache.objects.filter(contact=self.contact).count(), 0)

    def test_interaction_avec_relance_desactivee(self):
        self.client.force_authenticate(self.ris)
        self.client.post(
            "/api/v1/interactions/creer/",
            {
                "contact": self.contact.id, "type": "APPEL", "resume": "Appel",
                "date_relance": "2026-12-15", "creer_relance": False,
            },
            format="json",
        )
        self.assertEqual(Tache.objects.filter(contact=self.contact).count(), 0)


class PlanningTests(APITestCase):
    def setUp(self):
        self.cdv = creer_utilisateur("cdv2@iman.ne", "CDV")
        self.ris = creer_utilisateur("ris7@iman.ne", "RIS")
        self.rcb = creer_utilisateur("rcb6@iman.ne", "RCB")
        self.lundi = "2026-12-07"  # un lundi

    def test_obtenir_planning_cree_en_brouillon(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.get(f"/api/v1/plannings/{self.lundi}/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["etat"], "BROUILLON")
        self.assertEqual(resp.data["commercial"], self.ris.id)

    def test_obtenir_planning_normalise_au_lundi(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.get("/api/v1/plannings/2026-12-10/")  # un jeudi, même semaine
        self.assertEqual(resp.data["semaine"], self.lundi)

    def test_un_commercial_ne_voit_pas_le_planning_dun_autre(self):
        self.client.force_authenticate(self.rcb)
        resp = self.client.get(f"/api/v1/plannings/{self.lundi}/?commercial={self.ris.id}")
        self.assertEqual(resp.status_code, 403)

    def test_cdv_voit_le_planning_dun_commercial(self):
        self.client.force_authenticate(self.cdv)
        resp = self.client.get(f"/api/v1/plannings/{self.lundi}/?commercial={self.ris.id}")
        self.assertEqual(resp.status_code, 200)

    def test_cycle_complet_soumission_validation(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.get(f"/api/v1/plannings/{self.lundi}/")
        planning_id = resp.data["id"]

        contact = creer_contact(commercial_responsable=self.ris)
        resp = self.client.put(
            f"/api/v1/plannings/{planning_id}/activites/",
            [{"jour": 0, "creneau": "MATIN", "type": "VISITE_CLIENT", "contact": contact.id, "cible": "Visite Acme"}],
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["activites"]), 1)

        resp = self.client.post(f"/api/v1/plannings/{planning_id}/soumettre/")
        self.assertEqual(resp.data["etat"], "SOUMIS")

        # Le commercial ne peut pas valider son propre planning.
        resp = self.client.post(f"/api/v1/plannings/{planning_id}/valider/")
        self.assertEqual(resp.status_code, 403)

        self.client.force_authenticate(self.cdv)
        resp = self.client.post(f"/api/v1/plannings/{planning_id}/valider/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["etat"], "VALIDE")

        evenement = Evenement.objects.get(contact=contact)
        self.assertEqual(evenement.date.isoformat(), self.lundi)
        self.assertEqual(evenement.type, "VISITE_COMMERCIALE")

    def test_renvoyer_planning_exige_un_commentaire(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.get(f"/api/v1/plannings/{self.lundi}/")
        planning_id = resp.data["id"]
        self.client.post(f"/api/v1/plannings/{planning_id}/soumettre/")

        self.client.force_authenticate(self.cdv)
        resp = self.client.post(f"/api/v1/plannings/{planning_id}/renvoyer/", {}, format="json")
        self.assertEqual(resp.status_code, 400)

        resp = self.client.post(f"/api/v1/plannings/{planning_id}/renvoyer/", {"commentaire": "Trop vague"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["etat"], "A_REVOIR")

    def test_realiser_activite_avec_compte_rendu_cree_interaction(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.get(f"/api/v1/plannings/{self.lundi}/")
        planning_id = resp.data["id"]
        contact = creer_contact(commercial_responsable=self.ris)
        resp = self.client.put(
            f"/api/v1/plannings/{planning_id}/activites/",
            [{"jour": 1, "creneau": "APRES_MIDI", "type": "VISITE_CLIENT", "contact": contact.id, "cible": "RDV"}],
            format="json",
        )
        activite_id = resp.data["activites"][0]["id"]

        resp = self.client.put(
            f"/api/v1/activites-planning/{activite_id}/realiser/",
            {"realisee": True, "compte_rendu": "Client intéressé, devis à envoyer."}, format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(Interaction.objects.filter(contact=contact, resume__icontains="devis").exists())

    def test_creer_prospect_depuis_activite(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.get(f"/api/v1/plannings/{self.lundi}/")
        planning_id = resp.data["id"]
        resp = self.client.put(
            f"/api/v1/plannings/{planning_id}/activites/",
            [{"jour": 2, "creneau": "MATIN", "type": "PROSPECTION", "cible": "Nouvelle Entreprise SARL"}],
            format="json",
        )
        activite_id = resp.data["activites"][0]["id"]

        resp = self.client.post(f"/api/v1/activites-planning/{activite_id}/creer-prospect/", {}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertIsNotNone(resp.data["contact"])
        contact = Contact.objects.get(pk=resp.data["contact"])
        self.assertEqual(contact.organisation, "Nouvelle Entreprise SARL")
        self.assertEqual(contact.statut, "PROSPECT")
        self.assertEqual(contact.commercial_responsable_id, self.ris.id)

    def test_planning_inexistant_404(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.post("/api/v1/plannings/999999/soumettre/")
        self.assertEqual(resp.status_code, 404)


class RappelPlanningsTests(APITestCase):
    def test_commande_cree_des_taches_pour_les_retardataires(self):
        from django.core.management import call_command

        ris = creer_utilisateur("ris8@iman.ne", "RIS")
        creer_utilisateur("cdv3@iman.ne", "CDV")
        call_command("rappel_plannings")
        self.assertTrue(Tache.objects.filter(responsable=ris, titre__icontains="Soumettre le planning").exists())
        self.assertTrue(Tache.objects.filter(titre__icontains="Plannings en retard").exists())


class ChiffreAffairesTests(APITestCase):
    def setUp(self):
        self.dg = creer_utilisateur("dg5@iman.ne", "DG")
        self.ris = creer_utilisateur("ris9@iman.ne", "RIS")
        self.rcb = creer_utilisateur("rcb7@iman.ne", "RCB")
        self.contact = creer_contact(commercial_responsable=self.ris)

        self.potentiel = creer_dossier(self.contact, commercial_proprietaire=self.ris, createur=self.ris)
        self.potentiel.statut = "PRODUCTION"
        self.potentiel.save()
        self.potentiel.prestations.create(nom="Site web", montant=1_000_000)

        self.realise = creer_dossier(self.contact, commercial_proprietaire=self.ris, createur=self.ris)
        self.realise.statut = "TERMINE"
        self.realise.save()
        self.realise.prestations.create(nom="Campagne", montant=500_000)

        self.perdu = creer_dossier(self.contact, commercial_proprietaire=self.ris, createur=self.ris)
        self.perdu.statut = "ANNULEE"
        self.perdu.save()
        self.perdu.prestations.create(nom="Logo", montant=300_000)

    def test_montant_total_sur_le_dossier(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.get(f"/api/v1/dossiers/{self.potentiel.id}/")
        self.assertEqual(resp.data["montant_total"], Decimal("1000000"))

    def test_ca_classe_correctement_les_trois_categories(self):
        self.client.force_authenticate(self.dg)
        resp = self.client.get("/api/v1/ca/")
        self.assertEqual(resp.status_code, 200)
        ligne = next(r for r in resp.data["par_commercial"] if r["commercial"] == self.ris.id)
        self.assertEqual(ligne["ca_potentiel"], Decimal("1000000"))
        self.assertEqual(ligne["nb_potentiel"], 1)
        self.assertEqual(ligne["ca_realise"], Decimal("500000"))
        self.assertEqual(ligne["nb_realise"], 1)
        self.assertEqual(ligne["ca_perdu"], Decimal("300000"))
        self.assertEqual(ligne["nb_perdu"], 1)

    def test_commercial_ne_voit_que_son_propre_ca(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.get("/api/v1/ca/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["par_commercial"]), 1)
        self.assertEqual(resp.data["par_commercial"][0]["commercial"], self.ris.id)

    def test_autre_commercial_sans_dossier_ne_voit_rien(self):
        self.client.force_authenticate(self.rcb)
        resp = self.client.get("/api/v1/ca/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["par_commercial"], [])

    def test_filtre_par_periode_exclut_les_dossiers_hors_plage(self):
        self.client.force_authenticate(self.dg)
        futur = "2099-01-01"
        resp = self.client.get(f"/api/v1/ca/?debut={futur}")
        self.assertEqual(resp.data["total"]["nb_potentiel"] + resp.data["total"]["nb_realise"] + resp.data["total"]["nb_perdu"], 0)

    def test_filtre_par_commercial(self):
        self.client.force_authenticate(self.dg)
        resp = self.client.get(f"/api/v1/ca/?commercial={self.ris.id}")
        self.assertEqual(len(resp.data["par_commercial"]), 1)
        self.assertEqual(resp.data["par_commercial"][0]["commercial"], self.ris.id)


class ContactStatsTests(APITestCase):
    """Les échanges se notent désormais dans le dossier, plus sur le
    contact : GET /contacts/<id>/ calcule à la place un résumé (CA réalisé,
    répartition des dossiers, dernière interaction, client depuis)."""

    def setUp(self):
        self.ris = creer_utilisateur("ris10@iman.ne", "RIS", first_name="Awa", last_name="Issoufou")
        self.contact = creer_contact(commercial_responsable=self.ris)

        self.en_cours = creer_dossier(self.contact, commercial_proprietaire=self.ris, createur=self.ris)
        self.en_cours.statut = "PRODUCTION"
        self.en_cours.save()
        self.en_cours.prestations.create(nom="Site web", montant=1_000_000)

        self.termine = creer_dossier(self.contact, commercial_proprietaire=self.ris, createur=self.ris)
        self.termine.statut = "TERMINE"
        self.termine.save()
        self.termine.prestations.create(nom="Campagne", montant=500_000)

        self.perdu = creer_dossier(self.contact, commercial_proprietaire=self.ris, createur=self.ris)
        self.perdu.statut = "ANNULEE"
        self.perdu.save()

        # Plus récent que les entrées CREATION créées par creer_dossier().
        self.dernier_suivi = DossierHistorique.objects.create(
            dossier=self.termine, type=HistoriqueType.SUIVI, auteur=self.ris, description="Client relancé.",
        )

    def test_contact_sans_dossier_a_des_stats_vides(self):
        contact_seul = creer_contact(commercial_responsable=self.ris)
        self.client.force_authenticate(self.ris)
        resp = self.client.get(f"/api/v1/contacts/{contact_seul.id}/")
        stats = resp.data["stats"]
        self.assertEqual(stats["dossiers_total"], 0)
        self.assertEqual(stats["ca_realise"], Decimal("0"))
        self.assertIsNone(stats["derniere_interaction"])
        self.assertIsNone(stats["client_depuis"])

    def test_ca_realise_ne_compte_que_en_attente_facture_et_termine(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.get(f"/api/v1/contacts/{self.contact.id}/")
        self.assertEqual(resp.data["stats"]["ca_realise"], Decimal("500000"))

    def test_repartition_des_dossiers_par_categorie(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.get(f"/api/v1/contacts/{self.contact.id}/")
        stats = resp.data["stats"]
        self.assertEqual(stats["dossiers_total"], 3)
        self.assertEqual(stats["dossiers_en_cours"], 1)
        self.assertEqual(stats["dossiers_termines"], 1)
        self.assertEqual(stats["dossiers_perdus"], 1)

    def test_derniere_interaction_prise_dans_lhistorique_le_plus_recent(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.get(f"/api/v1/contacts/{self.contact.id}/")
        derniere = resp.data["stats"]["derniere_interaction"]
        self.assertEqual(derniere["type"], "SUIVI")
        self.assertEqual(derniere["dossier_id"], self.termine.id)
        self.assertEqual(derniere["dossier_reference"], self.termine.reference)
        self.assertEqual(derniere["auteur_name"], "Awa Issoufou")

    def test_client_depuis_est_la_date_du_premier_dossier(self):
        self.client.force_authenticate(self.ris)
        resp = self.client.get(f"/api/v1/contacts/{self.contact.id}/")
        attendu = min(d.created_at for d in [self.en_cours, self.termine, self.perdu])
        self.assertEqual(resp.data["stats"]["client_depuis"], attendu)


class InteractionDossierTests(APITestCase):
    """Les échanges (appel, email, message, rencontre) se consignent sur le
    dossier — l'historique système (création, modification...) reste un
    flux distinct, voir DossierHistorique."""

    def setUp(self):
        self.division = Division.objects.create(name="Ventes")
        self.commercial = creer_utilisateur("ris11@iman.ne", "RIS", division=self.division)
        self.autre_division = Division.objects.create(name="Marketing")
        self.cdm = creer_utilisateur("cdm4@iman.ne", "CDM", division=self.autre_division)
        self.contact = creer_contact(commercial_responsable=self.commercial)
        self.dossier = creer_dossier(
            self.contact, responsable=self.commercial, commercial_proprietaire=self.commercial,
            division=self.division, createur=self.commercial,
        )

    def test_creer_interaction_sur_le_dossier(self):
        self.client.force_authenticate(self.commercial)
        resp = self.client.post(
            f"/api/v1/dossiers/{self.dossier.id}/interactions/creer/",
            {"type": "APPEL", "objet": "Point d'avancement", "resume": "Le client confirme le brief."},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["dossier"], self.dossier.id)
        self.assertEqual(resp.data["contact"], self.contact.id)  # repris automatiquement du dossier

        resp = self.client.get(f"/api/v1/dossiers/{self.dossier.id}/")
        self.assertEqual(len(resp.data["interactions"]), 1)
        self.assertEqual(resp.data["interactions"][0]["objet"], "Point d'avancement")

    def test_objet_et_resume_obligatoires(self):
        self.client.force_authenticate(self.commercial)
        resp = self.client.post(
            f"/api/v1/dossiers/{self.dossier.id}/interactions/creer/", {"type": "EMAIL", "objet": "", "resume": "x"},
        )
        self.assertEqual(resp.status_code, 400)

    def test_dossier_inexistant_404(self):
        self.client.force_authenticate(self.commercial)
        resp = self.client.post(
            "/api/v1/dossiers/999999/interactions/creer/", {"type": "EMAIL", "objet": "x", "resume": "x"},
        )
        self.assertEqual(resp.status_code, 404)

    def test_non_autorise_ne_peut_pas_consigner(self):
        self.client.force_authenticate(self.cdm)
        resp = self.client.post(
            f"/api/v1/dossiers/{self.dossier.id}/interactions/creer/", {"type": "EMAIL", "objet": "x", "resume": "x"},
        )
        self.assertEqual(resp.status_code, 403)

    def test_piece_jointe_televersee_est_telechargeable_par_un_chef_de_division(self):
        """Un chef de division qui voit le dossier via une prestation (mais
        pas forcément le contact par la règle contact) doit pouvoir
        télécharger les pièces jointes des interactions du dossier."""
        self.dossier.prestations.create(nom="Création graphique", division=self.autre_division)
        self.client.force_authenticate(self.commercial)
        fichier = SimpleUploadedFile("compte-rendu.pdf", b"contenu", content_type="application/pdf")
        resp = self.client.post(
            f"/api/v1/dossiers/{self.dossier.id}/interactions/creer/",
            {"type": "RENCONTRE", "objet": "Visite client", "resume": "RAS.", "fichiers": [fichier]},
        )
        piece_id = resp.data["pieces_jointes"][0]["id"]

        self.client.force_authenticate(self.cdm)
        resp = self.client.get(f"/api/v1/interactions/pieces-jointes/{piece_id}/telecharger/")
        self.assertEqual(resp.status_code, 200)


class PrestationMetierEcheanceTests(APITestCase):
    """Les prestations portent un métier (les "8 métiers" de l'agence) et
    une date d'échéance propre, distincte de celle du dossier."""

    def setUp(self):
        self.division = Division.objects.create(name="Ventes")
        self.commercial = creer_utilisateur("ris12@iman.ne", "RIS", division=self.division)
        self.contact = creer_contact(commercial_responsable=self.commercial)
        self.dossier = creer_dossier(
            self.contact, responsable=self.commercial, commercial_proprietaire=self.commercial,
            division=self.division, createur=self.commercial,
        )

    def test_creer_prestation_avec_metier_et_echeance(self):
        self.client.force_authenticate(self.commercial)
        resp = self.client.post(
            f"/api/v1/dossiers/{self.dossier.id}/prestations/creer/",
            {"nom": "Spot publicitaire", "categorie": "PRODUCTION_AUDIOVISUELLE", "montant": 200000, "echeance": "2026-12-20"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["categorie"], "PRODUCTION_AUDIOVISUELLE")
        self.assertEqual(resp.data["echeance"], "2026-12-20")

    def test_modifier_metier_et_echeance_dune_prestation(self):
        prestation = self.dossier.prestations.create(nom="Logo", categorie="CONCEPTION_GRAPHIQUE")
        self.client.force_authenticate(self.commercial)
        resp = self.client.put(
            f"/api/v1/prestations/{prestation.id}/modifier/", {"categorie": "COMMUNITY_MANAGEMENT", "echeance": "2027-01-15"},
        )
        self.assertEqual(resp.status_code, 200)
        prestation.refresh_from_db()
        self.assertEqual(prestation.categorie, "COMMUNITY_MANAGEMENT")
        self.assertEqual(str(prestation.echeance), "2027-01-15")

    def test_metier_par_defaut_sans_categorie_fournie(self):
        self.client.force_authenticate(self.commercial)
        resp = self.client.post(f"/api/v1/dossiers/{self.dossier.id}/prestations/creer/", {"nom": "Maquette"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["categorie"], "CONCEPTION_GRAPHIQUE")


class AtelierDossierClotureTests(APITestCase):
    """Un dossier clôturé (Terminé/Annulée) disparaît de la liste des
    ateliers, mais reste consultable (lecture seule) depuis la fiche
    dossier — aucune action d'écriture n'y est plus possible."""

    def setUp(self):
        self.division = Division.objects.create(name="Ventes")
        self.commercial = creer_utilisateur("ris13@iman.ne", "RIS", division=self.division)
        self.contact = creer_contact(commercial_responsable=self.commercial)
        self.dossier = creer_dossier(
            self.contact, responsable=self.commercial, commercial_proprietaire=self.commercial,
            division=self.division, createur=self.commercial,
        )
        self.client.force_authenticate(self.commercial)
        self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/messages/", {"texte": "Avant clôture"}, format="json")
        self.message = MessageAtelier.objects.first()
        resp = self.client.post(
            f"/api/v1/dossiers/{self.dossier.id}/atelier/alertes/", {"titre": "X", "gravite": "AVERTISSEMENT"}, format="json",
        )
        self.alerte_id = resp.data["id"]

        self.dossier.statut = DossierStatut.TERMINE
        self.dossier.save()

    def test_dossier_cloture_absent_de_la_liste_des_ateliers(self):
        resp = self.client.get("/api/v1/ateliers/")
        ids = [a["dossier"]["id"] for a in resp.data]
        self.assertNotIn(self.dossier.id, ids)

    def test_fil_atelier_reste_lisible(self):
        resp = self.client.get(f"/api/v1/dossiers/{self.dossier.id}/atelier/fil/")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(len(resp.data) > 0)

    def test_envoyer_message_refuse(self):
        resp = self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/messages/", {"texte": "Trop tard"}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_reagir_refuse(self):
        resp = self.client.post(f"/api/v1/atelier/messages/{self.message.id}/reagir/", {"emoji": "👍"}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_signaler_alerte_refuse(self):
        resp = self.client.post(
            f"/api/v1/dossiers/{self.dossier.id}/atelier/alertes/", {"titre": "Y", "gravite": "INFORMATION"}, format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_lister_alertes_ouvertes_reste_lisible(self):
        resp = self.client.get(f"/api/v1/dossiers/{self.dossier.id}/atelier/alertes/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)

    def test_prendre_en_charge_alerte_refuse(self):
        resp = self.client.post(f"/api/v1/atelier/alertes/{self.alerte_id}/prendre-en-charge/", {}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_resoudre_alerte_refuse(self):
        resp = self.client.post(f"/api/v1/atelier/alertes/{self.alerte_id}/resoudre/", {}, format="json")
        self.assertEqual(resp.status_code, 400)
