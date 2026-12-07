# Compte rendu — chantier back-end `backend_v2`

Mission : Atelier en temps réel, visibilité serveur, contacts, planning
hebdomadaire, chiffre d'affaires. Réalisée en 5 étapes, chacune vérifiée
par `python manage.py test crm` (58 tests, tous verts) avant de passer à la
suivante. Détail complet des endpoints dans `docs/API.md` — ce document
synthétise ce qui a changé, pourquoi, et ce qui reste à confirmer.

Travail effectué **sans dépôt Git** (aucun n'existe dans le projet, décision
prise avec vous en début de chantier) : traçabilité par ce document + des
sauvegardes manuelles de `db.sqlite3` avant chaque étape
(`db.sqlite3.bak-avant-etape{2,3,4}-*`, plus `db.sqlite3.bak-avant-backend-mission`
pris avant de commencer).

## Migrations

| # | Contenu |
|---|---|
| `0022_atelier_temps_reel` | Crée `MessageAtelier`, `PieceJointeAtelier`, `ReactionMessage`, `LectureAtelier`, `AlerteAtelier` — purement additive. |
| `0023_cree_par` | Ajoute `Dossier.cree_par` et `Contact.cree_par`. Backfill automatique de `Dossier.cree_par` depuis l'auteur de l'historique `CREATION` (les 3 dossiers de la base de dev ont été correctement retrouvés). **Aucun backfill possible pour `Contact.cree_par`** (pas d'historique de contact) — reste `null` pour les contacts déjà existants. |
| `0024_supprimer_demande_reaffectation_contact` | Supprime le modèle `ContactReassignRequest` (confirmé à 0 ligne avant suppression). |
| `0025_planning_hebdomadaire` | Crée `Planning` et `ActivitePlanning` — purement additive. |

Aucune migration n'a fait perdre de données ; chaque backfill a été vérifié
manuellement sur la base de dev avant de continuer.

## Endpoints ajoutés

Atelier (`/ateliers/`, `/dossiers/<id>/atelier/...`, `/atelier/...`),
affectation de contact (`/contacts/<id>/affecter/`), planning
(`/plannings/...`, `/activites-planning/...`), chiffre d'affaires (`/ca/`).
Liste complète avec méthode et description dans `docs/API.md`.

## Endpoints supprimés

`/contacts/demander-reaffectation/`, `/contacts/demandes-reaffectation/`,
`/contacts/demandes-reaffectation/<id>/repondre/` — le flux de demande/
approbation ne correspond plus au fonctionnement voulu (étape 3).

## Droits

Centralisés dans **`crm/permissions.py`** (nouveau fichier) :
`peut_voir_dossier`, `peut_voir_contact`, `peut_voir_atelier`,
`atelier_participants`, `voit_tout`. Appliqués à toutes les listes,
détails et actions touchées dans ce chantier (dossiers, contacts, atelier,
prestations, tâches, documents, interactions, planning, CA) — chacune
renvoie **403** si non autorisé, **404** si l'objet n'existe pas (plus de
500 sur un id inexistant, vérifié par des tests dédiés sur chaque
catégorie d'endpoint touchée).

Rappel du tableau de visibilité (détail en section « Étape 2 » de
`docs/API.md`) :

| Qui | Dossiers | Contacts |
|---|---|---|
| DG, ADMIN, ADCH, CDV, ASCOM | Tout | Tout |
| Commercial (RIS, RCC, RCB) | Créés par lui, ou dont il est propriétaire/responsable actuel | Affectés à lui, ou créés par lui |
| Chef de division (CDM, CDN, VIP) | Où sa division a la balle, une prestation ou une passation | Pas de règle propre — voit seulement ceux qu'il a créés (via la règle universelle « créateur ») |

## Temps réel

Django Channels (`channels` + `daphne`, `channels_redis` pour la
production). WebSocket authentifié par le même JWT que l'API REST, passé
en paramètre de requête (`?token=...`).

- **Développement** : rien à changer, `python manage.py runserver` sert
  HTTP et WebSocket (channel layer `InMemoryChannelLayer`).
- **Production** : servir `config.asgi:application` via Daphne ou
  Uvicorn, lancer Redis, et renseigner `REDIS_URL` dans l'environnement
  (bascule automatique sur `channels_redis` quand `DEBUG=False`). Détail
  et commandes exactes dans `docs/API.md`.

## Points à confirmer

1. **Atelier** — qui peut marquer un message en « annonce » (actuellement
   tout participant, sans restriction) ; les alertes `AVERTISSEMENT` ne
   notifient personne individuellement (seule `CRITIQUE` le fait) — est-ce
   le bon niveau de bruit ?
2. **Visibilité des contacts pour les chefs de division** — l'énoncé ne
   leur donne aucune règle propre (contrairement aux dossiers) ; ils ne
   voient donc que les contacts qu'ils ont eux-mêmes créés (via la règle
   universelle « créateur », ajoutée pour que le CDM retrouve les
   contacts qu'il enregistre). S'ils doivent voir plus large, une règle
   est à ajouter.
3. **`/contacts/<id>/affecter/`** — aucune contrainte de division : une
   CDV ou une ASCOM peut affecter n'importe quel contact non affecté à
   n'importe quel commercial, sans vérifier une division commune. À
   resserrer si nécessaire.
4. **Planning** — « la CDV » est traitée comme un rôle (tous les
   utilisateurs `role=CDV`, potentiellement plusieurs), pas une personne
   unique. Seules les activités `VISITE_CLIENT` génèrent un `Evenement`
   à la validation — à confirmer si `PROSPECTION_TERRAIN` doit aussi en
   créer un.
5. **Chiffre d'affaires** — deux règles isolées dans des fonctions
   dédiées (`categorie_ca`, `date_reference_ca` dans `crm/views.py`),
   faciles à changer si la définition métier diffère :
   - CA réalisé = dossiers `EN_ATTENTE_FACTURE` **ou** `TERMINE` (pas
     seulement `TERMINE`, si la facturation ne vaut pas encore
     encaissement) ;
   - un dossier compte sur sa **date de création**, pas sur la date à
     laquelle il devient réalisé/perdu.
   - Visibilité du CA restreinte à DG/ADMIN/CDV/ASCOM (tout) et à chaque
     commercial (le sien) — non précisé dans l'énoncé, à confirmer.
