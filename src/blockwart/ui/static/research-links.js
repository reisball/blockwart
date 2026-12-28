// Discard cross-project data while hidden, as in the graph explorer.
// A restored POST preview must return by GET, never resubmit a form.
const cancelUrl = document.querySelector("#research-cancel")?.href;
const main = document.querySelector("main");
let discarded = false;
function discard() {
  main.replaceChildren();
  discarded = true;
}
function refresh() {
  if (discarded && !document.hidden) {
    discarded = false;
    if (cancelUrl) location.replace(cancelUrl);
    else location.reload();
  }
}
window.addEventListener("pagehide", discard);
window.addEventListener("pageshow", refresh);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) discard();
  else refresh();
});
if (document.hidden) discard();
