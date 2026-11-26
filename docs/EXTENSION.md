# Extension Chrome

L'extension (dossier [`extension/`](../extension), Manifest V3, version 0.6.0) copie vers **votre** serveur Affût les
pages d'annonces et de recherches que vous ouvrez vous-même sur les sites pris en charge : texte, données intégrées
à la page et photos. Elle complète les annonces arrivées par les alertes e-mail, qui donnent peu de détails. Rien
n'est envoyé ailleurs qu'à votre serveur.

Sites pris en charge : Leboncoin et SeLoger dès l'installation ; PAP et d'autres sites seulement après votre clic
« Autoriser … » dans la fenêtre de l'extension, puis l'accord demandé par Chrome.

## Installer

1. Ouvrez la page `ext/` de votre Affût (`https://affut.example.org/ext/`) et téléchargez le fichier `.zip`. Il est
   produit par `python3 extension/build.py` (fait par l'image Docker ; à lancer une fois sans Docker).
2. Décompressez-le : vous obtenez un dossier `affut-extension`, à garder.
3. Dans Chrome, `chrome://extensions`, activez le « Mode développeur », puis « Charger l'extension non empaquetée »
   et choisissez ce dossier. L'extension n'est pas publiée sur le Chrome Web Store.
4. Dans Affût, créez un **jeton d'API** pour l'extension (votre compte, « Jetons d'API »). Il commence par `afm_`,
   compte 47 caractères et n'est affiché qu'une fois. Il faut le rôle `member` ou propriétaire : un membre en
   lecture seule (`viewer`) n'en a pas.
5. Dans les réglages de l'extension (ils s'ouvrent seuls à l'installation) : saisissez l'adresse de votre serveur
   (votre `public_url`, sans `ext/`), collez le jeton, « Tester la connexion ». Chrome demande l'accès à cette
   adresse : acceptez. L'extension affiche alors sous quel nom Affût vous reconnaît.

Mise à jour : téléchargez à nouveau le `.zip`, remplacez le dossier, puis cliquez sur la flèche de rechargement de
l'extension dans `chrome://extensions`.

## Ce que fait le jeton

- Il sert à envoyer des captures et à lire ce dont l'extension a besoin (scope `capture`) : configuration et état
  de la capture, votre nom, et les noms et couleurs des membres du foyer. Il ne donne accès ni aux annonces, ni aux
  notes, ni aux réglages, ni aux adresses e-mail, et ne permet ni de créer ni de lister des jetons.
- Il est envoyé dans l'en-tête `Authorization: Bearer`, jamais dans une URL. Le serveur n'en garde qu'une empreinte,
  plus ses 12 premiers caractères pour que vous le reconnaissiez dans la liste.
- Chaque membre a le sien (vingt au plus en service) ; les captures sont rattachées à son auteur par le serveur.
- Durée : sans limite par défaut, ou un nombre de jours choisi à la création.
- Révocation à tout moment depuis Affût ; l'extension affiche alors « Jeton refusé ». Le propriétaire peut révoquer
  les jetons de tous les membres. Désactiver un membre, ou le passer en `viewer`, révoque aussi ses jetons.

## Ce qui est capturé, ce qui ne l'est pas

- Capturé : les pages d'annonce et de résultats des sites pris en charge, au moment où vous les affichez.
- Jamais capturé : les pages privées (compte, messagerie, paiement). Cette liste est dans l'extension ; la
  configuration envoyée par le serveur peut seulement l'allonger.
- La configuration de capture (motifs d'adresses, sélecteurs, règles d'arrêt) vient du serveur
  (`GET api/capture/config`). C'est une donnée vérifiée par l'extension, pas du code ; une configuration invalide est
  ignorée. Elle ne peut ni changer l'adresse du serveur, ni faire agir l'extension sur un site que vous n'avez pas
  autorisé.

## Parcours automatique (« autopilote »)

Désactivé par défaut. Il ne s'active sur un site que si les deux conditions suivantes sont réunies :

1. le propriétaire du foyer a déclaré, dans la page Réglages d'Affût, que le foyer dispose de l'**autorisation du
   site** pour un parcours automatisé ; le serveur sert alors `autopilot.allowed = true` pour ce site ;
   <!-- à vérifier après lot G -->
2. vous avez coché, dans les réglages de l'extension, votre propre déclaration pour ce site. Elle est transmise au
   serveur et se décoche à tout moment (le parcours de ce site s'arrête aussitôt).

Même alors, c'est vous qui le lancez, site par site, depuis la fenêtre de l'extension ; il ne démarre jamais seul. Il
respecte un rythme et des plafonds par session et par jour, et s'arrête sans rien tenter si le site demande une
vérification. N'utilisez ce mode que si le site vous y autorise expressément ([SOURCES.md](SOURCES.md)).

## Développer

```sh
cd extension && node --test              # tests unitaires, sans réseau
python3 extension/build.py               # refait le .zip servi par ext/
python3 extension/build.py --builtin     # recopie la configuration intégrée depuis web/dash/capture_config.json
```

Le test de bout en bout (`extension/tests/e2e/`) lance un serveur de test local et Chrome ; il n'est pas lancé par
l'intégration continue.
