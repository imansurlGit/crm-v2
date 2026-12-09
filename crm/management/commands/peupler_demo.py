"""Remplit la base avec des données réalistes de l'agence, et joue de bout en
bout le parcours d'un client — de la prospection à la clôture du dossier.

    python manage.py peupler_demo

Deux parties :

1. « L'histoire Sahel Agro » — jouée par l'API, étape par étape, par le bon
   acteur à chaque fois (mêmes règles et mêmes contrôles que l'application),
   à des dates réalistes (octobre → décembre 2026) :
     planning de prospection (RCC) → validé par la CDV → visite réalisée →
     prospect créé → interlocuteurs → rendez-vous → dossier → prestations →
     devis déposé → validation DG → transmission au Marketing → conception
     dans l'atelier → BAT validé → transmission à la Production → alerte
     papier résolue → impression → spot vidéo → community management →
     soirée de lancement → livraison → facture → paiement → dossier terminé,
     et les rapports hebdomadaires du commercial (soumis, visés, validés).

2. « Le portefeuille » — une trentaine de clients et une soixantaine de
   dossiers sur 2025 et 2026 (pour la page Finance et la comparaison N-1),
   plannings, rapports, agenda, discussions, validations et alertes en
   cours, pour que chaque profil ait quelque chose à traiter.

Les comptes existants sont réutilisés. Seul le chef de la division
Visibilité, Infrastructure et Production (rôle VIP) est créé s'il manque.
La commande refuse de tourner deux fois (sauf --force).
"""

import random
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest import mock
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from rest_framework.test import APIClient

from crm.management.commands.utiliser_document_exemple import SOURCE as SOURCE_EXEMPLE
from crm.rapports import generer_rapports_dus
from crm.models import (
    AlerteAtelier, Contact, ContactStatut, ContactType, Division, Dossier, DossierHistorique, DossierStatut,
    HistoriqueType, Interaction, LectureAtelier, MessageAtelier, Personne, Prestation, PrestationCategorie,
    PrestationStatut, Rapport, Tache, User,
)

NIAMEY = ZoneInfo("Africa/Niamey")
MOT_DE_PASSE_NOUVEAUX = "Iman@2026"
CLIENT_HISTOIRE = "Sahel Agro SA"


def a(jour, heure="09:00"):
    """Date et heure de Niamey → datetime « aware »."""
    h, m = (int(x) for x in heure.split(":"))
    return datetime.combine(jour, time(h, m), tzinfo=NIAMEY)


def lundi(d):
    return d - timedelta(days=d.weekday())


# ————— Fichiers de démonstration (générés, sans dépendance externe) —————

def document_exemple(nom):
    """Toutes les pièces de la démo utilisent le même document d'exemple
    réaliste : un devis IMAN sur papier à en-tête (crm/demo/)."""
    return SimpleUploadedFile(nom, SOURCE_EXEMPLE.read_bytes(), content_type="application/pdf")


