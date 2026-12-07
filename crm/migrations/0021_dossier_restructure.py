# Restructuration du modèle Dossier (ménage front_v2, étape 3) : un seul
# champ `statut` à 14 valeurs (fusion de l'ancien statut + statut_dossier),
# nouvelle `categorie` à 5 valeurs (remplace type + categorie métier),
# nouveaux champs (livrables_cles, commentaire, commercial_proprietaire),
# Tache rattachée au dossier ou au contact (jamais à une prestation),
# Prestation simplifiée à 3 états + collaborateur/montant, et remplacement
# de DossierTransferRequest par Passation (sans approbation) + nouveau
# modèle DemandeValidation.
#
# Opérations additives et CreateModel d'abord, puis la transformation de
# données (RunPython) tant que les anciennes colonnes existent encore,
# enfin la suppression des anciennes colonnes/modèles.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


OLD_STATUT_TO_NEW = {
    "NOUVEAU": "PRIS_EN_CHARGE",
    "EN_DISCUSSION": "EN_COURS_DE_COMMENCEMENT",
    "PROPOSITION_PREPARATION": "CONCEPTION",
    "PROPOSITION_ENVOYEE": "ATTENTE_DE_VALIDATION",
    "EN_NEGOCIATION": "EN_ATTENTE",
    "GAGNE": "EN_COURS_DE_COMMENCEMENT",
    "PERDU": "ANNULEE",
    "A_PREPARER": "CONCEPTION",
    "EN_PRODUCTION": "PRODUCTION",
    "EN_VALIDATION": "ATTENTE_DE_VALIDATION",
    "A_LIVRER": "EN_COURS_DE_LIVRAISON",
    "LIVRE": "EN_ATTENTE_FACTURE",
    "ACCORD_PRINCIPE": "EN_COURS_DE_COMMENCEMENT",
    "CONVENTION_PREPARATION": "CONCEPTION",
    "CONVENTION_ENVOYEE": "ATTENTE_DE_VALIDATION",
    "CONVENTION_SIGNEE": "EN_COURS_DE_COMMENCEMENT",
    "DEPLOIEMENT_PREPARATION": "CONCEPTION",
    "PART_EN_COURS": "PRODUCTION",
    "BILAN": "EN_COURS_DE_FINITION",
    "CLOTURE": "TERMINE",
}

CONTACT_STATUT_TO_CATEGORIE = {
    "PROSPECT": "PROSPECTION",
    "CLIENT": "CLIENT",
    "PARTENAIRE": "PARTENARIAT",
    "INACTIF": "AUTRE",
}

PASSATION_STATUT = {"EN_ATTENTE": "EN_ATTENTE", "APPROUVEE": "PRISE_EN_CHARGE", "REFUSEE": "RENVOYEE"}


def migrer_donnees(apps, schema_editor):
    Dossier = apps.get_model("crm", "Dossier")
    Tache = apps.get_model("crm", "Tache")
    Prestation = apps.get_model("crm", "Prestation")
    DossierTransferRequest = apps.get_model("crm", "DossierTransferRequest")
    Passation = apps.get_model("crm", "Passation")

    for d in Dossier.objects.select_related("contact").all():
        nouveau_statut = OLD_STATUT_TO_NEW.get(d.statut, "PRIS_EN_CHARGE")
        if nouveau_statut == "CONCEPTION" and d.categorie == "DIGITAL":
            nouveau_statut = "CONCEPTION_NUMERIQUE"

        if d.type == "PARTENARIAT":
            nouvelle_categorie = "PARTENARIAT"
        else:
            nouvelle_categorie = CONTACT_STATUT_TO_CATEGORIE.get(d.contact.statut, "AUTRE") if d.contact_id else "AUTRE"

        d.statut = nouveau_statut
        d.categorie = nouvelle_categorie
        d.commercial_proprietaire_id = d.contact.commercial_responsable_id if d.contact_id else None
        d.save(update_fields=["statut", "categorie", "commercial_proprietaire"])

    for t in Tache.objects.filter(prestation__isnull=False).select_related("prestation"):
        t.dossier_id = t.prestation.dossier_id
        t.save(update_fields=["dossier"])

    Prestation.objects.filter(statut="EN_VALIDATION").update(statut="EN_COURS")

    for r in DossierTransferRequest.objects.all():
        Passation.objects.create(
            dossier_id=r.dossier_id,
            division_origine_id=r.division_actuelle_id,
            division_destination_id=r.division_souhaitee_id,
            consigne=r.motif,
            motif_renvoi=r.motif if r.statut == "REFUSEE" else "",
            statut=PASSATION_STATUT.get(r.statut, "EN_ATTENTE"),
            auteur_id=r.auteur_id,
            created_at=r.created_at,
        )


