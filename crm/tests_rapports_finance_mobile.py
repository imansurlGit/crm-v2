import io
from datetime import date, datetime, timedelta, timezone as dt_tz
from decimal import Decimal
from unittest import mock

from rest_framework.test import APITestCase

from .models import (
    ActivitePlanning, ActiviteType, AppareilMobile, Contact, User, Creneau, Division, Dossier, DossierStatut, Planning,
    PrestationCategorie, Rapport, RapportType, Tache,
)
from .push import decrire_notification, envoyer_push
from .rapports import generer_rapports_dus, periode_pour
from .tests import creer_contact, creer_dossier, creer_utilisateur


class PeriodeTests(APITestCase):
    def test_semaine_du_lundi_au_samedi(self):
        self.assertEqual(periode_pour(RapportType.HEBDOMADAIRE, date(2026, 8, 26)), (date(2026, 8, 24), date(2026, 8, 29)))

    def test_mois(self):
        self.assertEqual(periode_pour(RapportType.MENSUEL, date(2026, 2, 10)), (date(2026, 2, 1), date(2026, 2, 28)))
        self.assertEqual(periode_pour(RapportType.MENSUEL, date(2026, 12, 31)), (date(2026, 12, 1), date(2026, 12, 31)))


class RapportsTests(APITestCase):
    """Rapports générés automatiquement : le vendredi pour la semaine, le
    dernier jour du mois pour le mois, pour chaque portefeuille."""

    JEUDI, VENDREDI = date(2026, 11, 26), date(2026, 11, 27)

    def setUp(self):
        self.ventes = Division.objects.create(name="Ventes")
        self.dg = creer_utilisateur("dg@iman.ne", "DG")
        self.cdv = creer_utilisateur("cdv@iman.ne", "CDV", division=self.ventes)
        self.rcb = creer_utilisateur("rcb@iman.ne", "RCB", division=self.ventes, first_name="Virginie", last_name="K")
        self.ris = creer_utilisateur("ris@iman.ne", "RIS", division=self.ventes)
        User.objects.update(date_joined=datetime(2026, 1, 1, tzinfo=dt_tz.utc))
        self.contact = creer_contact(commercial_responsable=self.rcb)
        self.dossier = creer_dossier(
            self.contact, responsable=self.rcb, commercial_proprietaire=self.rcb, division=self.ventes, createur=self.rcb,
        )
        Dossier.objects.filter(pk=self.dossier.pk).update(created_at=datetime(2026, 11, 25, 10, tzinfo=dt_tz.utc))
        self.dossier.prestations.create(nom="Impression affiches", montant=Decimal("450000"))
        self.client.force_authenticate(self.rcb)

    def generer(self, jour):
        return generer_rapports_dus(aujourdhui=jour, notifier=False)

    def semaine(self, user=None, lundi=date(2026, 11, 23)):
        return Rapport.objects.get(commercial=user or self.rcb, type=RapportType.HEBDOMADAIRE, periode_debut=lundi)

    def detail(self, rapport):
        return self.client.get(f"/api/v1/rapports/{rapport.id}/").data

    def test_genere_le_vendredi_pour_chaque_portefeuille(self):
        self.generer(self.JEUDI)
        self.assertFalse(Rapport.objects.filter(periode_debut=date(2026, 11, 23)).exists())
        crees = self.generer(self.VENDREDI)
        semaine = [r for r in crees if r.periode_debut == date(2026, 11, 23)]
        self.assertEqual({r.commercial_id for r in semaine}, {self.rcb.id, self.ris.id})
        self.assertEqual(semaine[0].periode_fin, date(2026, 11, 28))
        self.assertIsNotNone(semaine[0].genere_le)
        self.assertEqual(self.generer(self.VENDREDI), [])  # idempotent
        # Pas de rapport pour la CDV ni la DG.
        self.assertFalse(Rapport.objects.filter(commercial__in=[self.cdv, self.dg]).exists())

    def test_mensuel_le_dernier_jour_du_mois(self):
        self.generer(date(2026, 11, 29))
        self.assertFalse(Rapport.objects.filter(type=RapportType.MENSUEL, periode_debut=date(2026, 11, 1)).exists())
        self.generer(date(2026, 11, 30))
        r = Rapport.objects.get(commercial=self.rcb, type=RapportType.MENSUEL, periode_debut=date(2026, 11, 1))
        self.assertEqual(r.periode_fin, date(2026, 11, 30))
        self.assertEqual(r.lignes.count(), 1)

    def test_rattrapage_des_semaines_manquees(self):
        self.generer(date(2026, 12, 9))
        lundis = set(Rapport.objects.filter(commercial=self.rcb, type=RapportType.HEBDOMADAIRE).values_list("periode_debut", flat=True))
        self.assertTrue({date(2026, 11, 23), date(2026, 11, 30)} <= lundis)
        self.assertNotIn(date(2026, 12, 7), lundis)  # le vendredi 11 n'est pas encore passé

    def test_pas_de_rapport_avant_l_arrivee_du_commercial(self):
        User.objects.filter(pk=self.ris.pk).update(date_joined=datetime(2026, 12, 1, tzinfo=dt_tz.utc))
        self.generer(self.VENDREDI)
        self.assertFalse(Rapport.objects.filter(commercial=self.ris).exists())

    def test_preremplissage_depuis_les_dossiers(self):
        self.generer(self.VENDREDI)
        data = self.detail(self.semaine())
        self.assertEqual(data["segment"], "RCB — PME")
        self.assertEqual(len(data["lignes"]), 1)
        ligne = data["lignes"][0]
        self.assertEqual(ligne["action"], "PROFORMA")
        self.assertEqual(Decimal(ligne["montant_proforma"]), Decimal("450000"))
        self.assertEqual(Decimal(data["indicateurs"]["potentiel_ca"]), Decimal("450000"))
        self.assertEqual(data["indicateurs"]["taux_proposition"], 1.0)
        self.client.force_authenticate(self.cdv)
        self.assertEqual(self.detail(self.semaine(self.ris))["lignes"], [])

    def test_dossier_termine_compte_comme_facture(self):
        Dossier.objects.filter(pk=self.dossier.pk).update(statut=DossierStatut.TERMINE)
        self.generer(self.VENDREDI)
        ligne = self.detail(self.semaine())["lignes"][0]
        self.assertEqual(ligne["action"], "FACTURE")
        self.assertEqual(Decimal(ligne["montant_facture"]), Decimal("450000"))

    def test_preremplissage_inclut_prospections_du_planning(self):
        planning = Planning.objects.create(commercial=self.rcb, semaine=date(2026, 11, 23))
        ActivitePlanning.objects.create(
            planning=planning, jour=0, creneau=Creneau.MATIN, type=ActiviteType.PROSPECTION, cible="Agence Sirba",
            compte_rendu="Intéressés par des panneaux",
        )
        ActivitePlanning.objects.create(
            planning=planning, jour=1, creneau=Creneau.MATIN, type=ActiviteType.PROSPECTION, cible="Non faite", realisee=False,
        )
        self.generer(self.VENDREDI)
        clients = [l["client"] for l in self.detail(self.semaine())["lignes"]]
        self.assertIn("Agence Sirba", clients)
        self.assertNotIn("Non faite", clients)

    def test_indicateurs_par_rapport_a_la_periode_precedente(self):
        self.generer(self.VENDREDI)
        precedent, rapport = self.semaine(lundi=date(2026, 11, 16)), self.semaine()
        self.client.put(f"/api/v1/rapports/{precedent.id}/modifier/", {"lignes": [
            {"client": "A", "action": "PROFORMA", "montant_proforma": 200000},
            {"client": "B", "action": "FACTURE", "montant_proforma": 100000, "montant_facture": 100000},
        ]}, format="json")
        rep = self.client.put(f"/api/v1/rapports/{rapport.id}/modifier/", {
            "observations_generales": "Bonne semaine",
            "lignes": [
                {"client": "A", "action": "PROFORMA", "montant_proforma": 600000},
                {"client": "C", "action": "PROSPECTION"},
                {"client": "D", "action": "FACTURE", "montant_proforma": 150000, "montant_facture": 150000},
                {"client": "", "action": "AUTRE"},
            ],
        }, format="json")
        ind = rep.data["indicateurs"]
        self.assertEqual(len(rep.data["lignes"]), 3)
        self.assertEqual(Decimal(ind["potentiel_ca"]), Decimal("750000"))
        self.assertAlmostEqual(ind["taux_proposition"], 2 / 3)
        self.assertAlmostEqual(ind["indicateur_agressivite"], 750000 / 300000 - 1)
        self.assertAlmostEqual(ind["indicateur_progression"], 150000 / 100000)
        self.assertEqual(rep.data["observations_generales"], "Bonne semaine")

    def test_qui_peut_modifier_et_actualiser(self):
        self.generer(self.VENDREDI)
        rapport = self.semaine()
        url = f"/api/v1/rapports/{rapport.id}/"
        self.client.put(url + "modifier/", {"observations_generales": "RAS", "lignes": []}, format="json")
        # Actualiser : les lignes reviennent depuis les dossiers, les observations restent.
        rep = self.client.post(url + "preremplir/")
        self.assertEqual((len(rep.data["lignes"]), rep.data["observations_generales"]), (1, "RAS"))
        self.assertIsNotNone(rep.data["actualise_le"])
        self.client.force_authenticate(self.cdv)
        self.assertEqual(self.client.put(url + "modifier/", {"observations_generales": "Vu"}, format="json").status_code, 200)
        self.client.force_authenticate(self.ris)
        self.assertEqual(self.client.put(url + "modifier/", {"observations_generales": "x"}, format="json").status_code, 403)
        self.assertEqual(self.client.post(url + "preremplir/").status_code, 403)
        # Plus de circuit de visa.
        self.assertEqual(self.client.post(url + "soumettre/").status_code, 404)

    def test_visibilite_et_generation_a_la_consultation(self):
        with mock.patch("crm.rapports.aujourd_hui", return_value=self.VENDREDI):
            self.client.force_authenticate(self.ris)
            mes = self.client.get("/api/v1/rapports/").data
        self.assertTrue(mes and all(r["commercial"] == self.ris.id for r in mes))
        self.assertEqual(self.client.get(f"/api/v1/rapports/{self.semaine().id}/").status_code, 403)
        self.client.force_authenticate(self.cdv)
        tous = self.client.get("/api/v1/rapports/?type=HEBDOMADAIRE").data
        self.assertEqual({r["commercial"] for r in tous}, {self.rcb.id, self.ris.id})


