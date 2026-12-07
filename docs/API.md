# API `backend_v2` — Atelier en temps réel, visibilité, contacts, planning, CA

Document de travail du chantier back-end. Mis à jour à la fin de chaque
étape. Toutes les routes sont préfixées par `/api/v1/`.

## Étape 1 — Atelier en temps réel

### Modèles ajoutés (migration `0022_atelier_temps_reel`)

- `MessageAtelier` (dossier, auteur, texte, annonce, created_at)
- `PieceJointeAtelier` (message, fichier — stockage privé comme `DocumentDossier`)
- `ReactionMessage` (message, utilisateur, emoji — unique par trio)
- `LectureAtelier` (utilisateur, dossier, lu_le — une ligne par utilisateur/dossier)
- `AlerteAtelier` (dossier, titre, description, gravité, auteur, statut, responsable, created_at)

### Participants d'un atelier (`crm/permissions.py#atelier_participants`)

La DG, le créateur du dossier (dérivé de l'historique `CREATION` tant que
`Dossier.cree_par` n'existe pas — voir étape 2), le commercial propriétaire,
le responsable actuel, et les chefs des divisions ayant une prestation ou
une passation sur le dossier.

L'accès à l'atelier (REST et WebSocket) suit la règle de visibilité du
dossier (`peut_voir_atelier` = `peut_voir_dossier`, voir étape 2) — un ADMIN
voit tout sans être dans la liste des participants, qui ne sert qu'à
l'affichage/la notification.

### Endpoints REST

| Méthode | URL | Description |
|---|---|---|
| GET | `/ateliers/` | Ateliers visibles : `{dossier, non_lus, dernier_message, alerte}` par dossier |
| GET | `/dossiers/<id>/atelier/fil/?avant=&limite=` | Messages + historique mélangés, triés par date décroissante (pagination par curseur `avant`, défaut `limite=30`) |
| POST | `/dossiers/<id>/atelier/messages/` | Envoyer un message (`texte`, `fichiers[]` multipart, `annonce` bool) |
| POST | `/atelier/messages/<id>/reagir/` | Réagir (`emoji`) — réagir deux fois avec le même emoji retire la réaction |
| POST | `/dossiers/<id>/atelier/lu/` | Marquer l'atelier comme lu |
| POST | `/dossiers/<id>/atelier/alertes/` | Signaler une alerte (`titre`, `description`, `gravite`) |
| POST | `/atelier/alertes/<id>/prendre-en-charge/` | Statut → `PRISE_EN_CHARGE`, responsable = l'appelant |
| POST | `/atelier/alertes/<id>/resoudre/` | Statut → `RESOLUE` |

Tous ces endpoints renvoient **404** (pas 500) si le dossier/message/alerte
n'existe pas, et **403** si l'utilisateur n'est pas autorisé à voir
l'atelier de ce dossier.

### Diffusion temps réel (`crm/realtime.py`)

Chaque action ci-dessus pousse un événement sur le groupe WebSocket
`atelier_<dossier_id>` : nouveau message, réaction, alerte (création ou
changement de statut). Les vues **existantes** qui créent une entrée
`DossierHistorique` (changement de statut/priorité/catégorie, réaffectation,
note, suivi, passation, validation) appellent aussi
`diffuser_historique_dossier()` — le fil de l'atelier reste à jour sans
recharger la page même quand l'action vient d'ailleurs que de l'atelier
lui-même.

Notifications personnelles (groupe `user_<id>`, WebSocket
`ws/notifications/`) : passation reçue (chef de la division destinataire ou
destinataire nommé), passation renvoyée (auteur de la passation), validation
demandée (valideur désigné), réponse à une validation (demandeur), mention
`@Prénom Nom` dans un message d'atelier (participant mentionné), alerte
critique signalée (tous les participants sauf l'auteur).

### WebSocket

- `ws/atelier/<dossier_id>/?token=<access_token>` — rejoint le canal de
  l'atelier d'un dossier. Fermé avec le code `4401` si le token est absent/
  invalide, `4403` si l'utilisateur n'a pas accès à ce dossier.
- `ws/notifications/?token=<access_token>` — canal personnel de
  l'utilisateur connecté (même règle d'authentification).

Le token est le même JWT `access` que l'API REST — passé en paramètre de
requête, car un navigateur ne peut pas poser d'en-tête `Authorization` sur
une connexion WebSocket (voir `crm/ws_auth.py`).

### Lancement

**Développement** — rien de spécial : `channels` étant installé et
`ASGI_APPLICATION` configuré, `manage.py runserver` sert automatiquement le
HTTP et le WebSocket (channel layer `InMemoryChannelLayer`, un seul
processus, pas de Redis nécessaire) :

```bash
python manage.py runserver
```

**Production** — servir `config.asgi:application` avec un serveur ASGI
(Daphne, déjà dans `requirements.txt`, ou Uvicorn) **et** lancer Redis, dont
l'adresse est lue depuis la variable d'environnement `REDIS_URL` (défaut
`redis://127.0.0.1:6379/0`) :

```bash
export REDIS_URL=redis://<host>:6379/0
daphne -b 0.0.0.0 -p 8000 config.asgi:application
# ou : uvicorn config.asgi:application --host 0.0.0.0 --port 8000
```

`DEBUG=False` est ce qui bascule `CHANNEL_LAYERS` sur Redis (voir
`config/settings.py`) — sans ça, plusieurs processus/workers ne partagent
pas les mêmes canaux WebSocket (`InMemoryChannelLayer` est local à un seul
processus).

### Points à confirmer

- Qui peut marquer un message en « annonce » ? Actuellement : tout
  participant, sans restriction — à resserrer si la direction veut réserver
  ça à un rôle d'autorité.
- Les alertes `AVERTISSEMENT` ne déclenchent pas de notification
  personnelle (seule `CRITIQUE` le fait) — à confirmer si c'est le niveau
  de bruit souhaité.

## Étape 2 — Visibilité côté serveur

### Modèle (migration `0023_cree_par`)

`Dossier.cree_par` et `Contact.cree_par` (FK User, nullable) sont ajoutés.
Pour les dossiers déjà existants, `cree_par` est backfillé depuis l'auteur
de l'entrée d'historique `CREATION` (reste `null` s'il n'y en a aucune).
**Aucun backfill n'est possible pour les contacts existants** — il n'existe
pas d'historique de contact équivalent ; leur `cree_par` reste `null` et ne
se remplit qu'à partir des contacts créés après cette migration.

### Règles (`crm/permissions.py`)

| Qui | Dossiers | Contacts |
|---|---|---|
| DG, ADMIN, ADCH, CDV, ASCOM | Tout | Tout |
| Commercial (RIS, RCC, RCB) | Ceux qu'il a créés, ou dont il est propriétaire/responsable actuel | Ceux qui lui sont affectés (responsable), ou qu'il a créés |
| Chef de division (CDM, CDN, VIP) | Ceux où sa division a la balle, une prestation ou une passation | — *(voir note ci-dessous)* |
| N'importe qui | — | Voit toujours les contacts **qu'il a créés lui-même**, même si son rôle n'a par ailleurs pas accès aux contacts |

**Note** : l'énoncé ne donne pas de règle de visibilité des contacts pour
les chefs de division — seul le dernier point du tableau (créateur) leur
donne accès, typiquement au CDM pour les contacts qu'il enregistre
lui-même sans commercial (voir étape 3). C'est un point à confirmer : si
le CDM doit aussi voir les contacts affectés aux commerciaux de sa
division, il faut une règle supplémentaire.

Appliquée à : `lister_dossiers`, `detail_dossier`, `lister_contacts`,
`detail_contact`, et à toutes les actions qui lisent/modifient un dossier
ou un contact (modification, archivage, prestations, tâches, documents,
suivi, note, interactions) — chacune renvoie **403** si l'utilisateur n'a
pas accès au dossier/contact, **404** s'il n'existe pas. L'Atelier
(`peut_voir_atelier`) suit la même règle que `peut_voir_dossier` (voir
étape 1).

Les actions qui avaient déjà leur propre vérification plus stricte
(réaffectation, passation, demandes de validation — réservées à des
rôles précis) ne sont pas doublées : être autorisé par cette vérification
implique toujours de satisfaire la règle de visibilité générale.

### Endpoints modifiés

| Méthode | URL | Changement |
|---|---|---|
| GET | `/dossiers/` | Filtré par visibilité (plus de retour intégral) |
| GET | `/dossiers/<id>/` | 403 si non visible, 404 si inexistant |
| GET | `/contacts/` | Filtré par visibilité ; `?non_affectes=1` ne renvoie que les contacts sans commercial responsable |
| GET | `/contacts/<id>/` | 403 si non visible, 404 si inexistant |
| POST | `/dossiers/creer/` | Renseigne `cree_par` |
| POST | `/contacts/creer/` | Renseigne `cree_par` |

## Étape 3 — Contacts

**Pas de répartition automatique par portefeuille** — toute affectation est
manuelle, via l'un des deux endpoints suivants (jamais les deux pour le
même contact) :

