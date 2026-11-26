# Sources d'annonces

**Rappel.** Chaque utilisateur est seul responsable du respect des conditions d'utilisation des sites qu'il consulte
et du droit applicable (voir [`DISCLAIMER.md`](../DISCLAIMER.md)). Les conditions d'un site peuvent interdire toute
collecte automatisée : lisez-les avant d'activer une source, et n'activez que celles que vous avez le droit
d'utiliser. Affût n'est affilié à aucun de ces sites.

Les sources actives se choisissent dans `affut.toml` :

```toml
[sources]
enabled = ["captures"]       # parmi bienici, inli, cdchabitat, jinka, mail, captures
```

La commande `python -m appart collect` (tâche planifiée) lance chaque source active, met à jour l'historique (baisses
de loyer, retraits), recalcule les features et les doublons. `python -m appart status` affiche, par source, le dernier
passage, les comptes et la dernière erreur.

## Les sources

| Source | Ce qu'elle fait | Ce qu'elle exige |
|---|---|---|
| `bienici` | Lit les pages de résultats publiques du site (réponses JSON que ses pages utilisent), commune par commune de la zone, puis vérifie qu'une annonce disparue est bien retirée. Aucune page de détail : la recherche donne déjà tout. | Rien d'autre que la zone de recherche (`communes_scope.json`, voir [REGION.md](REGION.md)). |
| `inli` | Lit les pages de recherche par département et les pages de détail des annonces nouvelles ou modifiées (HTML). | La correspondance des départements dans `[sources.inli]` de la région (fournie pour `idf`). |
| `cdchabitat` | Lit les pages de recherche par département et le détail des lots. N'appelle pas les adresses que le `robots.txt` du site interdit. | `[sources.cdchabitat]` de la région (fournie pour `idf`). |
| `jinka` | Lit les annonces des alertes de **votre** compte Jinka par son API, en lecture seule (aucune modification du compte). | `AFFUT_JINKA_TOKEN` : le jeton de votre session. Il expire ; `status` indique sa date d'expiration. |
| `mail` | Relève en lecture seule (IMAPS) une boîte dédiée qui reçoit les alertes e-mail de Leboncoin, SeLoger ou PAP, et en extrait les annonces. Vérifie l'expéditeur par l'en-tête `Authentication-Results` du serveur de la boîte. | `[sources.mail]` (`host`, `authserv_id`, `sites`…), `AFFUT_IMAP_USER`, `AFFUT_IMAP_PASSWORD`. Une boîte réservée à cet usage. |
| `captures` | Traite les pages que les membres ont ouvertes eux-mêmes dans Chrome et que l'extension a copiées vers Affût. Aucune requête réseau. | L'extension ([EXTENSION.md](EXTENSION.md)) et un jeton d'API par membre. |

Les alertes e-mail et l'extension sont la voie prévue pour les sites qui ne veulent pas de visite automatisée :
Affût ne lit alors que ce que le site vous a envoyé ou que vous avez affiché vous-même.

## Location ou achat

Un foyer qui achète (`household set search.kind '"buy"'`) ne collecte qu'avec les sources qui savent lire des ventes.
En v1, seule `bienici` en est capable. Les autres (`inli`, `cdchabitat`, `jinka`, `mail`, `captures`) restent
« location seulement » :

- la collecte les saute et l'écrit dans son journal (une ligne par source, jamais une erreur) ;
- `status` les liste sous « location seulement » ;
- `config check` les signale par un avertissement, sans échouer.

Les annonces de location déjà en base sont gardées telles quelles. Un foyer qui revient à la location les retrouve.

### Bien'ici en vente : non validée

La lecture des annonces de vente de Bien'ici n'a jamais été confrontée à une vraie réponse du site. Les noms des
champs d'une vente (prix hors honoraires, honoraires, charges de copropriété, taxe foncière, nombre de lots,
procédure, neuf) sont **supposés**. Ils tiennent dans une seule table, `SALE_FIELDS`, en tête de
`app/appart/sources/bienici.py`. Chaque champ est lu avec `.get` : un nom faux donne une valeur inconnue, jamais une
erreur ni un faux chiffre. Le prix lui-même (`price`) est le même champ qu'en location.

Tant que ce n'est pas validé :

- la constante `SALE_VALIDATED` vaut `False` ;
- chaque collecte d'achat écrit un avertissement dans le journal ;
- `status` affiche « vente non validée » sous `bienici` ;
- la page Réglages le dit dans sa section Achat.

Pour valider (à faire à la main, par le propriétaire de l'installation, jamais par un test) :

1. Ouvrir une recherche de vente sur le site dans votre navigateur. Dans les outils de développement, onglet
   Réseau, enregistrer la réponse de `realEstateAds.json` (une page de résultats).
2. L'anonymiser : remplacer adresses, références, noms d'agence, téléphones, adresses des photos et coordonnées par
   des valeurs fictives ; garder les noms des champs et le type des valeurs. Ne garder que trois ou quatre annonces,
   dont une avec honoraires à la charge de l'acquéreur et une en viager ou occupée si possible.
3. Remplacer `app/tests/fixtures/bienici_search_buy.json` par cette réponse.
4. Corriger `SALE_FIELDS` (et `FEES_PAYER` pour les valeurs de la personne qui paie les honoraires) selon les vrais
   noms. Puis ajuster les valeurs attendues de `test_bienici_sale_fields_through_the_mapping_table`
   (`app/tests/test_parsers.py`).
5. Passer `SALE_VALIDATED` à `True`, retirer la mention « non validée » de la page Réglages (`dealview.js`), lancer
   `cd app && uv run pytest`.

## Sobriété des requêtes

- Une seule requête à la fois par site, avec une pause minimale entre deux requêtes au même hôte
  (`[advanced.http] delay_seconds`, 1,5 s par défaut), et un nombre maximal de pages de détail et de vérifications
  de retrait par passage (`[advanced.collect]`).
- Un passage de collecte toutes les quelques heures suffit à suivre un marché locatif ; le planning proposé est de
  3 heures.
- Une source qui reçoit un refus ou une page de vérification s'arrête pour ce passage, sans contourner.
- Les photos sont téléchargées une fois et gardées dans `var/`.

## Le parcours automatique de l'extension

L'extension sait aussi parcourir seule une recherche et ouvrir les annonces à compléter (« autopilote »). Ce mode est
**désactivé par défaut** et exige **deux déclarations** :

1. Le propriétaire du foyer déclare, dans la page Réglages, que le foyer a obtenu l'**autorisation du site** pour ce
   parcours automatisé. <!-- à vérifier après lot G -->
2. Chaque membre coche, dans les réglages de son extension, sa propre déclaration pour ce site.

Sans les deux, le bouton du parcours reste inactif et l'extension dit pourquoi. N'activez ce mode que si le site vous
y autorise expressément.

## Ajouter une source

Le code des sources est dans `app/appart/sources/` (une classe par site, `base.py` pour le contrat), les analyseurs
d'e-mails dans `app/appart/mail.py`, ceux des pages capturées dans `app/appart/capture_parsers.py`. Toute
contribution d'une nouvelle source doit s'accompagner de pages d'exemple anonymisées dans `app/tests/fixtures/` : les
tests ne font aucune requête réseau. Voir [CONTRIBUTING.md](CONTRIBUTING.md).
