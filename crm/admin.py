from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from .models import Contact, Division, Interaction, Personne, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    model = User
    list_display = ("email", "first_name", "last_name", "role", "division", "is_staff")
    ordering = ("email",)
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Informations personnelles", {"fields": ("first_name", "last_name", "role", "division")}),
        ("Permissions", {"fields": ("is_active", "is_staff", "is_superuser")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("email", "password1", "password2", "first_name", "last_name", "role", "division")}),
    )
    search_fields = ("email", "first_name", "last_name")


@admin.register(Division)
class DivisionAdmin(admin.ModelAdmin):
    list_display = ("name",)


class PersonneInline(admin.TabularInline):
    model = Personne
    extra = 1


class InteractionInline(admin.TabularInline):
    model = Interaction
    extra = 0


@admin.register(Contact)
class ContactAdmin(admin.ModelAdmin):
    list_display = ("__str__", "type", "statut", "commercial_responsable", "division", "archived")
    list_filter = ("type", "statut", "division", "archived")
    search_fields = ("organisation", "nom_particulier", "email", "telephone")
    inlines = [PersonneInline, InteractionInline]


from .models import AppareilMobile, LigneRapport, ObjectifMensuel, ObjectifPortefeuille, Rapport  # noqa: E402


class LigneRapportInline(admin.TabularInline):
    model = LigneRapport
    extra = 0


@admin.register(Rapport)
class RapportAdmin(admin.ModelAdmin):
    list_display = ("commercial", "type", "periode_debut", "periode_fin", "genere_le")
    list_filter = ("type",)
    inlines = [LigneRapportInline]


@admin.register(AppareilMobile)
class AppareilMobileAdmin(admin.ModelAdmin):
    list_display = ("utilisateur", "plateforme", "actif", "derniere_utilisation")
    list_filter = ("actif", "plateforme")


class ObjectifPortefeuilleInline(admin.TabularInline):
    model = ObjectifPortefeuille
    extra = 0


@admin.register(ObjectifMensuel)
class ObjectifMensuelAdmin(admin.ModelAdmin):
    list_display = ("annee", "mois", "montant", "fixe_par", "updated_at")
    inlines = [ObjectifPortefeuilleInline]
