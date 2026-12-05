if (window.isSecureContext && "serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js", { scope: "/", updateViaCache: "none" })
    .catch((error) => console.warn("LagWatch could not register its offline dashboard.", error));
}
