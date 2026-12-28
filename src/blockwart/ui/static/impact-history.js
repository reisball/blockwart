// A restored document may contain paths the viewer can no longer read.
// Discard it before caching and rerun the authorized, bounded GET on return.
window.addEventListener("pagehide", (event) => {
  if (event.persisted) document.body.replaceChildren();
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) location.reload();
});