class FinanceTests(APITestCase):
    def setUp(self):
        self.dg = creer_utilisateur("dg@iman.ne", "DG")
        self.cdv = creer_utilisateur("cdv@iman.ne", "CDV")
        self.ris = creer_utilisateur("ris@iman.ne", "RIS", first_name="Ali")
        self.rcb = creer_utilisateur("rcb@iman.ne", "RCB", first_name="Virginie")
        contact = creer_contact(commercial_responsable=self.ris)

        def dossier(commercial, statut, quand, prestations):
            d = creer_dossier(contact, commercial_proprietaire=commercial)
            Dossier.objects.filter(pk=d.pk).update(statut=statut, created_at=quand)
            for categorie, montant in prestations:
                d.prestations.create(nom=categorie, categorie=categorie, montant=Decimal(montant))
            return d

        tz = dt_tz.utc
        dossier(self.ris, DossierStatut.TERMINE, datetime(2026, 2, 10, tzinfo=tz),
                [(PrestationCategorie.IMPRESSION, 300000), (PrestationCategorie.CONCEPTION_GRAPHIQUE, 100000)])
        dossier(self.rcb, DossierStatut.EN_ATTENTE_FACTURE, datetime(2026, 8, 3, tzinfo=tz),
                [(PrestationCategorie.EVENEMENTIEL, 1000000)])
        dossier(self.rcb, DossierStatut.PRODUCTION, datetime(2026, 8, 20, tzinfo=tz),
                [(PrestationCategorie.IMPRESSION, 50000)])
        dossier(self.ris, DossierStatut.ANNULEE, datetime(2026, 11, 2, tzinfo=tz),
                [(PrestationCategorie.DEVELOPPEMENT_WEB, 700000)])
        dossier(None, DossierStatut.TERMINE, datetime(2026, 5, 2, tzinfo=tz),
                [(PrestationCategorie.IMPRESSION, 20000)])
        dossier(self.ris, DossierStatut.TERMINE, datetime(2025, 3, 2, tzinfo=tz),
                [(PrestationCategorie.IMPRESSION, 999)])

    def get(self, **params):
        self.client.force_authenticate(self.dg)
        return self.client.get("/api/v1/finance/", params)

    def test_reserve_a_la_dg(self):
        self.client.force_authenticate(self.cdv)
        self.assertEqual(self.client.get("/api/v1/finance/").status_code, 403)
        self.client.force_authenticate(self.ris)
        self.assertEqual(self.client.get("/api/v1/finance/").status_code, 403)

    def test_totaux_et_trimestres(self):
        data = self.get(annee=2026).data
        self.assertEqual(data["totaux"]["realise"], Decimal("1420000"))
        self.assertEqual(data["totaux"]["potentiel"], Decimal("50000"))
        self.assertEqual(data["totaux"]["perdu"], Decimal("700000"))
        self.assertEqual(data["totaux_annee_precedente"]["realise"], Decimal("999"))
        trimestres = {p["cle"]: p for p in data["par_periode"]}
        self.assertEqual(trimestres["T1"]["realise"], Decimal("400000"))
        self.assertEqual(trimestres["T2"]["realise"], Decimal("20000"))
        self.assertEqual(trimestres["T3"]["realise"], Decimal("1000000"))
        self.assertEqual(trimestres["T3"]["potentiel"], Decimal("50000"))
        self.assertEqual(trimestres["T4"]["perdu"], Decimal("700000"))
        self.assertIn(2025, data["annees_disponibles"])

    def test_par_portefeuille_et_commercial(self):
        data = self.get(annee=2026, decoupage="semestre").data
        pf = {p["cle"]: p for p in data["par_portefeuille"]}
        self.assertEqual(list(pf), ["RIS", "RCB", "NON_AFFECTE"])
        self.assertEqual(pf["RIS"]["total"]["realise"], Decimal("400000"))
        self.assertEqual(pf["RIS"]["total"]["perdu"], Decimal("700000"))
        self.assertEqual(pf["RCB"]["periodes"]["S2"]["realise"], Decimal("1000000"))
        self.assertEqual(pf["RCB"]["commerciaux"][0]["nom"], f"RCB ({self.rcb.get_full_name()})")
        self.assertEqual(pf["NON_AFFECTE"]["total"]["realise"], Decimal("20000"))

    def test_par_metier(self):
        data = self.get(annee=2026, decoupage="mois").data
        metiers = {m["cle"]: m for m in data["par_metier"]}
        self.assertEqual(len(metiers), 8)
        self.assertEqual(metiers["IMPRESSION"]["total"]["realise"], Decimal("320000"))
        self.assertEqual(metiers["IMPRESSION"]["total"]["potentiel"], Decimal("50000"))
        self.assertEqual(metiers["IMPRESSION"]["periodes"]["M02"]["realise"], Decimal("300000"))
        self.assertEqual(metiers["EVENEMENTIEL"]["periodes"]["M08"]["realise"], Decimal("1000000"))
        self.assertEqual(len(data["periodes"]), 12)

    def test_decoupage_invalide(self):
        self.assertEqual(self.get(decoupage="decennie").status_code, 400)