class Command(BaseCommand):
    help = "Remplit la base de données réalistes et joue le parcours complet d'un client (voir le docstring)."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Tourner même si les données de démo existent déjà.")

    # ————— Outils —————

    def appel(self, user, methode, url, data=None, multipart=False):
        """Appel de l'API comme l'application, au nom de `user`. Arrête tout
        si l'API refuse : le parcours doit respecter les vraies règles."""
        client = APIClient()
        client.force_authenticate(user)
        fn = getattr(client, methode)
        rep = fn(f"/api/v1/{url}", data, format=None if multipart else "json") if data is not None else fn(f"/api/v1/{url}")
        if rep.status_code >= 400:
            raise CommandError(f"{methode.upper()} {url} par {user} → {rep.status_code} : {getattr(rep, 'data', rep.content)}")
        return rep.data

    @contextmanager
    def le(self, quand):
        """Tout ce qui est créé dans ce bloc porte la date `quand`."""
        with mock.patch("django.utils.timezone.now", return_value=quand):
            yield

    def etape(self, texte):
        self.stdout.write(f"  • {texte}")

    def message(self, dossier_id, auteur, quand, texte, annonce=False, fichier=None):
        data = {"texte": texte}
        if annonce:
            data["annonce"] = "true"
        if fichier:
            data["fichiers"] = [fichier]
        with self.le(quand):
            return self.appel(auteur, "post", f"dossiers/{dossier_id}/atelier/messages/", data, multipart=True)

    def statut(self, dossier_id, user, quand, statut, **extra):
        with self.le(quand):
            return self.appel(user, "put", f"dossiers/{dossier_id}/modifier/", {"statut": statut, **extra})

    # ————— Point d'entrée —————

    def handle(self, *args, **opts):
        if Contact.objects.filter(organisation=CLIENT_HISTOIRE).exists() and not opts["force"]:
            raise CommandError(f"Les données de démo sont déjà là (contact « {CLIENT_HISTOIRE} »). --force pour recommencer quand même.")
        settings.EXPO_PUSH_ACTIF = False  # pas de notifications push vers les vrais téléphones
        self.alea = random.Random(2026)
        self.aujourdhui = date.today()

        with transaction.atomic():
            self.preparer_equipe()
            self.stdout.write(self.style.MIGRATE_HEADING("1. Parcours complet : Sahel Agro SA"))
            self.histoire_sahel_agro()
            self.stdout.write(self.style.MIGRATE_HEADING("2. Portefeuille de l'agence"))
            self.portefeuille()
            self.plannings_et_rapports()
            self.agenda()
            self.vie_des_ateliers()

        self.stdout.write(self.style.SUCCESS(
            f"Terminé : {Contact.objects.count()} contacts, {Dossier.objects.count()} dossiers, "
            f"{Prestation.objects.count()} prestations, {MessageAtelier.objects.count()} messages, "
            f"{Rapport.objects.count()} rapports."
        ))

    # ————— Équipe —————

    def preparer_equipe(self):
        def division(nom):
            d = Division.objects.filter(name__icontains=nom).first()
            if not d:
                raise CommandError(f"Division introuvable : {nom}")
            return d

        self.div_dg = division("Direction")
        self.div_num = division("Numérique")
        self.div_vente = division("Vente")
        self.div_marketing = division("Marketing")
        self.div_prod = division("Production")

        def role(r, **filtre):
            u = User.objects.filter(role=r, is_active=True, **filtre).order_by("id").first()
            if not u:
                raise CommandError(f"Aucun utilisateur actif avec le rôle {r}.")
            return u

        self.dg = role("DG")
        self.cdv = role("CDV")
        self.ascom = role("ASCOM")
        self.ris = role("RIS")
        self.rcc = role("RCC")
        self.rcb = role("RCB")
        self.cdm = role("CDM")
        self.cdn = role("CDN")
        self.spi = role("SPI")
        self.rdw = role("RDW")
        graphistes = list(User.objects.filter(role="GRAPHISTE", is_active=True).order_by("id"))
        self.graphiste, self.graphiste2 = graphistes[0], graphistes[-1]
        self.dev = User.objects.filter(role="DEVELOPPEUR", is_active=True, is_superuser=False).first() or role("DEVELOPPEUR")
        self.compta = User.objects.filter(role="CG", is_active=True).first()

        self.vip = User.objects.filter(role="VIP", is_active=True).first()
        if not self.vip:
            self.vip = User.objects.create_user(
                email="vip@iman.ne", password=MOT_DE_PASSE_NOUVEAUX, first_name="Ibrahim", last_name="Moussa",
                role="VIP", division=self.div_prod,
            )
            self.stdout.write(f"  • Compte créé : {self.vip.email} (chef Production, mot de passe {MOT_DE_PASSE_NOUVEAUX})")
        self.commerciaux = [self.ris, self.rcc, self.rcb]

        # Qui produit quoi
        self.metiers = {
            PrestationCategorie.CONCEPTION_GRAPHIQUE: (self.div_marketing, [self.graphiste, self.graphiste2]),
            PrestationCategorie.PRODUCTION_AUDIOVISUELLE: (self.div_marketing, [self.spi]),
            PrestationCategorie.RELATIONS_PRESSE: (self.div_marketing, [self.cdm]),
            PrestationCategorie.MARKETING_DIGITAL: (self.div_num, [self.rdw]),
            PrestationCategorie.COMMUNITY_MANAGEMENT: (self.div_num, [self.rdw]),
            PrestationCategorie.DEVELOPPEMENT_WEB: (self.div_num, [self.dev]),
            PrestationCategorie.IMPRESSION: (self.div_prod, [self.vip]),
            PrestationCategorie.EVENEMENTIEL: (self.div_prod, [self.vip]),
        }

    # ————— 1. L'histoire complète, jouée par l'API —————

    def histoire_sahel_agro(self):
        rcc, cdv, dg, cdm, vip = self.rcc, self.cdv, self.dg, self.cdm, self.vip
        # Les exécutants (graphiste, vidéaste, community manager) n'ont pas accès
        # aux dossiers : leur chef de division agit pour l'équipe dans l'atelier.
        g, cdn = self.graphiste, self.cdn
        s1 = date(2026, 10, 19)  # semaine de prospection

        # Planning de la semaine, soumis puis validé par la CDV
        with self.le(a(s1 - timedelta(days=3), "15:10")):
            planning = self.appel(rcc, "get", f"plannings/{s1}/")
            self.appel(rcc, "put", f"plannings/{planning['id']}/activites/", [
                {"jour": 0, "creneau": "MATIN", "type": "PROSPECTION", "cible": CLIENT_HISTOIRE},
                {"jour": 0, "creneau": "APRES_MIDI", "type": "PROSPECTION", "cible": "Zone industrielle de Niamey"},
                {"jour": 1, "creneau": "MATIN", "type": "SUIVI_CLIENTS", "cible": "Relances proformas"},
                {"jour": 2, "creneau": "MATIN", "type": "VISITE_CLIENT", "cible": "Clients grands comptes"},
                {"jour": 3, "creneau": "APRES_MIDI", "type": "ADMINISTRATION", "cible": "Proformas"},
                {"jour": 4, "creneau": "APRES_MIDI", "type": "RAPPORT_PLANNING", "cible": "Rapport de la semaine"},
            ])
            self.appel(rcc, "post", f"plannings/{planning['id']}/soumettre/")
        with self.le(a(s1 - timedelta(days=3), "17:40")):
            self.appel(cdv, "post", f"plannings/{planning['id']}/valider/")
        self.etape(f"Planning de prospection de {rcc.get_full_name()} (semaine du {s1:%d/%m}) soumis et validé par la CDV")

        # Visite réalisée → le prospect est créé depuis l'activité
        activite = next(x for x in self.appel(rcc, "get", f"plannings/{s1}/")["activites"] if x["cible"] == CLIENT_HISTOIRE)
        with self.le(a(s1, "12:30")):
            self.appel(rcc, "put", f"activites-planning/{activite['id']}/realiser/", {
                "realisee": True,
                "compte_rendu": "Rencontre avec la directrice marketing : lancement d'une gamme de jus de baobab prévu "
                                "début décembre, cherche une agence pour toute la campagne.",
            })
            self.appel(rcc, "post", f"activites-planning/{activite['id']}/creer-prospect/", {"nom": CLIENT_HISTOIRE, "type": "GRANDE_ENTREPRISE"})
        contact = Contact.objects.get(organisation=CLIENT_HISTOIRE)
        with self.le(a(s1, "12:45")):
            self.appel(rcc, "put", f"contacts/{contact.id}/modifier/", {
                "secteur": "Agroalimentaire", "telephone": "+227 20 73 41 18", "email": "contact@sahelagro.ne",
                "ville": "Niamey", "adresse": "Zone industrielle, route de Tillabéri", "source": "PROSPECTION",
                "notes": "Industriel agroalimentaire (jus, farines). Budget communication annuel important.",
            })
            self.appel(rcc, "post", f"contacts/{contact.id}/personnes/", [
                {"prenom": "Mariama", "nom": "Hamani", "fonction": "Directrice marketing", "telephone": "+227 96 41 22 10",
                 "email": "m.hamani@sahelagro.ne", "principal": True},
                {"prenom": "Abdou", "nom": "Saidou", "fonction": "Directeur administratif et financier", "telephone": "+227 90 18 77 31",
                 "email": "a.saidou@sahelagro.ne", "principal": False},
            ])
        self.etape(f"Visite réalisée, prospect « {CLIENT_HISTOIRE} » créé avec 2 interlocuteurs")

        # Rendez-vous de cadrage → dossier
        with self.le(a(s1 + timedelta(days=1), "16:00")):
            self.appel(rcc, "post", "evenements/creer/", {
                "titre": "Cadrage campagne Jus Baobab — Sahel Agro", "type": "RDV_PROSPECT",
                "date": str(s1 + timedelta(days=3)), "heure_debut": "10:00", "heure_fin": "11:30",
                "lieu": "Sahel Agro, zone industrielle", "contact": contact.id, "participants": [cdm.id],
                "description": "Présenter l'agence et recueillir le besoin détaillé.",
            })
        with self.le(a(s1 + timedelta(days=3), "11:45")):
            dossier = self.appel(rcc, "post", "dossiers/creer/", {
                "contact": contact.id, "categorie": "CLIENT", "titre": "Lancement de la gamme Jus Baobab",
                "description_besoin": "Campagne complète de lancement : habillage packaging, affiches et kakémonos, "
                                      "spot vidéo 30 s, community management 3 mois, soirée de lancement le 3 décembre.",
                "priorite": "HAUTE", "date_limite": "2026-12-04",
                "livrables_cles": "Packaging, 2 000 affiches A2, 20 kakémonos, spot TV/réseaux 30 s, soirée de lancement",
                "prochaine_action": "Envoyer le devis",
            })
            d = dossier["id"]
            self.appel(rcc, "post", f"dossiers/{d}/interactions/creer/", {
                "type": "RENCONTRE", "objet": "Réunion de cadrage",
                "resume": "Besoin confirmé : campagne de lancement complète, sortie en magasin le 4 décembre.",
                "resultat": "Accord de principe, attend le devis.", "prochaine_action": "Devis sous 5 jours",
                "date_relance": str(s1 + timedelta(days=8)),
            })
        self.etape(f"Rendez-vous de cadrage, dossier {dossier['reference']} créé")

        prestations = {}
        lignes = [
            ("packaging", "Habillage packaging et déclinaisons affiches", PrestationCategorie.CONCEPTION_GRAPHIQUE, 1_800_000, "2026-11-06"),
            ("impression", "Impression 2 000 affiches A2 et 20 kakémonos", PrestationCategorie.IMPRESSION, 3_150_000, "2026-11-20"),
            ("spot", "Spot vidéo 30 s (TV et réseaux)", PrestationCategorie.PRODUCTION_AUDIOVISUELLE, 2_400_000, "2026-11-25"),
            ("cm", "Community management 3 mois", PrestationCategorie.COMMUNITY_MANAGEMENT, 1_350_000, "2027-02-28"),
            ("soiree", "Soirée de lancement (200 invités)", PrestationCategorie.EVENEMENTIEL, 4_200_000, "2026-12-03"),
        ]
        with self.le(a(s1 + timedelta(days=4), "10:00")):
            for cle, nom, cat, montant, ech in lignes:
                div, gens = self.metiers[cat]
                prestations[cle] = self.appel(rcc, "post", f"dossiers/{d}/prestations/creer/", {
                    "nom": nom, "categorie": cat, "division": div.id, "collaborateur": gens[0].id,
                    "montant": montant, "echeance": ech,
                })["id"]
            devis = self.appel(rcc, "post", f"dossiers/{d}/documents/", {
                "nom": "Devis campagne Jus Baobab", "categorie": "DEVIS",
                "fichier": document_exemple("devis-jus-baobab.pdf"),
            }, multipart=True)
            # Au-delà de 5 M FCFA, le devis passe par la DG avant envoi
            demande = self.appel(rcc, "post", f"dossiers/{d}/demander-validation/", {
                "valideur": dg.id, "document": devis["id"], "libelle": "Devis 12,9 M FCFA avant envoi au client",
                "echeance": str(s1 + timedelta(days=5)),
            })
        with self.le(a(s1 + timedelta(days=5), "08:50")):
            self.appel(dg, "post", f"dossiers/demandes-validation/{demande['id']}/repondre/", {
                "statut": "APPROUVEE", "commentaire": "OK, remise de 5 % maximum si le client négocie.",
            })
        with self.le(a(s1 + timedelta(days=7), "17:20")):
            self.appel(rcc, "post", f"dossiers/{d}/interactions/creer/", {
                "type": "EMAIL", "objet": "Envoi du devis", "resume": "Devis de 12,9 M FCFA envoyé à Mme Hamani.",
                "resultat": "Bon de commande signé le jour même.", "prochaine_action": "Lancer la conception",
            })
            self.appel(rcc, "put", f"contacts/{contact.id}/modifier/", {"statut": ContactStatut.CLIENT})
        self.etape("5 prestations (12,9 M FCFA), devis déposé, validé par la DG, accepté : le prospect devient client")

        # Passation au Marketing pour la conception
        with self.le(a(s1 + timedelta(days=8), "09:05")):
            passation = self.appel(rcc, "post", f"dossiers/{d}/transmettre/", {
                "division_destination": self.div_marketing.id, "destinataire": cdm.id,
                "consigne": "Charte et packaging Jus Baobab, BAT attendu pour le 4/11.", "echeance": "2026-11-04",
            })
        with self.le(a(s1 + timedelta(days=8), "10:30")):
            self.appel(cdm, "post", f"dossiers/passations/{passation['id']}/prendre-en-charge/")
            self.statut(d, cdm, a(s1 + timedelta(days=8), "10:35"), "CONCEPTION")
            self.appel(cdm, "put", f"prestations/{prestations['packaging']}/modifier/", {"statut": "EN_COURS"})
        t0 = a(s1 + timedelta(days=8), "10:40")
        self.message(d, cdm, t0, f"@{g.get_full_name()} on lance le packaging Jus Baobab. Brief dans les documents, BAT pour le 4/11.")
        self.message(d, cdm, t0 + timedelta(minutes=12), f"{g.first_name} part sur 3 pistes de couleurs autour du fruit.")
        self.message(d, rcc, t0 + timedelta(minutes=30), "La cliente préfère des couleurs chaudes, pas de vert foncé.")
        with self.le(a(s1 + timedelta(days=13), "16:10")):
            bat = self.appel(cdm, "post", f"dossiers/{d}/documents/", {
                "nom": "BAT affiche Jus Baobab v2", "categorie": "VISUEL",
                "fichier": document_exemple("bat-jus-baobab-v2.pdf"),
            }, multipart=True)
            demande_bat = self.appel(cdm, "post", f"dossiers/{d}/demander-validation/", {
                "valideur": rcc.id, "document": bat["id"], "libelle": "BAT affiche v2 — à faire valider par le client",
                "prestation": prestations["packaging"], "echeance": "2026-11-04",
            })
        self.message(d, cdm, a(s1 + timedelta(days=13), "16:12"), f"BAT v2 de {g.first_name} déposé, couleurs chaudes comme demandé.")
        with self.le(a(s1 + timedelta(days=15), "11:00")):
            self.appel(rcc, "post", f"dossiers/{d}/interactions/creer/", {
                "type": "RENCONTRE", "objet": "Présentation du BAT", "resume": "BAT v2 présenté à Mme Hamani.",
                "resultat": "Validé avec une correction : logo 10 % plus grand.",
            })
            self.appel(rcc, "post", f"dossiers/demandes-validation/{demande_bat['id']}/repondre/", {
                "statut": "APPROUVEE", "commentaire": "Validé par la cliente — logo 10 % plus grand.",
            })
            self.appel(cdm, "put", f"prestations/{prestations['packaging']}/modifier/", {"statut": "TERMINEE"})
        self.etape("Passation au Marketing, conception dans l'atelier, BAT validé par la cliente")

        # Passation à la Production pour l'impression
        with self.le(a(s1 + timedelta(days=16), "08:30")):
            passation = self.appel(cdm, "post", f"dossiers/{d}/transmettre/", {
                "division_destination": self.div_prod.id, "destinataire": vip.id,
                "consigne": "Fichiers HD prêts : 2 000 affiches A2 couché 170 g et 20 kakémonos 85×200.", "echeance": "2026-11-20",
            })
        with self.le(a(s1 + timedelta(days=16), "09:15")):
            self.appel(vip, "post", f"dossiers/passations/{passation['id']}/prendre-en-charge/")
            self.statut(d, vip, a(s1 + timedelta(days=16), "09:20"), "PRODUCTION")
            self.appel(vip, "put", f"prestations/{prestations['impression']}/modifier/", {"statut": "EN_COURS"})
        with self.le(a(s1 + timedelta(days=17), "15:40")):
            alerte = self.appel(vip, "post", f"dossiers/{d}/atelier/alertes/", {
                "titre": "Rupture de papier couché 170 g", "gravite": "AVERTISSEMENT",
                "description": "Le fournisseur annonce 5 jours de délai. Risque sur l'échéance du 20/11.",
            })
        self.message(d, vip, a(s1 + timedelta(days=17), "15:42"), "Je propose du 150 g en attendant, même rendu. On valide ?")
        self.message(d, rcc, a(s1 + timedelta(days=17), "16:05"), "Cliente d'accord pour le 150 g.")
        with self.le(a(s1 + timedelta(days=17), "16:10")):
            self.appel(vip, "post", f"atelier/alertes/{alerte['id']}/prendre-en-charge/")
        with self.le(a(s1 + timedelta(days=18), "09:00")):
            self.appel(vip, "post", f"atelier/alertes/{alerte['id']}/resoudre/")
        with self.le(a(s1 + timedelta(days=29), "17:00")):
            self.appel(vip, "post", f"dossiers/{d}/suivi/", {
                "prestation": prestations["impression"],
                "compte_rendu": "2 000 affiches et 20 kakémonos imprimés, contrôle qualité OK.",
            })
            self.appel(vip, "put", f"prestations/{prestations['impression']}/modifier/", {"statut": "TERMINEE"})
        self.etape("Passation à la Production, alerte papier signalée puis résolue, impression terminée")

        # Spot vidéo et community management, en parallèle
        with self.le(a(s1 + timedelta(days=18), "10:00")):
            self.appel(cdm, "put", f"prestations/{prestations['spot']}/modifier/", {"statut": "EN_COURS"})
            self.appel(cdn, "put", f"prestations/{prestations['cm']}/modifier/", {"statut": "EN_COURS"})
            tache = self.appel(rcc, "post", f"dossiers/{d}/taches/creer/", {
                "titre": "Faire valider le script du spot par la cliente", "responsable": rcc.id,
                "echeance": "2026-11-12", "priorite": "HAUTE",
            })
        self.message(d, cdm, a(s1 + timedelta(days=24), "18:20"), f"Tournage terminé à l'usine avec {self.spi.first_name}, montage en cours 🎬")
        with self.le(a(s1 + timedelta(days=23), "12:00")):
            self.appel(rcc, "put", f"taches/{tache['id']}/modifier/", {"statut": "TERMINEE"})
        with self.le(a(s1 + timedelta(days=34), "11:00")):
            self.appel(cdm, "put", f"prestations/{prestations['spot']}/modifier/", {"statut": "TERMINEE"})
            self.statut(d, cdm, a(s1 + timedelta(days=34), "11:05"), "EN_COURS_DE_LIVRAISON")
        self.etape("Spot vidéo tourné et livré, community management démarré")

        # Soirée de lancement le 3 décembre
        soiree = date(2026, 12, 3)
        with self.le(a(s1 + timedelta(days=30), "10:00")):
            self.appel(vip, "post", "evenements/creer/", {
                "titre": "Soirée de lancement Jus Baobab", "type": "EVENEMENT", "date": str(soiree),
                "heure_debut": "18:30", "heure_fin": "22:30", "lieu": "Hôtel Les Rôniers, Niamey",
                "contact": contact.id, "dossier": d, "participants": [rcc.id, cdm.id, self.spi.id, dg.id],
                "description": "200 invités, projection du spot, dégustation.",
            })
        self.message(d, self.dg, a(soiree, "23:10"), "Très belle soirée, bravo à toute l'équipe ! 👏", annonce=True)
        with self.le(a(soiree + timedelta(days=1), "09:30")):
            self.appel(vip, "put", f"prestations/{prestations['soiree']}/modifier/", {"statut": "TERMINEE"})
            self.statut(d, rcc, a(soiree + timedelta(days=1), "09:35"), "UNE_PARTIE_LIVREE",
                        prochaine_action="Facturer — community management en cours jusqu'à fin février")
            self.appel(rcc, "post", f"dossiers/{d}/interactions/creer/", {
                "type": "APPEL", "objet": "Retour sur la soirée", "resume": "Mme Hamani très satisfaite, 3 articles de presse.",
                "resultat": "Souhaite renouveler pour la gamme farines en 2027.", "prochaine_action": "Proposer la campagne farines",
                "date_relance": "2027-01-15",
            })
        with self.le(a(soiree + timedelta(days=1), "15:00")):
            facture = self.appel(rcc, "post", f"dossiers/{d}/documents/", {  # établie par la comptabilité
                "nom": "Facture F-2026-118 Sahel Agro", "categorie": "FACTURE",
                "fichier": document_exemple("facture-F-2026-118.pdf"),
            }, multipart=True)
            self.statut(d, rcc, a(soiree + timedelta(days=1), "15:05"), "EN_ATTENTE_FACTURE")
        self.etape(f"Soirée de lancement le {soiree:%d/%m}, facture {facture['nom']} déposée")

        # Clôture du dossier (paiement reçu) et archivage
        with self.le(a(soiree + timedelta(days=1), "17:30")):
            self.appel(cdn, "put", f"prestations/{prestations['cm']}/modifier/", {"statut": "TERMINEE"})
            self.statut(d, rcc, a(soiree + timedelta(days=1), "17:32"), "TERMINE", prochaine_action="")
            self.appel(rcc, "post", f"dossiers/{d}/suivi/", {"compte_rendu": "Paiement reçu (virement). Dossier clôturé."})
        self.dossier_histoire = d
        self.etape(f"Paiement reçu, dossier {dossier['reference']} terminé")

    # ————— 2. Portefeuille —————

    CLIENTS = [
        # (organisation, nature, secteur, commercial, interlocuteur, fonction)
        ("Banque Sahélienne de Commerce", "GRANDE_ENTREPRISE", "Banque / Finance", "rcc", "Hassane Boubacar", "Directeur communication"),
        ("Ténéré Transport", "PME", "Transport / Logistique", "rcb", "Zeinabou Ali", "Gérante"),
        ("Clinique Espoir", "PME", "Santé / Pharmaceutique", "rcb", "Dr Oumarou Kané", "Directeur"),
        ("Assurances Kandadji", "GRANDE_ENTREPRISE", "Assurance", "rcc", "Fatouma Issoufou", "Responsable marketing"),
        ("Hôtel Les Rôniers", "PME", "Hôtellerie / Restauration", "rcb", "Moussa Adamou", "Directeur général"),
        ("Office du Tourisme de l'Aïr", "INSTITUTION", "Tourisme", "ris", "Aïchatou Mahamadou", "Chargée de communication"),
        ("Agence Nationale pour l'Emploi des Jeunes", "INSTITUTION", "Administration publique", "ris", "Issa Garba", "Secrétaire général"),
        ("ONG Terre Verte Sahel", "INSTITUTION", "ONG / Organisation internationale", "ris", "Clarisse Dupont", "Coordinatrice"),
        ("Groupe Scolaire Les Lauréats", "PME", "Éducation / Formation", "rcb", "Halima Souley", "Fondatrice"),
        ("Pharmacie du Liptako", "PME", "Santé / Pharmaceutique", "rcb", "Salissou Abdou", "Pharmacien titulaire"),
        ("Sahel Énergie Solaire", "GRANDE_ENTREPRISE", "Énergie", "rcc", "Kader Yacouba", "Directeur commercial"),
        ("Ciments du Niger Ouest", "GRANDE_ENTREPRISE", "BTP / Construction", "rcc", "Mahamane Sani", "DRH"),
        ("Fondation Gaya pour l'Enfance", "INSTITUTION", "Association", "ris", "Ramatou Hamidou", "Directrice exécutive"),
        ("Programme d'Appui à l'Élevage (PAE)", "INSTITUTION", "Agriculture / Élevage", "ris", "Jean-Marc Leroy", "Chef de projet"),
        ("Boulangerie Le Fournil", "PME", "Commerce de détail", "rcb", "Ali Maïga", "Gérant"),
        ("Niger Mobile Money", "GRANDE_ENTREPRISE", "Technologie / Numérique", "rcc", "Safiatou Diallo", "Head of marketing"),
        ("Mairie de l'arrondissement Niamey V", "INSTITUTION", "Administration publique", "ris", "Boureima Hama", "Chargé de communication"),
        ("Restaurant Le Baobab", "PME", "Hôtellerie / Restauration", "rcb", "Nafissa Ibrahim", "Propriétaire"),
        ("Société Minière du Tafidet", "GRANDE_ENTREPRISE", "Mines / Hydrocarbures", "rcc", "Paul Ouédraogo", "Directeur RSE"),
        ("Université Privée de Niamey", "PME", "Éducation / Formation", "rcb", "Pr Amadou Tidjani", "Recteur"),
        ("Festival des Arts du Fleuve", "INSTITUTION", "Culture / Événementiel", "ris", "Aminatou Kountché", "Directrice du festival"),
        ("Coopérative Oignon de Galmi", "PME", "Agroalimentaire", "rcb", "Harouna Abdou", "Président"),
    ]

    PROSPECTS = [
        ("Auto-École La Réussite", "PME", "Automobile", "rcb", "Idrissa Moumouni", "Gérant"),
        ("Laiterie du Fleuve", "PME", "Agroalimentaire", "rcb", "Balkissa Harouna", "Directrice"),
        ("Compagnie Aérienne Sahel Wings", "GRANDE_ENTREPRISE", "Transport / Logistique", "rcc", "Omar Touré", "Directeur commercial"),
        ("Centre Hospitalier Régional de Dosso", "INSTITUTION", "Santé / Pharmaceutique", "ris", "Dr Hadiza Bako", "Directrice"),
        ("Salon Beauté Zinder", "PME", "Beauté / Cosmétique", "rcb", "Rakia Sani", "Gérante"),
        ("Projet Eau Pour Tous", "INSTITUTION", "Eau / Assainissement", "ris", "Marc Kaboré", "Chef de mission"),
    ]

    # (titre, [(catégorie, montant)])
    BESOINS = [
        ("Refonte du site internet", [(PrestationCategorie.DEVELOPPEMENT_WEB, 42_000_000), (PrestationCategorie.CONCEPTION_GRAPHIQUE, 9_000_000)]),
        ("Campagne d'affichage nationale", [(PrestationCategorie.CONCEPTION_GRAPHIQUE, 14_000_000), (PrestationCategorie.IMPRESSION, 68_000_000)]),
        ("Community management annuel", [(PrestationCategorie.COMMUNITY_MANAGEMENT, 54_000_000)]),
        ("Spot radio et TV", [(PrestationCategorie.PRODUCTION_AUDIOVISUELLE, 48_000_000)]),
        ("Rapport annuel et supports imprimés", [(PrestationCategorie.CONCEPTION_GRAPHIQUE, 18_000_000), (PrestationCategorie.IMPRESSION, 27_000_000)]),
        ("Organisation de la journée portes ouvertes", [(PrestationCategorie.EVENEMENTIEL, 52_000_000), (PrestationCategorie.RELATIONS_PRESSE, 10_000_000)]),
        ("Campagne publicitaire réseaux sociaux", [(PrestationCategorie.MARKETING_DIGITAL, 28_000_000), (PrestationCategorie.CONCEPTION_GRAPHIQUE, 7_000_000)]),
        ("Identité visuelle et charte graphique", [(PrestationCategorie.CONCEPTION_GRAPHIQUE, 22_000_000)]),
        ("Habillage du stand au salon", [(PrestationCategorie.IMPRESSION, 33_000_000), (PrestationCategorie.EVENEMENTIEL, 19_000_000)]),
        ("Conférence de presse et dossier de presse", [(PrestationCategorie.RELATIONS_PRESSE, 14_000_000), (PrestationCategorie.PRODUCTION_AUDIOVISUELLE, 9_000_000)]),
        ("Application mobile de fidélité", [(PrestationCategorie.DEVELOPPEMENT_WEB, 84_000_000)]),
        ("Kakémonos et signalétique", [(PrestationCategorie.IMPRESSION, 16_000_000)]),
        ("Film institutionnel", [(PrestationCategorie.PRODUCTION_AUDIOVISUELLE, 72_000_000)]),
        ("Gala de fin d'année", [(PrestationCategorie.EVENEMENTIEL, 93_000_000), (PrestationCategorie.IMPRESSION, 10_000_000)]),
    ]

    ETAPES_EN_COURS = [
        DossierStatut.PRIS_EN_CHARGE, DossierStatut.EN_COURS_DE_COMMENCEMENT, DossierStatut.CONCEPTION,
        DossierStatut.CONCEPTION_NUMERIQUE, DossierStatut.ATTENTE_DE_VALIDATION, DossierStatut.PRODUCTION,
        DossierStatut.EN_COURS_DE_FINITION, DossierStatut.EN_COURS_DE_LIVRAISON, DossierStatut.STANDBY,
    ]

    def creer_contact(self, org, nature, secteur, com, nom, fonction, statut, quand):
        commercial = getattr(self, com)
        prenom, _, reste = nom.partition(" ")
        slug = "".join(ch for ch in org.lower() if ch.isalnum())[:18]
        with self.le(quand):
            c = Contact.objects.create(
                type=nature, statut=statut, organisation=org, secteur=secteur, telephone=f"+227 {self.alea.choice(['90', '91', '96', '97', '20'])} "
                f"{self.alea.randint(10, 99)} {self.alea.randint(10, 99)} {self.alea.randint(10, 99)}",
                email=f"contact@{slug}.ne", ville=self.alea.choice(["Niamey", "Niamey", "Niamey", "Maradi", "Zinder", "Agadez", "Dosso"]),
                source=self.alea.choice(["PROSPECTION", "RECOMMANDATION", "RESEAU_PROFESSIONNEL", "RESEAUX_SOCIAUX"]),
                commercial_responsable=commercial, division=self.div_vente, cree_par=commercial,
            )
            Personne.objects.create(contact=c, prenom=prenom, nom=reste, fonction=fonction, principal=True,
                                    telephone=c.telephone, email=f"{prenom.lower().replace('.', '')}@{slug}.ne")
        return c

    def portefeuille(self):
        debut = date(2025, 1, 6)
        clients = []
        for i, (org, nature, secteur, com, nom, fonction) in enumerate(self.CLIENTS):
            quand = a(debut + timedelta(days=i * 9), "10:00")
            clients.append(self.creer_contact(org, nature, secteur, com, nom, fonction, ContactStatut.CLIENT, quand))
        for i, (org, nature, secteur, com, nom, fonction) in enumerate(self.PROSPECTS):
            self.creer_contact(org, nature, secteur, com, nom, fonction, ContactStatut.PROSPECT,
                               a(self.aujourdhui - timedelta(days=40 - i * 6), "11:00"))

        # ~60 dossiers étalés de janvier 2025 à aujourd'hui
        jours_total = (self.aujourdhui - date(2025, 1, 10)).days
        nb = 0
        for k in range(62):
            jour = date(2025, 1, 10) + timedelta(days=int(jours_total * (k + self.alea.random() * 0.8) / 62))
            if jour > self.aujourdhui - timedelta(days=1):
                jour = self.aujourdhui - timedelta(days=self.alea.randint(1, 6))
            contact = self.alea.choice(clients)
            titre, lignes = self.alea.choice(self.BESOINS)
            age = (self.aujourdhui - jour).days
            if age > 150:
                statut = self.alea.choices([DossierStatut.TERMINE, DossierStatut.EN_ATTENTE_FACTURE, DossierStatut.ANNULEE], [78, 10, 12])[0]
            elif age > 50:
                statut = self.alea.choices(
                    [DossierStatut.TERMINE, DossierStatut.EN_ATTENTE_FACTURE, DossierStatut.UNE_PARTIE_LIVREE, DossierStatut.PRODUCTION,
                     DossierStatut.EN_COURS_DE_LIVRAISON, DossierStatut.STANDBY, DossierStatut.ANNULEE], [28, 18, 14, 14, 12, 6, 8])[0]
            else:
                statut = self.alea.choice(self.ETAPES_EN_COURS)
            self.creer_dossier(contact, titre, lignes, statut, a(jour, f"{self.alea.randint(8, 16)}:{self.alea.choice(['05', '20', '40'])}"))
            nb += 1
        self.etape(f"{len(clients)} clients et {len(self.PROSPECTS)} prospects répartis sur RIS / RCC / RCB, {nb} dossiers de 2025 à aujourd'hui")

    def creer_dossier(self, contact, titre, lignes, statut, quand):
        commercial = contact.commercial_responsable
        clos = statut in (DossierStatut.TERMINE, DossierStatut.ANNULEE, DossierStatut.EN_ATTENTE_FACTURE)
        en_prod = statut in (DossierStatut.PRODUCTION, DossierStatut.EN_COURS_DE_FINITION, DossierStatut.EN_COURS_DE_LIVRAISON)
        variation = Decimal(self.alea.choice([0.8, 0.9, 1, 1, 1.1, 1.25]))
        with self.le(quand):
            dossier = Dossier.objects.create(
                reference=f"DOS-{quand.year}-{Dossier.objects.filter(created_at__year=quand.year).count() + 1:03d}",
                contact=contact, categorie="CLIENT", titre=titre, statut=statut,
                priorite=self.alea.choice(["NORMALE", "NORMALE", "HAUTE", "URGENTE", "BASSE"]),
                description_besoin=f"{titre} pour {contact.organisation}.",
                date_limite=(quand + timedelta(days=self.alea.randint(20, 60))).date(),
                responsable=commercial, division=self.div_vente, commercial_proprietaire=commercial, cree_par=commercial,
                prochaine_action="" if clos else self.alea.choice(["Relancer le client", "Faire valider le BAT", "Livrer", "Envoyer la proforma"]),
                archived=statut == DossierStatut.TERMINE and (self.aujourdhui - quand.date()).days > 200,
            )
            DossierHistorique.objects.create(dossier=dossier, type=HistoriqueType.CREATION, auteur=commercial,
                                             description=f"Dossier créé par {commercial.get_full_name()}.")
            Interaction.objects.create(contact=contact, dossier=dossier, type=self.alea.choice(["RENCONTRE", "APPEL", "EMAIL"]),
                                       auteur=commercial, objet="Expression du besoin", resume=f"Besoin : {titre.lower()}.",
                                       resultat="Proforma demandée.")
            for cat, montant in lignes:
                div, gens = self.metiers[cat]
                Prestation.objects.create(
                    dossier=dossier, nom=titre if len(lignes) == 1 else f"{PrestationCategorie(cat).label} — {titre.lower()}",
                    categorie=cat, division=div, collaborateur=self.alea.choice(gens),
                    montant=(Decimal(montant) * variation).quantize(Decimal("1000")),
                    statut=PrestationStatut.TERMINEE if clos else (PrestationStatut.EN_COURS if en_prod else PrestationStatut.A_FAIRE),
                    echeance=dossier.date_limite,
                )
        if en_prod:
            cat = lignes[0][0]
            div, gens = self.metiers[cat]
            Dossier.objects.filter(pk=dossier.pk).update(division=div, responsable=gens[0])
        if statut != DossierStatut.PRIS_EN_CHARGE:
            passage = min(quand + timedelta(days=self.alea.randint(2, 15)), a(self.aujourdhui, "08:00"))
            with self.le(passage):
                DossierHistorique.objects.create(dossier=dossier, type=HistoriqueType.MODIFICATION, auteur=commercial,
                                                 description=f"Statut passé à « {DossierStatut(statut).label} ».")
            if statut in (DossierStatut.TERMINE, DossierStatut.EN_ATTENTE_FACTURE):
                # Le CA compte au mois où le dossier est devenu réalisé.
                Dossier.objects.filter(pk=dossier.pk).update(realise_le=passage.date())
        return dossier

    # ————— Plannings et rapports des commerciaux —————

    def plannings_et_rapports(self):
        semaine_courante = lundi(self.aujourdhui)
        semaines = [semaine_courante - timedelta(days=7 * k) for k in range(5, 0, -1)]
        cibles = [c for c in Contact.objects.filter(statut=ContactStatut.PROSPECT)]
        for com in self.commerciaux:
            for s in semaines + [semaine_courante + timedelta(days=7)]:
                passe = s < semaine_courante
                with self.le(a(s - timedelta(days=3), "15:30")):
                    p = self.appel(com, "get", f"plannings/{s}/")
                    if p["activites"]:
                        continue
                    mes_cibles = [c for c in cibles if c.commercial_responsable_id == com.id] or cibles
                    activites = [
                        {"jour": 0, "creneau": "MATIN", "type": "PROSPECTION", "contact": self.alea.choice(mes_cibles).id},
                        {"jour": 1, "creneau": "MATIN", "type": "VISITE_CLIENT", "cible": "Clients du portefeuille"},
                        {"jour": 2, "creneau": "APRES_MIDI", "type": "SUIVI_CLIENTS", "cible": "Relances proformas"},
                        {"jour": 3, "creneau": "MATIN", "type": "PROSPECTION", "cible": self.alea.choice(["Marché de Katako", "Zone industrielle", "Plateau", "Quartier des ambassades"])},
                        {"jour": 4, "creneau": "APRES_MIDI", "type": "RAPPORT_PLANNING", "cible": "Rapport de la semaine"},
                    ]
                    p = self.appel(com, "put", f"plannings/{p['id']}/activites/", activites)
                    self.appel(com, "post", f"plannings/{p['id']}/soumettre/")
                if passe or s == semaine_courante + timedelta(days=7) and com != self.rcb:
                    with self.le(a(s - timedelta(days=3), "17:45")):
                        self.appel(self.cdv, "post", f"plannings/{p['id']}/valider/")
                if passe:
                    for act in p["activites"][:4]:
                        with self.le(a(s + timedelta(days=act["jour"]), "17:00")):
                            self.appel(com, "put", f"activites-planning/{act['id']}/realiser/", {
                                "realisee": self.alea.random() > 0.15,
                                "compte_rendu": self.alea.choice(["Bon accueil, proforma demandée.", "Interlocuteur absent, à relancer.",
                                                                   "Besoin identifié pour le premier trimestre.", "Client satisfait, pas de besoin immédiat."]),
                            })


        # Rapports générés automatiquement chaque vendredi (et en fin de mois),
        # puis complétés par les observations du commercial.
        jours = [s + timedelta(days=4) for s in semaines]
        for fin_mois in (date(2026, 10, 31), date(2026, 11, 30)):
            if fin_mois < self.aujourdhui:
                jours.append(fin_mois)
        for jour in sorted(jours):
            with self.le(a(jour, "18:00")):
                for r in generer_rapports_dus(aujourdhui=jour, notifier=False, depuis_arrivee=False):
                    if r.commercial not in self.commerciaux or r.type != "HEBDOMADAIRE":
                        continue
                    self.appel(r.commercial, "put", f"rapports/{r.id}/modifier/", {
                        "observations_generales": self.alea.choice([
                            "Semaine dense, bonnes perspectives sur les grands comptes.",
                            "Plusieurs proformas en attente de retour, relances prévues.",
                            "Marché calme, effort de prospection renforcé sur les PME.",
                        ]),
                    })
        self.etape("Plannings des 6 dernières semaines (validés, activités réalisées) et rapports générés chaque vendredi / fin de mois")
        self.objectifs()

    # ————— Objectifs de CA —————

    def objectifs(self):
        """La DG fixe l'objectif des 3 derniers mois et du mois en cours ; la
        CDV le répartit entre les portefeuilles."""
        from crm.views_objectifs import ca_par_commercial
        mois_liste, d = [], self.aujourdhui.replace(day=1)
        for _ in range(4):
            mois_liste.insert(0, (d.year, d.month))
            d = (d - timedelta(days=1)).replace(day=1)
        for annee, mois in mois_liste:
            ca = ca_par_commercial(annee, mois)
            debut = date(annee, mois, 1)
            with self.le(a(max(debut - timedelta(days=3), date(2025, 1, 1)), "10:00")):
                total_realise = sum((v["realise"] + v["potentiel"] for v in ca.values()), Decimal("0"))
                cible = max(int(total_realise * Decimal("1.15") / 500_000 + 1) * 500_000, 150_000_000)
                self.appel(self.dg, "put", "objectifs/fixer/", {"annee": annee, "mois": mois, "montant": cible})
            with self.le(a(max(debut - timedelta(days=2), date(2025, 1, 1)), "11:30")):
                poids = {"RIS": 40, "RCC": 35, "RCB": 25}
                self.appel(self.cdv, "put", "objectifs/repartir/", {"annee": annee, "mois": mois, "repartition": [
                    {"commercial": c.id, "montant": cible * poids.get(c.role, 30) // 100 // 100_000 * 100_000}
                    for c in self.commerciaux
                ]})
        self.etape("Objectifs de CA fixés par la DG et répartis par la CDV (4 derniers mois)")

    # ————— Agenda —————

    def agenda(self):
        s = lundi(self.aujourdhui) + timedelta(days=7)
        tous = [self.cdv, self.ascom, self.ris, self.rcc, self.rcb]
        evts = [
            (self.dg, "Comité de direction", "REUNION_INTERNE", s, "09:00", "10:30", "Salle de réunion", [self.cdv, self.cdm, self.cdn, self.vip]),
            (self.cdv, "Réunion commerciale hebdomadaire", "REUNION_INTERNE", s, "11:00", "12:00", "Salle de réunion", tous),
            (self.rcc, "Présentation campagne farines — Sahel Agro", "RDV_CLIENT", s + timedelta(days=1), "10:00", "11:00", "Sahel Agro", [self.cdm]),
            (self.ris, "Rendez-vous Centre Hospitalier de Dosso", "RDV_PROSPECT", s + timedelta(days=2), "09:30", "10:30", "Dosso", []),
            (self.rcb, "Visite Laiterie du Fleuve", "VISITE_COMMERCIALE", s + timedelta(days=2), "15:00", "16:00", "Route de Tillabéri", []),
            (self.cdm, "Shooting photo — Hôtel Les Rôniers", "SORTIE_PRO", s + timedelta(days=3), "08:00", "12:00", "Hôtel Les Rôniers", [self.graphiste, self.spi]),
            (self.cdn, "Formation Meta Ads", "FORMATION", s + timedelta(days=4), "14:00", "17:00", "Salle de formation", [self.rdw, self.dev]),
        ]
        for createur, titre, type_, jour, h1, h2, lieu, participants in evts:
            with self.le(a(self.aujourdhui - timedelta(days=1), "16:00")):
                self.appel(createur, "post", "evenements/creer/", {
                    "titre": titre, "type": type_, "date": str(jour), "heure_debut": h1, "heure_fin": h2, "lieu": lieu,
                    "participants": [p.id for p in participants],
                })
        self.etape(f"{len(evts)} rendez-vous et réunions la semaine prochaine")

    # ————— Ateliers vivants : messages, validations et alertes en cours —————

    def vie_des_ateliers(self):
        ouverts = list(
            Dossier.objects.filter(statut__in=[*self.ETAPES_EN_COURS, DossierStatut.UNE_PARTIE_LIVREE], archived=False)
            .exclude(titre__icontains="Baobab").select_related("commercial_proprietaire").order_by("-created_at")[:8]
        )
        if not ouverts:
            return
        hier = self.aujourdhui - timedelta(days=1)
        phrases = [
            "Le client a validé la proforma ce matin ✅", "On peut avoir les fichiers sources ?", "BAT envoyé, j'attends le retour.",
            "Livraison prévue jeudi après-midi.", "Attention, le client veut avancer la date de 2 jours.", "C'est noté, je m'en occupe.",
            "Photos du montage du stand en pièce jointe demain.", "Merci à tous 🙏",
        ]
        for i, d in enumerate(ouverts):
            com = d.commercial_proprietaire
            prod = Prestation.objects.filter(dossier=d).first()
            chef = {self.div_marketing.id: self.cdm, self.div_num.id: self.cdn, self.div_prod.id: self.vip}.get(prod.division_id if prod else None, self.cdm)
            auteurs = [com, chef]
            for j in range(self.alea.randint(2, 5)):
                self.message(d.id, auteurs[j % len(auteurs)], a(hier, f"{9 + j}:{10 + i * 5}"), self.alea.choice(phrases))

        # Une validation en attente pour la DG (devis > 5 M), une pour un commercial
        gros = next((d for d in ouverts if sum(p.montant for p in d.prestations.all()) > 5_000_000), ouverts[0])
        with self.le(a(self.aujourdhui, "09:15")):
            doc = self.appel(gros.commercial_proprietaire, "post", f"dossiers/{gros.id}/documents/", {
                "nom": f"Devis {gros.reference}", "categorie": "DEVIS",
                "fichier": document_exemple(f"devis-{gros.reference}.pdf"),
            }, multipart=True)
            self.appel(gros.commercial_proprietaire, "post", f"dossiers/{gros.id}/demander-validation/", {
                "valideur": self.dg.id, "document": doc["id"], "libelle": "Devis supérieur à 5 M FCFA",
                "echeance": str(self.aujourdhui + timedelta(days=2)),
            })
        # BAT : déposé par le Marketing sur un dossier où il a une prestation
        autre = next((x for x in ouverts if x != gros and x.prestations.filter(division=self.div_marketing).exists()),
                     ouverts[1] if len(ouverts) > 1 else ouverts[0])
        auteur_bat = self.cdm if autre.prestations.filter(division=self.div_marketing).exists() else autre.commercial_proprietaire
        with self.le(a(self.aujourdhui, "10:40")):
            bat = self.appel(auteur_bat, "post", f"dossiers/{autre.id}/documents/", {
                "nom": f"BAT {autre.titre}", "categorie": "VISUEL",
                "fichier": document_exemple(f"bat-{autre.reference}.pdf"),
            }, multipart=True)
            self.appel(auteur_bat, "post", f"dossiers/{autre.id}/demander-validation/", {
                "valideur": autre.commercial_proprietaire_id, "document": bat["id"], "libelle": "BAT à faire valider par le client",
                "echeance": str(self.aujourdhui + timedelta(days=3)),
            })
        # Une passation en attente vers le Numérique, un problème critique ouvert
        with self.le(a(self.aujourdhui, "11:20")):
            a_transmettre = ouverts[2 % len(ouverts)]
            # Celui qui a la balle transmet ; sinon l'ASCOM, qui peut transmettre tout dossier
            passeur = a_transmettre.commercial_proprietaire if a_transmettre.responsable_id == a_transmettre.commercial_proprietaire_id else self.ascom
            self.appel(passeur, "post", f"dossiers/{a_transmettre.id}/transmettre/", {
                "division_destination": self.div_num.id, "consigne": "Mettre en ligne la campagne réseaux sociaux lundi.",
                "echeance": str(self.aujourdhui + timedelta(days=3)),
            })
            avec_impression = next((x for x in ouverts if x.prestations.filter(division=self.div_prod).exists()), None)
            auteur_alerte = self.vip if avec_impression else ouverts[3 % len(ouverts)].commercial_proprietaire
            self.appel(auteur_alerte, "post", f"dossiers/{(avec_impression or ouverts[3 % len(ouverts)]).id}/atelier/alertes/", {
                "titre": "Panne de la machine d'impression grand format", "gravite": "CRITIQUE",
                "description": "Technicien attendu demain matin. Les kakémonos ne pourront pas sortir avant mardi.",
            })
            for d in ouverts[:5]:
                Tache.objects.create(titre=self.alea.choice(["Relancer le client pour le BAT", "Envoyer la proforma signée",
                                                            "Récupérer le logo HD", "Confirmer la date de livraison"]),
                                     dossier=d, responsable=d.commercial_proprietaire, priorite=self.alea.choice(["NORMALE", "HAUTE"]),
                                     echeance=self.aujourdhui + timedelta(days=self.alea.randint(-2, 6)))
        # Lu par l'équipe jusqu'à hier, pour qu'il reste des non-lus intéressants
        with self.le(a(hier, "10:00")):  # lu_le est rempli automatiquement à « maintenant »
            for d in ouverts:
                LectureAtelier.objects.update_or_create(dossier=d, utilisateur=d.commercial_proprietaire)
        self.etape(f"Discussions dans {len(ouverts)} ateliers, 2 validations, 1 passation, 1 alerte critique et 5 tâches en cours")
