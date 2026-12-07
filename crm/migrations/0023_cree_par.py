# Ajoute Dossier.cree_par et Contact.cree_par (étape 2 du chantier
# back-end — visibilité serveur). Pour les dossiers déjà existants,
# `cree_par` est backfillé depuis l'auteur de l'historique CREATION ; aucune
# source équivalente n'existe pour les contacts (pas d'historique de
# contact), qui restent donc à null tant qu'ils ne sont pas recréés.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def backfill_cree_par_dossier(apps, schema_editor):
    Dossier = apps.get_model("crm", "Dossier")
    DossierHistorique = apps.get_model("crm", "DossierHistorique")
    for dossier in Dossier.objects.all():
        entree = DossierHistorique.objects.filter(dossier=dossier, type="CREATION").order_by("created_at").first()
        if entree and entree.auteur_id:
            dossier.cree_par_id = entree.auteur_id
            dossier.save(update_fields=["cree_par"])


class Migration(migrations.Migration):

    dependencies = [
        ('crm', '0022_atelier_temps_reel'),
    ]

    operations = [
        migrations.AddField(
            model_name='contact',
            name='cree_par',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='contacts_crees', to=settings.AUTH_USER_MODEL, verbose_name='créé par'),
        ),
        migrations.AddField(
            model_name='dossier',
            name='cree_par',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='dossiers_crees', to=settings.AUTH_USER_MODEL, verbose_name='créé par'),
        ),
        migrations.RunPython(backfill_cree_par_dossier, migrations.RunPython.noop),
    ]