class MobileTests(APITestCase):
    def setUp(self):
        self.ventes = Division.objects.create(name="Ventes")
        self.ris = creer_utilisateur("ris@iman.ne", "RIS", division=self.ventes, first_name="Ali", last_name="B")
        self.autre = creer_utilisateur("rcb@iman.ne", "RCB", division=self.ventes)
        self.dg = creer_utilisateur("dg@iman.ne", "DG", first_name="Awa", last_name="D")
        contact = creer_contact(commercial_responsable=self.ris)
        self.dossier = creer_dossier(contact, responsable=self.ris, commercial_proprietaire=self.ris, division=self.ventes)
        Tache.objects.create(titre="Relancer le client", responsable=self.ris, dossier=self.dossier)

    def test_moi(self):
        self.client.force_authenticate(self.ris)
        rep = self.client.get("/api/v1/auth/me/")
        self.assertEqual(rep.data["role"], "RIS")
        self.assertEqual(rep.data["division_name"], "Ventes")

    def test_enregistrement_appareil_reattribue_le_jeton(self):
        self.client.force_authenticate(self.ris)
        self.client.post("/api/v1/appareils/", {"jeton_expo": "ExponentPushToken[abc]", "plateforme": "android"})
        self.client.force_authenticate(self.autre)
        self.client.post("/api/v1/appareils/", {"jeton_expo": "ExponentPushToken[abc]", "plateforme": "android"})
        self.assertEqual(AppareilMobile.objects.get().utilisateur, self.autre)
        self.client.post("/api/v1/appareils/retirer/", {"jeton_expo": "ExponentPushToken[abc]"})
        self.assertFalse(AppareilMobile.objects.exists())

    def test_synchro_respecte_la_visibilite(self):
        self.client.force_authenticate(self.ris)
        data = self.client.get("/api/v1/mobile/synchro/").data
        self.assertEqual([d["id"] for d in data["dossiers"]], [self.dossier.id])
        self.assertIn(self.dg.id, data["dossiers"][0]["participants"])
        self.assertEqual([t["titre"] for t in data["taches"]], ["Relancer le client"])
        self.client.force_authenticate(self.autre)
        self.assertEqual(self.client.get("/api/v1/mobile/synchro/").data["dossiers"], [])

    def test_message_notifie_les_participants(self):
        self.client.force_authenticate(self.ris)
        with mock.patch("crm.views.notifier_utilisateurs") as notif:
            self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/messages/", {"texte": "Bonjour @Awa D"})
        appels = {c.args[1]["evenement"]: c.args[0] for c in notif.call_args_list}
        self.assertEqual(appels["mention"], [self.dg.id])
        self.assertNotIn(self.dg.id, appels["message"])
        self.assertNotIn(self.ris.id, appels["message"])

    def test_non_lus_dans_la_synchro(self):
        self.client.force_authenticate(self.dg)
        self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/messages/", {"texte": "Point demain ?"})
        self.client.force_authenticate(self.ris)
        self.assertEqual(self.client.get("/api/v1/mobile/synchro/").data["dossiers"][0]["non_lus"], 1)
        self.client.post(f"/api/v1/dossiers/{self.dossier.id}/atelier/lu/")
        self.assertEqual(self.client.get("/api/v1/mobile/synchro/").data["dossiers"][0]["non_lus"], 0)

    def test_tache_assignee_notifie_le_responsable(self):
        self.client.force_authenticate(self.dg)
        with mock.patch("crm.views.notifier_utilisateur") as notif:
            self.client.post(f"/api/v1/dossiers/{self.dossier.id}/taches/creer/", {"titre": "BAT", "responsable": self.ris.id}, format="json")
        self.assertEqual(notif.call_args.args[0], self.ris.id)
        self.assertEqual(notif.call_args.args[1]["evenement"], "tache_assignee")


