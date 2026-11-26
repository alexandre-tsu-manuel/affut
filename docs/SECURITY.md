# Sécurité

## Signaler une vulnérabilité

Ne publiez pas de ticket public. Utilisez le signalement privé de GitHub : onglet **Security** du dépôt, « Report a
vulnerability ». Indiquez la version (commit), la configuration concernée (fournisseur SSO, Docker ou non, préfixe)
et un moyen de reproduire. Le projet est maintenu bénévolement : pas de délai garanti, mais un signalement reçoit une
réponse avant toute publication du correctif, et son auteur est cité s'il le souhaite.

Hors sujet : les problèmes qui exigent déjà un accès root au serveur ou la possession d'un compte propriétaire, et les
rapports d'outils automatiques sans démonstration.

## Modèle de menace, en bref

Le serveur est joignable depuis Internet derrière un reverse proxy en https. L'attaquant n'a pas de compte, ou un
compte en lecture seule. La personne qui installe et le propriétaire du foyer sont de confiance. Le détail (seize
menaces et leurs parades) est dans [ARCHITECTURE.md](ARCHITECTURE.md) §9 ; l'essentiel :

- **Identité** : connexion par SSO uniquement (OIDC avec PKCE, `state` et `nonce` ; GitHub par OAuth avec PKCE et
  `state`). L'identité est le couple fournisseur et identifiant du compte, avec l'`issuer` vérifié, jamais l'adresse
  e-mail. Aucun compte sans invitation. Essais limités par adresse : 20 par minute sur `auth/*`, 10 sur
  l'acceptation d'invitation, 20 jetons refusés.
- **Mode démo** (`AFFUT_AUTH_MODE=none`, aucune connexion) : refusé au démarrage sauf si `public_url` et
  `server.host` désignent la machine locale.
- **Sessions** : cookie `HttpOnly`, `Secure`, `SameSite=Lax`, limité au préfixe ; seul un hash est stocké ; rôle relu
  en base à chaque requête ; 30 jours au plus, 14 jours sans usage.
- **Écritures** : contrôle de l'en-tête `Origin` (ou `Referer`) contre `public_url`, sauf pour les appels par jeton
  `Bearer`, qui ne portent aucun cookie ; aucun `GET` qui modifie ; chaque route déclare la politique d'accès qu'elle
  exige, une route sans politique est refusée, et un test vérifie qu'aucune n'en manque.
- **Invitations et jetons** : 256 bits aléatoires, hash en base (plus un court préfixe pour reconnaître un jeton
  d'API), expiration, révocation ; une invitation ne sert qu'une fois. Les liens portent le jeton dans le fragment
  d'URL (absent des journaux). Les jetons d'API de l'extension n'ouvrent que l'envoi de captures et la lecture de ce
  dont l'extension a besoin (configuration de capture, nom et couleur des membres) ; un membre désactivé ou passé
  en lecture seule perd les siens.
- **URL absolues** : construites uniquement depuis `public_url` ; les en-têtes `X-Forwarded-*` ne sont crus que depuis
  `trusted_proxies`.
- **Fournisseur OIDC** : l'`issuer` ne vient que d'`affut.toml`, en https, sans redirection suivie, avec délai et
  taille de réponse bornés.
- **Contenu** : `Content-Security-Policy` stricte pour les scripts (les styles en ligne restent permis), `nosniff`,
  `frame-ancestors 'none'`. Les textes venus des annonces ou des membres sont insérés dans la page comme texte
  (`textContent`), jamais comme HTML. Les pages capturées sont stockées en JSON et jamais resservies en HTML.
- **Modèle de langage** : il n'a aucun outil ; ses réponses sont validées contre un schéma et rejetées sinon. Seule
  exception : avec le backend `cli`, la lecture des photos passe par l'outil `Read` de la CLI, seul outil donné et
  limité au dossier des photos de l'annonce en cours ; écriture, shell et réseau sont toujours refusés
  (ARCHITECTURE.md §9, menace 16).

## Bonnes pratiques d'exploitation

- Secrets dans le fichier d'environnement seulement (mode 0600), jamais dans `affut.toml` ni dans git.
  `appart config show` les masque.
- Sans `AFFUT_SECRET_KEY` ni `AFFUT_SERVICE_TOKEN`, le serveur crée `<var>/secret.key` et `<var>/service.token` en
  mode 0600. Un avertissement au démarrage signale l'un de ces fichiers s'il est devenu lisible par d'autres (copie,
  restauration de sauvegarde) : corrigez avec `chmod 600`.
- Gardez le serveur web sur `127.0.0.1` (ou le réseau Docker interne) et exposez seulement le reverse proxy.
- Laissez la limite de débit sur `auth/` des exemples nginx ou Caddy.
- Désactivez le mode de transition `[auth.legacy_basic]` dès que l'extension utilise un jeton d'API.
- Sauvegardez `dashboard.db` et protégez les sauvegardes comme les données elles-mêmes : elles contiennent les notes
  et les membres du foyer.
- Mettez à jour régulièrement (`git pull`, reconstruction de l'image ou `uv sync`).