| Méthode | URL | Description |
|---|---|---|
| POST | `/contacts/<id>/affecter/` | Affecte un contact **non encore affecté** (pas de commercial responsable) — réservé à la CDV et à l'ASCOM (+ DG/ADMIN). 400 si le contact est déjà affecté. |
| POST | `/contacts/<id>/reaffecter/` | Réaffecte un contact **déjà affecté** — réservé à la DG et à la CDV (ASCOM exclu : il répartit les non-affectés mais ne réaffecte jamais un contact déjà attribué). |
| GET | `/contacts/?non_affectes=1` | Contacts sans commercial responsable (créés sans affectation, ex. par le CDM) |

**Supprimés** : `ContactReassignRequest` (modèle, aucune donnée existante)
et ses trois endpoints (`demander-reaffectation`, `demandes-reaffectation`,
`demandes-reaffectation/<id>/repondre/`) — le flux de demande/approbation
ne correspond plus au fonctionnement voulu (affectation et réaffectation
sont désormais toutes les deux directes, juste réservées à des rôles
différents selon que le contact est déjà affecté ou non).

**Aucune suppression de contact** — confirmé qu'aucun endpoint de ce type
n'a jamais existé, rien à retirer.

**Relance** (`POST /interactions/creer/`) : si `date_relance` est fournie
et `creer_relance` n'est pas explicitement `false`/`0`, une `Tache` est
créée avec `contact` renseigné, `responsable` = le commercial du contact
(ou l'auteur de l'interaction si le contact n'est pas encore affecté), et
`echeance` = `date_relance`.

### Point à confirmer

Le filtre `?non_affectes=1` et l'endpoint `/affecter/` ne vérifient pas
que l'appelant appartient à une division en particulier — n'importe quelle
CDV/ASCOM peut affecter n'importe quel contact non affecté à n'importe quel
commercial, sans contrainte de division. À resserrer si une CDV ne doit
affecter que dans sa propre division.

## Étape 4 — Planning hebdomadaire de prospection

### Modèles (migration `0025_planning_hebdomadaire`)

- `Planning` (commercial, semaine — toujours un lundi, état `BROUILLON/SOUMIS/VALIDE/A_REVOIR`, soumis_le, commentaire_cdv) — une seule ligne par commercial et par semaine (`unique_together`).
- `ActivitePlanning` (planning, jour 0-4, créneau `MATIN/APRES_MIDI`, type `PROSPECTION/VISITE_CLIENT/SUIVI_CLIENTS/ADMINISTRATION/RAPPORT_PLANNING`, contact facultatif, cible texte libre, `realisee` tri-état null/true/false, compte_rendu).

### Endpoints

| Méthode | URL | Description |
|---|---|---|
| GET | `/plannings/<semaine>/?commercial=<id>` | Récupère (ou crée en brouillon) le planning de la semaine — `semaine` est n'importe quelle date ISO de la semaine visée, normalisée au lundi. Sans `commercial` : le sien. Avec : réservé à la CDV/DG/ADMIN. |
| PUT | `/plannings/<id>/activites/` | Remplace la liste complète des activités |
| POST | `/plannings/<id>/soumettre/` | Réservé au commercial propriétaire |
| POST | `/plannings/<id>/valider/` | Réservé à la CDV — crée un `Evenement` (`VISITE_COMMERCIALE`) pour chaque activité `VISITE_CLIENT` |
| POST | `/plannings/<id>/renvoyer/` | Réservé à la CDV, `commentaire` obligatoire |
| PUT | `/activites-planning/<id>/realiser/` | `realisee` + `compte_rendu` — crée une `Interaction` sur le contact lié si un compte-rendu est fourni |
| POST | `/activites-planning/<id>/creer-prospect/` | Crée un nouveau contact `PROSPECT` (commercial = celui du planning) et le rattache à l'activité |

Modifier les activités ou en réaliser une sur un planning déjà `VALIDE`
notifie la CDV (`evenement: "planning_modifie"`, WebSocket personnel —
voir étape 1).

### Commande `rappel_plannings`

```bash
python manage.py rappel_plannings
```

À lancer par cron le vendredi à 16h (`0 16 * * 5`). Calcule le lundi de la
semaine **suivante** ; pour chaque commercial (RIS/RCC/RCB actif) sans
planning `SOUMIS`/`VALIDE` pour cette semaine, crée une `Tache`
« Soumettre le planning de la semaine du JJ/MM/AAAA ». S'il y a au moins un
retardataire, crée aussi une `Tache` pour chaque CDV listant leurs noms.

### Points à confirmer

- « La CDV » est traitée comme un rôle (tous les utilisateurs `role=CDV`),
  pas une personne unique nommée — si plusieurs CDV existent, elles
  reçoivent chacune les notifications et la tâche de retard.
- Seules les activités de type `VISITE_CLIENT` génèrent un `Evenement` à la
  validation — à confirmer si `PROSPECTION_TERRAIN` doit aussi en créer un.

## Étape 5 — Chiffre d'affaires sur les prestations

Pas de module proforma/facture : le CA se lit directement sur les montants
des prestations enregistrées dans les dossiers.

- `DossierSerializer` renvoie désormais `montant_total` (somme des
  montants de ses prestations).
- `GET /ca/?debut=&fin=&commercial=` — CA potentiel/réalisé/perdu par
  commercial propriétaire et au total, avec le nombre de dossiers dans
  chaque catégorie. DG/ADMIN/CDV/ASCOM voient tout (filtrable par
  `commercial`) ; un commercial (RIS/RCC/RCB) ne voit que le sien ; les
  autres rôles reçoivent 403.

**Les deux règles métier sont isolées dans deux fonctions dédiées**
(`crm/views.py`), à modifier ici uniquement si la définition change :

```python
def categorie_ca(dossier):
    """ANNULEE -> perdu ; EN_ATTENTE_FACTURE/TERMINE -> réalisé ; sinon potentiel."""

def date_reference_ca(dossier):
    """Date de création du dossier — pas la date du dernier changement de statut."""
```

### Points à confirmer

1. **Statuts « réalisé »** : `EN_ATTENTE_FACTURE` et `TERMINE` comptent
   comme du CA réalisé (la facture n'étant pas encore payée pour le
   premier). Si seul `TERMINE` doit compter comme réellement encaissé,
   `categorie_ca` est la seule fonction à changer.
2. **Date de référence** : la date de **création** du dossier fait foi,
   pas la date à laquelle il devient réalisé/perdu — un dossier créé en
   janvier et terminé en juin compte sur janvier. Si c'est plutôt la date
   du dernier changement de statut qui doit faire foi, `date_reference_ca`
   est la seule fonction à changer (elle devrait alors lire la dernière
   entrée `DossierHistorique` de type `MODIFICATION` mentionnant le
   statut, ce qui n'est pas structuré aujourd'hui — un champ dédié serait
   plus fiable).
3. **Visibilité du CA** : restreint à DG/ADMIN/CDV/ASCOM (tout) et à
   chaque commercial (le sien) — non précisé dans l'énoncé, à confirmer.