class PushTests(APITestCase):
    def test_textes(self):
        titre, corps, canal, url = decrire_notification({
            "evenement": "alerte_critique", "dossier_id": 4, "dossier_reference": "DOS-1", "titre": "Fichier corrompu",
        })
        self.assertEqual(canal, "critique")
        self.assertEqual(url, "/atelier/4")
        self.assertIn("DOS-1", titre)
        self.assertEqual(decrire_notification({"evenement": "planning_modifie"}), None)

    def test_envoi_vers_les_appareils_actifs(self):
        user = creer_utilisateur("x@iman.ne", "RIS")
        AppareilMobile.objects.create(utilisateur=user, jeton_expo="ExponentPushToken[1]")
        AppareilMobile.objects.create(utilisateur=user, jeton_expo="ExponentPushToken[2]", actif=False)
        with self.settings(EXPO_PUSH_ACTIF=True), mock.patch("crm.push.threading.Thread") as thread:
            envoyer_push(user.id, {"evenement": "validation_demandee", "dossier_id": 1, "libelle": "BAT"})
        messages = thread.call_args.kwargs["args"][0]
        self.assertEqual([m["to"] for m in messages], ["ExponentPushToken[1]"])
        self.assertEqual(messages[0]["channelId"], "iman-suivi")
        self.assertEqual(messages[0]["sound"], "suivi.wav")
        self.assertEqual(messages[0]["priority"], "high")

    def test_jeton_mort_desactive(self):
        from .push import _poster
        user = creer_utilisateur("y@iman.ne", "RIS")
        a = AppareilMobile.objects.create(utilisateur=user, jeton_expo="ExponentPushToken[mort]")
        reponse = mock.MagicMock()
        reponse.__enter__.return_value.read.return_value = (
            b'{"data":[{"status":"error","details":{"error":"DeviceNotRegistered"}}]}'
        )
        with mock.patch("crm.push.urllib.request.urlopen", return_value=reponse):
            _poster([{"to": a.jeton_expo}], [a.id])
        a.refresh_from_db()
        self.assertFalse(a.actif)


class TelechargementParJetonTests(APITestCase):
    def test_piece_jointe_atelier_avec_token_dans_l_url(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from rest_framework_simplejwt.tokens import AccessToken
        ventes = Division.objects.create(name="Ventes")
        ris = creer_utilisateur("ris@iman.ne", "RIS", division=ventes)
        intrus = creer_utilisateur("rcb@iman.ne", "RCB", division=ventes)
        dossier = creer_dossier(creer_contact(commercial_responsable=ris), commercial_proprietaire=ris)
        self.client.force_authenticate(ris)
        rep = self.client.post(f"/api/v1/dossiers/{dossier.id}/atelier/messages/", {
            "texte": "BAT", "fichiers": [SimpleUploadedFile("bat.png", b"\x89PNG....", content_type="image/png")],
        })
        piece_id = rep.data["pieces_jointes"][0]["id"]
        self.client.force_authenticate(None)
        url = f"/api/v1/atelier/pieces-jointes/{piece_id}/telecharger/"
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(f"{url}?token={AccessToken.for_user(ris)}").status_code, 200)
        self.assertEqual(self.client.get(f"{url}?token={AccessToken.for_user(intrus)}").status_code, 403)
        self.assertEqual(self.client.get(f"{url}?token=nimportequoi").status_code, 401)


class ContactMobileTests(APITestCase):
    def setUp(self):
        self.ventes = Division.objects.create(name="Ventes")
        self.ris = creer_utilisateur("ris@iman.ne", "RIS", division=self.ventes)
        self.rcb = creer_utilisateur("rcb@iman.ne", "RCB", division=self.ventes, first_name="Virginie", last_name="K")
        self.prod = creer_utilisateur("prod@iman.ne", "CDP")

    def poster(self, user, **data):
        self.client.force_authenticate(user)
        corps = {"type": "PME", "nom": "Boulangerie Sahel", "telephone": "+227 90 00 00 00", **data}
        return self.client.post("/api/v1/mobile/contacts/", corps, format="json")

    def test_commercial_cree_un_contact_affecte_a_lui(self):
        rep = self.poster(self.ris, interlocuteur={"nom": "Moussa Issa", "fonction": "Gérant", "telephone": "96"})
        self.assertEqual(rep.status_code, 201)
        self.assertEqual(rep.data["commercial_responsable"], self.ris.id)
        self.assertEqual(rep.data["statut"], "PROSPECT")
        self.assertEqual(rep.data["interlocuteur"]["fonction"], "Gérant")
        contact = Contact.objects.get()
        self.assertEqual(contact.cree_par, self.ris)
        self.assertEqual(contact.personnes.get().prenom, "Moussa")
        # Il apparaît dans sa synchro, pas dans celle d'un autre commercial.
        self.assertEqual([c["id"] for c in self.client.get("/api/v1/mobile/synchro/").data["contacts"]], [contact.id])
        self.client.force_authenticate(self.rcb)
        self.assertEqual(self.client.get("/api/v1/mobile/synchro/").data["contacts"], [])

    def test_doublon_refuse_avec_le_nom_du_commercial(self):
        self.poster(self.rcb)
        rep = self.poster(self.ris, nom="boulangerie sahel")
        self.assertEqual(rep.status_code, 409)
        self.assertIn("Virginie K", rep.data["detail"])
        self.assertEqual(Contact.objects.count(), 1)

    def test_validations(self):
        self.assertEqual(self.poster(self.ris, nom="").status_code, 400)
        self.assertEqual(self.poster(self.ris, telephone="").status_code, 400)
        self.assertEqual(self.poster(self.ris, type="X").status_code, 400)

    def test_particulier(self):
        rep = self.poster(self.ris, type="PARTICULIER", nom="Aïcha Moussa", interlocuteur={"nom": "Ignoré"})
        self.assertEqual(rep.data["nom"], "Aïcha Moussa")
        self.assertIsNone(rep.data["interlocuteur"])

    def test_profil_sans_acces_contacts(self):
        self.assertEqual(self.poster(self.prod).status_code, 403)
        self.client.force_authenticate(self.prod)
        data = self.client.get("/api/v1/mobile/synchro/").data
        self.assertFalse(data["peut_gerer_contacts"])


