// auth/callback refused: the reason code (from a fixed list, set by the server) becomes a sentence.
"use strict";
(function () {
  const MESSAGES = {
    not_invited: ["Ce compte n'est pas invité dans ce foyer", "Demandez une invitation à un propriétaire du foyer, puis ouvrez son lien avant de vous connecter."],
    member_disabled: ["Accès désactivé", "Votre accès à ce foyer a été désactivé par un propriétaire."],
    email_mismatch: ["Adresse e-mail différente", "Cette invitation est réservée à une autre adresse e-mail, vérifiée par le fournisseur."],
    issuer_mismatch: ["Compte non reconnu", "Ce compte ne correspond pas au fournisseur enregistré."],
    invitation_invalid: ["Invitation non valable", "L'invitation a déjà servi, a expiré ou a été annulée."],
    state_mismatch: ["Connexion interrompue", "La réponse du fournisseur ne correspond pas à cette connexion. Recommencez."],
    login_expired: ["Connexion expirée", "La connexion a pris trop de temps ou a été ouverte dans un autre navigateur. Recommencez."],
    unknown_provider: ["Fournisseur inconnu", "Ce fournisseur de connexion n'est pas configuré."],
    denied: ["Connexion annulée", "Le fournisseur n'a pas autorisé la connexion."],
    rate_limited: ["Trop d'essais", "Réessayez dans une minute."],
    not_configured: ["Connexion non configurée", "Aucun fournisseur de connexion n'est configuré."],
  };
  const reason = document.body.dataset.reason || "";
  const [title, text] = MESSAGES[reason] || ["Connexion impossible", "Le fournisseur de connexion n'a pas pu être joint ou a répondu de façon inattendue. Réessayez."];
  document.getElementById("title").textContent = title;
  document.getElementById("message").textContent = text;
})();
