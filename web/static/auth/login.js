// auth/login: the configured providers (GET auth/providers). `next` is checked again by the server.
"use strict";
(function () {
  const { root, providerButtons } = window.AffutAuth;
  const next = new URLSearchParams(location.search).get("next");
  const list = document.getElementById("providers");
  const problem = document.getElementById("problem");
  fetch(root + "auth/providers", { credentials: "same-origin", headers: { Accept: "application/json" } })
    .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
    .then((d) => {
      providerButtons(list, d.providers || [], next);
      document.getElementById("bootstrap").hidden = !d.bootstrap_pending;
      if (!(d.providers || []).length) {
        problem.textContent = "Aucun fournisseur de connexion n'est configuré.";
        problem.hidden = false;
      }
    })
    .catch(() => {
      problem.textContent = "Le serveur ne répond pas. Réessayez dans un instant.";
      problem.hidden = false;
    });
})();