class ContactMobileMultipartTests(APITestCase):
    def test_creation_avec_logo_statut_et_interlocuteur_json(self):
        import json as _json
        import tempfile
        from django.core.files.uploadedfile import SimpleUploadedFile
        ris = creer_utilisateur("ris2@iman.ne", "RIS")
        self.client.force_authenticate(ris)
        # PNG 1x1 valide (ImageField vérifie l'image)
        png = bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
            "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
        )
        with tempfile.TemporaryDirectory() as dossier, self.settings(MEDIA_ROOT=dossier):
            rep = self.client.post("/api/v1/mobile/contacts/", {
                "type": "INSTITUTION", "nom": "Mairie de Niamey", "email": "mairie@niamey.ne", "statut": "CLIENT",
                "interlocuteur": _json.dumps({"nom": "Ali Seyni", "fonction": "SG"}),
                "logo": SimpleUploadedFile("logo.png", png, content_type="image/png"),
            })
            self.assertEqual(rep.status_code, 201, rep.data)
            self.assertEqual(rep.data["statut"], "CLIENT")
            self.assertTrue(rep.data["logo"])
            self.assertEqual(rep.data["interlocuteur"]["fonction"], "SG")


class PeuplerDemoTests(APITestCase):
    """La commande peupler_demo joue tout le parcours par l'API : si une règle
    métier change, ce test le signale."""

    def test_parcours_complet_et_portefeuille(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from .models import DossierHistorique, Planning
        divisions = {n: Division.objects.create(name=n) for n in [
            "Direction Générale", "Numérique & Innovation", "Vente & Clientèle", "Marketing",
            "Visibilité, Infrastructure et Production",
        ]}
        equipe = [
            ("DG", "Direction Générale"), ("CDV", "Vente & Clientèle"), ("ASCOM", "Vente & Clientèle"),
            ("RIS", "Vente & Clientèle"), ("RCC", "Vente & Clientèle"), ("RCB", "Vente & Clientèle"),
            ("CDM", "Marketing"), ("SPI", "Marketing"), ("GRAPHISTE", "Marketing"), ("CDN", "Numérique & Innovation"),
            ("RDW", "Numérique & Innovation"), ("DEVELOPPEUR", "Numérique & Innovation"),
        ]
        for i, (role, div) in enumerate(equipe):
            creer_utilisateur(f"u{i}@iman.ne", role, division=divisions[div], first_name=role.title(), last_name="Test")
        call_command("peupler_demo", stdout=io.StringIO())

        d = Dossier.objects.get(titre="Lancement de la gamme Jus Baobab")
        self.assertEqual(d.statut, DossierStatut.TERMINE)
        self.assertEqual(d.contact.statut, "CLIENT")
        self.assertEqual(sum(p.montant for p in d.prestations.all()), 12_900_000)
        self.assertTrue(all(p.statut == "TERMINEE" for p in d.prestations.all()))
        self.assertGreaterEqual(DossierHistorique.objects.filter(dossier=d).count(), 15)
        self.assertEqual(d.created_at.date(), date(2026, 10, 22))
        self.assertTrue(User.objects.filter(role="VIP").exists())  # chef Production créé
        self.assertGreater(Dossier.objects.filter(created_at__year=2025).count(), 20)
        self.assertTrue(Planning.objects.filter(etat="VALIDE").exists())
        self.assertTrue(Rapport.objects.filter(genere_le__isnull=False).exists())
        with self.assertRaises(CommandError):  # pas deux fois
            call_command("peupler_demo", stdout=io.StringIO())


class ValidationsTests(APITestCase):
    """GET /validations/ — ce qui attend chaque profil."""

    def setUp(self):
        from .models import DemandeValidation, Passation
        self.ventes = Division.objects.create(name="Ventes")
        self.marketing = Division.objects.create(name="Marketing")
        self.dg = creer_utilisateur("dg@iman.ne", "DG")
        self.cdv = creer_utilisateur("cdv@iman.ne", "CDV", division=self.ventes)
        self.cdm = creer_utilisateur("cdm@iman.ne", "CDM", division=self.marketing)
        self.rcb = creer_utilisateur("rcb@iman.ne", "RCB", division=self.ventes, first_name="Virginie", last_name="K")
        contact = creer_contact(commercial_responsable=self.rcb)
        self.dossier = creer_dossier(contact, responsable=self.rcb, commercial_proprietaire=self.rcb,
                                     division=self.ventes, createur=self.rcb)
        DemandeValidation.objects.create(dossier=self.dossier, libelle="BAT affiche", demandeur=self.rcb, valideur=self.cdm)
        Passation.objects.create(dossier=self.dossier, division_origine=self.ventes, division_destination=self.marketing,
                                 consigne="Maquette", auteur=self.rcb)
        lundi = date.today() - timedelta(days=date.today().weekday())
        planning = Planning.objects.create(commercial=self.rcb, semaine=lundi, etat="SOUMIS")
        ActivitePlanning.objects.create(planning=planning, jour=0, creneau=Creneau.MATIN,
                                        type=ActiviteType.VISITE_CLIENT, cible="Airtel")

    def get(self, user):
        self.client.force_authenticate(user)
        rep = self.client.get("/api/v1/validations/")
        self.assertEqual(rep.status_code, 200)
        return rep.json()

    def test_chef_de_division(self):
        d = self.get(self.cdm)
        self.assertEqual(len(d["a_valider"]), 1)
        self.assertEqual(d["a_valider"][0]["demandeur"], "RCB (Virginie K)")
        self.assertEqual(d["a_valider"][0]["dossier"]["client"], "Acme")
        self.assertEqual(len(d["passations"]), 1)
        self.assertEqual(d["total"], 2)

    def test_cdv_valide_les_plannings(self):
        d = self.get(self.cdv)
        self.assertNotIn("rapports", d)  # plus de visa des rapports
        self.assertEqual(len(d["plannings"]), 1)
        self.assertEqual(d["plannings"][0]["activites"][0]["cible"], "Airtel")
        self.assertEqual(d["total"], 1)

    def test_dg_voit_tout(self):
        d = self.get(self.dg)
        self.assertEqual(len(d["a_valider"]), 1)
        self.assertEqual(len(d["passations"]), 1)
        self.assertEqual(d["plannings"], [])

    def test_commercial_voit_ses_demandes(self):
        d = self.get(self.rcb)
        self.assertEqual(d["total"], 0)
        self.assertEqual(len(d["mes_demandes"]), 1)
        self.assertEqual(d["mes_demandes"][0]["valideur"], self.cdm.get_full_name() or self.cdm.email)


class DetailValidationTests(APITestCase):
    """Cycle complet d'un document à valider : demande → renvoi pour
    modification → nouvelle version → validation, avec commentaires."""

    def setUp(self):
        # Fichiers écrits dans un dossier temporaire, pas dans private_media.
        import shutil, tempfile
        from .models import private_storage
        dossier_tmp = tempfile.mkdtemp()
        anciens = {k: private_storage.__dict__.get(k) for k in ("base_location", "location")}
        private_storage.__dict__.update(base_location=dossier_tmp, location=dossier_tmp)
        self.addCleanup(lambda: [private_storage.__dict__.pop(k, None) for k in anciens]
                        and private_storage.__dict__.update({k: v for k, v in anciens.items() if v}))
        self.addCleanup(shutil.rmtree, dossier_tmp, True)
        ventes = Division.objects.create(name="Ventes")
        self.rcb = creer_utilisateur("rcb@iman.ne", "RCB", division=ventes, first_name="Virginie", last_name="K")
        self.cg = creer_utilisateur("cg@iman.ne", "CG", first_name="Awa", last_name="Comptable")
        self.autre = creer_utilisateur("ris@iman.ne", "RIS", division=ventes)
        contact = creer_contact(commercial_responsable=self.rcb)
        self.dossier = creer_dossier(contact, responsable=self.rcb, commercial_proprietaire=self.rcb,
                                     division=ventes, createur=self.rcb)
        self.dossier.prestations.create(nom="Film", montant=Decimal("1200000"))
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.client.force_authenticate(self.rcb)
        doc = self.client.post(f"/api/v1/dossiers/{self.dossier.id}/documents/", {
            "fichier": SimpleUploadedFile("devis.pdf", b"%PDF-1.4 v1", content_type="application/pdf"),
            "nom": "Devis film", "categorie": "DEVIS"}, format="multipart").json()
        rep = self.client.post(f"/api/v1/dossiers/{self.dossier.id}/demander-validation/",
                               {"valideur": self.cg.id, "document": doc["id"], "libelle": "Devis film",
                                "note": "Merci de vérifier les remises."}, format="json")
        self.assertEqual(rep.status_code, 200)
        self.demande_id = rep.json()["id"]

    def detail(self, user):
        self.client.force_authenticate(user)
        return self.client.get(f"/api/v1/validations/{self.demande_id}/")

    def test_cycle_complet(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        d = self.detail(self.cg).json()
        self.assertTrue(d["peut_decider"])
        self.assertEqual(len(d["versions"]), 1)
        self.assertEqual(d["commentaires"][0]["texte"], "Merci de vérifier les remises.")
        self.assertEqual(d["montant"], 1200000)
        # La CG ne voit pas le dossier, mais peut ouvrir le document qu'on lui soumet.
        self.assertEqual(self.client.get(f"/api/v1/dossiers/documents/{d['document']['id']}/telecharger/?apercu=1").status_code, 200)

        # Renvoi sans motif refusé, puis avec motif.
        url = f"/api/v1/dossiers/demandes-validation/{self.demande_id}/repondre/"
        self.assertEqual(self.client.post(url, {"statut": "REFUSEE"}, format="json").status_code, 400)
        self.assertEqual(self.client.post(url, {"statut": "REFUSEE", "commentaire": "Remise à 10 %"}, format="json").status_code, 200)

        self.client.force_authenticate(self.rcb)
        v = self.client.get("/api/v1/validations/").json()
        self.assertEqual(len(v["a_corriger"]), 1)
        self.assertEqual(v["total"], 1)

        rep = self.client.post(f"/api/v1/validations/{self.demande_id}/nouvelle-version/", {
            "fichier": SimpleUploadedFile("devis-v2.pdf", b"%PDF-1.4 v2", content_type="application/pdf"),
            "note": "Remise corrigée"}, format="multipart")
        self.assertEqual(rep.status_code, 200, rep.content)
        d = rep.json()
        self.assertEqual(d["statut"], "EN_ATTENTE")
        self.assertEqual([x["numero"] for x in d["versions"]], [2, 1])
        self.assertEqual(d["document"]["nom"], "Devis film (v2)")
        self.assertEqual([c["type"] for c in d["commentaires"]], ["COMMENTAIRE", "A_CORRIGER", "NOUVELLE_VERSION"])

        # Relance : une fois par heure maximum.
        self.assertEqual(self.client.post(f"/api/v1/validations/{self.demande_id}/relancer/").status_code, 200)
        self.assertEqual(self.client.post(f"/api/v1/validations/{self.demande_id}/relancer/").status_code, 400)

        self.client.force_authenticate(self.cg)
        self.client.post(f"/api/v1/validations/{self.demande_id}/commentaires/", {"texte": "C'est bon."}, format="json")
        self.assertEqual(self.client.post(url, {"statut": "APPROUVEE"}, format="json").status_code, 200)
        self.assertEqual(self.client.post(url, {"statut": "APPROUVEE"}, format="json").status_code, 400)
        d = self.detail(self.rcb).json()
        self.assertEqual(d["statut_display"], "Validé")
        self.assertFalse(d["peut_deposer_version"])

    def test_acces_refuse_aux_autres(self):
        self.assertEqual(self.detail(self.autre).status_code, 403)
        self.client.force_authenticate(self.autre)
        self.assertEqual(self.client.post(f"/api/v1/validations/{self.demande_id}/relancer/").status_code, 403)


class DocumentExempleTests(APITestCase):
    """Commande utiliser_document_exemple + fichier partagé protégé."""

    def setUp(self):
        import shutil, tempfile
        from .models import private_storage
        dossier_tmp = tempfile.mkdtemp()
        anciens = {k: private_storage.__dict__.get(k) for k in ("base_location", "location")}
        private_storage.__dict__.update(base_location=dossier_tmp, location=dossier_tmp)
        self.addCleanup(lambda: [private_storage.__dict__.pop(k, None) for k in anciens]
                        and private_storage.__dict__.update({k: v for k, v in anciens.items() if v}))
        self.addCleanup(shutil.rmtree, dossier_tmp, True)
        self.storage = private_storage

    def test_toutes_les_pieces_pointent_sur_l_exemple(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.core.management import call_command
        from .management.commands.utiliser_document_exemple import CHEMIN, SOURCE
        from .models import DocumentDossier
        ris = creer_utilisateur("ris@iman.ne", "RIS")
        dossier = creer_dossier(creer_contact(commercial_responsable=ris), commercial_proprietaire=ris)
        self.client.force_authenticate(ris)
        for nom in ("bat.png", "devis.pdf"):
            self.client.post(f"/api/v1/dossiers/{dossier.id}/documents/", {
                "fichier": SimpleUploadedFile(nom, b"x"), "nom": nom}, format="multipart")
        self.client.post(f"/api/v1/dossiers/{dossier.id}/atelier/messages/", {
            "texte": "BAT", "fichiers": [SimpleUploadedFile("bat.png", b"\x89PNG", content_type="image/png")]})
        call_command("utiliser_document_exemple", "--pieces-jointes", "--nettoyer", stdout=io.StringIO())

        self.assertEqual(set(DocumentDossier.objects.values_list("fichier", flat=True)), {CHEMIN})
        piece = dossier.messages_atelier.first().pieces_jointes.first()
        self.assertEqual((piece.fichier.name, piece.nom_original, piece.type_mime), (CHEMIN, "bat.pdf", "application/pdf"))
        rep = self.client.get(f"/api/v1/dossiers/documents/{DocumentDossier.objects.first().id}/telecharger/")
        self.assertEqual(b"".join(rep.streaming_content), SOURCE.read_bytes())

        # Supprimer un document ne supprime pas le fichier partagé…
        self.client.delete(f"/api/v1/dossiers/documents/{DocumentDossier.objects.first().id}/")
        self.assertTrue(self.storage.exists(CHEMIN))
        # … sauf quand plus rien ne l'utilise.
        for d in DocumentDossier.objects.all():
            d.delete()
        piece.delete()
        self.assertFalse(self.storage.exists(CHEMIN))


class ObjectifsTests(APITestCase):
    """La DG fixe l'objectif du mois, la CDV le répartit par portefeuille."""

    def setUp(self):
        ventes = Division.objects.create(name="Ventes")
        self.dg = creer_utilisateur("dg@iman.ne", "DG")
        self.cdv = creer_utilisateur("cdv@iman.ne", "CDV", division=ventes)
        self.rcb = creer_utilisateur("rcb@iman.ne", "RCB", division=ventes, first_name="Virginie", last_name="K")
        self.ris = creer_utilisateur("ris@iman.ne", "RIS", division=ventes, first_name="Chamsya", last_name="A")
        # Dossier terminé de 3 M pour la RCB, créé en novembre ; un autre en cours de 1 M.
        for statut, montant in ((DossierStatut.TERMINE, "3000000"), (DossierStatut.PRIS_EN_CHARGE, "1000000")):
            d = creer_dossier(creer_contact(commercial_responsable=self.rcb), commercial_proprietaire=self.rcb)
            Dossier.objects.filter(pk=d.pk).update(statut=statut, created_at=datetime(2026, 11, 10, tzinfo=dt_tz.utc))
            d.prestations.create(nom="P", montant=Decimal(montant))
        self.patch = mock.patch("crm.views_objectifs.aujourd_hui", return_value=date(2026, 11, 20))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def put(self, user, url, data):
        self.client.force_authenticate(user)
        return self.client.put(f"/api/v1/objectifs/{url}/", data, format="json")

    def test_parcours_complet(self):
        # Seule la DG fixe l'objectif ; la CDV ne peut pas répartir avant.
        self.assertEqual(self.put(self.cdv, "fixer", {"annee": 2026, "mois": 11, "montant": 10_000_000}).status_code, 403)
        self.assertEqual(self.put(self.cdv, "repartir", {"annee": 2026, "mois": 11, "repartition": []}).status_code, 400)
        with mock.patch("crm.views_objectifs.notifier_utilisateurs") as notif:
            rep = self.put(self.dg, "fixer", {"annee": 2026, "mois": 11, "montant": 10_000_000})
        self.assertEqual(rep.status_code, 201)
        self.assertEqual(notif.call_args.args[0], [self.cdv.id])

        # La CDV répartit ; un commercial ne peut pas.
        repartition = {"annee": 2026, "mois": 11, "repartition": [
            {"commercial": self.rcb.id, "montant": 6_000_000}, {"commercial": self.ris.id, "montant": 3_000_000}]}
        self.assertEqual(self.put(self.rcb, "repartir", repartition).status_code, 403)
        self.assertEqual(self.put(self.cdv, "repartir", {**repartition, "repartition": [
            {"commercial": self.cdv.id, "montant": 1}]}).status_code, 400)
        with mock.patch("crm.views_objectifs.notifier_utilisateur") as notif:
            d = self.put(self.cdv, "repartir", repartition).json()
        self.assertEqual(notif.call_count, 2)
        self.assertEqual(Decimal(d["global"]["cible"]), Decimal("10000000"))
        self.assertEqual(Decimal(d["global"]["genere"]), Decimal("3000000"))
        self.assertEqual(Decimal(d["global"]["reste"]), Decimal("7000000"))
        self.assertEqual(Decimal(d["non_reparti"]), Decimal("1000000"))
        self.assertEqual(d["jours_restants"], 11)  # du 20 au 30 novembre inclus
        self.assertEqual(d["date_limite"], "2026-11-30")
        rcb = next(p for p in d["portefeuilles"] if p["commercial"] == self.rcb.id)
        self.assertEqual((Decimal(rcb["cible"]), Decimal(rcb["genere"]), Decimal(rcb["reste"]), Decimal(rcb["potentiel"])),
                         (Decimal("6000000"), Decimal("3000000"), Decimal("3000000"), Decimal("1000000")))
        self.assertEqual(rcb["nom"], "RCB (Virginie K)")

        # Le commercial ne voit que son portefeuille, sans le total de l'agence.
        self.client.force_authenticate(self.ris)
        d = self.client.get("/api/v1/objectifs/?annee=2026&mois=11").json()
        self.assertEqual([p["commercial"] for p in d["portefeuilles"]], [self.ris.id])
        self.assertNotIn("global", d)
        self.assertEqual(Decimal(d["portefeuilles"][0]["reste"]), Decimal("3000000"))

        # Retirer un portefeuille de la répartition (montant 0).
        d = self.put(self.cdv, "repartir", {"annee": 2026, "mois": 11, "repartition": [
            {"commercial": self.ris.id, "montant": 0}]}).json()
        self.assertFalse(next(p for p in d["portefeuilles"] if p["commercial"] == self.ris.id)["a_un_objectif"])

    def test_vue_annuelle_et_mois_par_defaut(self):
        self.put(self.dg, "fixer", {"annee": 2026, "mois": 11, "montant": 5_000_000})
        self.client.force_authenticate(self.dg)
        an = self.client.get("/api/v1/objectifs/annee/?annee=2026").json()
        nov = an["mois"][10]
        self.assertEqual((nov["objectif_fixe"], Decimal(nov["genere"])), (True, Decimal("3000000")))
        self.assertFalse(an["mois"][0]["objectif_fixe"])
        d = self.client.get("/api/v1/objectifs/").json()
        self.assertEqual((d["annee"], d["mois"], d["libelle"]), (2026, 11, "Novembre 2026"))
        self.client.force_authenticate(self.rcb)
        self.assertEqual(self.client.get("/api/v1/objectifs/annee/").status_code, 403)

    def test_le_ca_compte_au_mois_de_realisation(self):
        # Créé en octobre, terminé le 15 novembre → compte en novembre, pas en octobre.
        d = creer_dossier(creer_contact(commercial_responsable=self.ris), commercial_proprietaire=self.ris)
        d.prestations.create(nom="P", montant=Decimal("2000000"))
        Dossier.objects.filter(pk=d.pk).update(created_at=datetime(2026, 10, 5, tzinfo=dt_tz.utc))
        with mock.patch("django.utils.timezone.now", return_value=datetime(2026, 11, 15, 9, tzinfo=dt_tz.utc)):
            d.refresh_from_db()
            d.statut = DossierStatut.TERMINE
            d.save()
        self.assertEqual(d.realise_le, date(2026, 11, 15))
        self.client.force_authenticate(self.dg)
        nov = self.client.get("/api/v1/objectifs/?annee=2026&mois=11").json()
        ris = next(p for p in nov["portefeuilles"] if p["commercial"] == self.ris.id)
        self.assertEqual(Decimal(ris["genere"]), Decimal("2000000"))
        octo = self.client.get("/api/v1/objectifs/?annee=2026&mois=10").json()
        self.assertEqual(Decimal(next(p for p in octo["portefeuilles"] if p["commercial"] == self.ris.id)["genere"]), Decimal("0"))
        # Rouvert : il n'est plus « réalisé », la date disparaît.
        d.statut = DossierStatut.PRODUCTION
        d.save()
        self.assertIsNone(d.realise_le)


class PlanificateurTests(APITestCase):
    def test_heure_de_generation_le_vendredi(self):
        from .rapports import generer_rapports_dus
        creer_utilisateur("ris@iman.ne", "RIS")
        User.objects.update(date_joined=datetime(2026, 1, 1, tzinfo=dt_tz.utc))
        lundi = date(2026, 11, 23)
        # Vendredi 27 novembre, 15 h à Niamey (14 h UTC) : pas encore.
        with mock.patch("django.utils.timezone.now", return_value=datetime(2026, 11, 27, 14, tzinfo=dt_tz.utc)):
            generer_rapports_dus(notifier=False)
        self.assertFalse(Rapport.objects.filter(periode_debut=lundi).exists())
        # 17 h à Niamey (16 h UTC) : généré.
        with mock.patch("django.utils.timezone.now", return_value=datetime(2026, 11, 27, 16, tzinfo=dt_tz.utc)):
            generer_rapports_dus(notifier=False)
        self.assertTrue(Rapport.objects.filter(periode_debut=lundi, type=RapportType.HEBDOMADAIRE).exists())

    def test_demarre_seulement_avec_le_serveur(self):
        from .planificateur import doit_demarrer
        with mock.patch.dict("os.environ", {"RUN_MAIN": "true", "PLANIFICATEUR_ACTIF": "1"}):
            self.assertTrue(doit_demarrer(["manage.py", "runserver"]))
            self.assertFalse(doit_demarrer(["manage.py", "test"]))
            self.assertFalse(doit_demarrer(["manage.py", "migrate"]))
            self.assertTrue(doit_demarrer(["/usr/bin/daphne", "config.asgi:application"]))
        with mock.patch.dict("os.environ", {"RUN_MAIN": "", "PLANIFICATEUR_ACTIF": "1"}):
            self.assertFalse(doit_demarrer(["manage.py", "runserver"]))  # processus de rechargement
        with mock.patch.dict("os.environ", {"RUN_MAIN": "true", "PLANIFICATEUR_ACTIF": "0"}):
            self.assertFalse(doit_demarrer(["manage.py", "runserver"]))


class DeconnexionTests(APITestCase):
    def test_le_refresh_token_est_revoque_a_la_deconnexion(self):
        creer_utilisateur("ris@iman.ne", "RIS")
        jetons = self.client.post("/api/v1/auth/token/", {"email": "ris@iman.ne", "password": "x"}, format="json").json()
        self.assertEqual(self.client.post("/api/v1/auth/token/blacklist/", {"refresh": jetons["refresh"]}, format="json").status_code, 200)
        rep = self.client.post("/api/v1/auth/token/refresh/", {"refresh": jetons["refresh"]}, format="json")
        self.assertEqual(rep.status_code, 401)