class Migration(migrations.Migration):

    dependencies = [
        ('crm', '0020_dossierhistorique_prestation_and_more'),
    ]

    operations = [
        # --- additions (les anciennes colonnes existent encore) ---
        migrations.AddField(
            model_name='dossier',
            name='commentaire',
            field=models.TextField(blank=True, verbose_name='commentaire'),
        ),
        migrations.AddField(
            model_name='dossier',
            name='commercial_proprietaire',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='dossiers_proprietaire', to=settings.AUTH_USER_MODEL, verbose_name='commercial propriétaire'),
        ),
        migrations.AddField(
            model_name='dossier',
            name='livrables_cles',
            field=models.TextField(blank=True, verbose_name='livrables clés'),
        ),
        migrations.AddField(
            model_name='prestation',
            name='collaborateur',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='prestations_assignees', to=settings.AUTH_USER_MODEL, verbose_name='collaborateur'),
        ),
        migrations.AddField(
            model_name='prestation',
            name='montant',
            field=models.DecimalField(decimal_places=0, default=0, max_digits=14, verbose_name='montant'),
        ),
        migrations.AddField(
            model_name='tache',
            name='contact',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='taches', to='crm.contact', verbose_name='contact'),
        ),
        migrations.CreateModel(
            name='Passation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('consigne', models.TextField(verbose_name='consigne')),
                ('echeance', models.DateField(blank=True, null=True, verbose_name='échéance')),
                ('statut', models.CharField(choices=[('EN_ATTENTE', 'En attente'), ('PRISE_EN_CHARGE', 'Prise en charge'), ('RENVOYEE', 'Renvoyée')], default='EN_ATTENTE', max_length=20, verbose_name='statut')),
                ('motif_renvoi', models.TextField(blank=True, verbose_name='motif du renvoi')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='créé le')),
                ('auteur', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='auteur')),
                ('destinataire', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='destinataire')),
                ('division_destination', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='crm.division', verbose_name='division destinataire')),
                ('division_origine', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='crm.division', verbose_name="division d'origine")),
                ('dossier', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='passations', to='crm.dossier', verbose_name='dossier')),
            ],
            options={
                'verbose_name': 'passation de dossier',
                'ordering': ['-created_at'],
            },
        ),
        migrations.CreateModel(
            name='DemandeValidation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('libelle', models.CharField(blank=True, max_length=255, verbose_name='libellé')),
                ('echeance', models.DateField(blank=True, null=True, verbose_name='échéance')),
                ('statut', models.CharField(choices=[('EN_ATTENTE', 'En attente'), ('APPROUVEE', 'Approuvée'), ('REFUSEE', 'Refusée')], default='EN_ATTENTE', max_length=20, verbose_name='statut')),
                ('commentaire', models.TextField(blank=True, verbose_name='commentaire')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='créé le')),
                ('demandeur', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='demandeur')),
                ('document', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='crm.documentdossier', verbose_name='document')),
                ('dossier', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='demandes_validation', to='crm.dossier', verbose_name='dossier')),
                ('prestation', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='crm.prestation', verbose_name='prestation concernée')),
                ('valideur', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='valideur')),
            ],
            options={
                'verbose_name': 'demande de validation',
                'ordering': ['-created_at'],
            },
        ),

        # --- transformation des données existantes, avant suppression des anciennes colonnes ---
        migrations.RunPython(migrer_donnees, migrations.RunPython.noop),

        # --- suppression des anciennes colonnes / modèles ---
        migrations.RemoveField(
            model_name='partenariatdetail',
            name='dossier',
        ),
        migrations.RemoveField(
            model_name='dossier',
            name='blocage_raison',
        ),
        migrations.RemoveField(
            model_name='dossier',
            name='budget_potentiel',
        ),
        migrations.RemoveField(
            model_name='dossier',
            name='date_prochaine_action',
        ),
        migrations.RemoveField(
            model_name='dossier',
            name='statut_dossier',
        ),
        migrations.RemoveField(
            model_name='dossier',
            name='type',
        ),
        migrations.RemoveField(
            model_name='tache',
            name='prestation',
        ),
        migrations.AlterField(
            model_name='dossier',
            name='categorie',
            field=models.CharField(choices=[('CLIENT', 'Client'), ('PARTENARIAT', 'Partenariat'), ('INTERNE', 'Interne'), ('PROSPECTION', 'Prospection'), ('AUTRE', 'Autre')], default='AUTRE', max_length=20, verbose_name='catégorie'),
        ),
        migrations.AlterField(
            model_name='dossier',
            name='division',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='dossiers', to='crm.division', verbose_name='division actuelle'),
        ),
        migrations.AlterField(
            model_name='dossier',
            name='responsable',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='dossiers', to=settings.AUTH_USER_MODEL, verbose_name='responsable actuel'),
        ),
        migrations.AlterField(
            model_name='dossier',
            name='statut',
            field=models.CharField(choices=[('PRIS_EN_CHARGE', 'Dossier pris en charge'), ('EN_COURS_DE_COMMENCEMENT', 'En cours de commencement'), ('CONCEPTION', 'Conception'), ('CONCEPTION_NUMERIQUE', 'Conception numérique'), ('ATTENTE_DE_VALIDATION', 'Attente de validation'), ('EN_ATTENTE', 'En attente'), ('PRODUCTION', 'Production'), ('EN_COURS_DE_LIVRAISON', 'En cours de livraison'), ('UNE_PARTIE_LIVREE', 'Une partie livrée'), ('EN_ATTENTE_FACTURE', 'En attente facture'), ('EN_COURS_DE_FINITION', 'En cours de finition'), ('STANDBY', 'Standby'), ('TERMINE', 'Terminé'), ('ANNULEE', 'Annulée')], default='PRIS_EN_CHARGE', max_length=30, verbose_name='statut'),
        ),
        migrations.AlterField(
            model_name='dossierhistorique',
            name='type',
            field=models.CharField(choices=[('CREATION', 'Création'), ('MODIFICATION', 'Modification'), ('TRANSFERT', 'Transfert'), ('PASSATION', 'Passation'), ('VALIDATION', 'Validation'), ('NOTE', 'Note'), ('SUIVI', 'Suivi')], default='NOTE', max_length=20, verbose_name='type'),
        ),
        migrations.AlterField(
            model_name='prestation',
            name='statut',
            field=models.CharField(choices=[('A_FAIRE', 'À faire'), ('EN_COURS', 'En cours'), ('TERMINEE', 'Terminée')], default='A_FAIRE', max_length=20, verbose_name='statut'),
        ),
        migrations.DeleteModel(
            name='DossierTransferRequest',
        ),
        migrations.DeleteModel(
            name='PartenariatDetail',
        ),
    ]
