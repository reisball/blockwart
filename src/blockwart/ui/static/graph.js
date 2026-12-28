// Only the browser owns navigation history. Never restore an old graph from it.
const back = document.querySelector("#graph-back");
if (history.length > 1 && document.referrer &&
    new URL(document.referrer).origin === location.origin) {
  back.hidden = false;
  back.addEventListener("click", () => history.back());
}

let discarded = false;
function discard() {
  discarded = true;
  document.querySelector("main").replaceChildren();
}
function refresh() {
  if (discarded && !document.hidden) {
    discarded = false;
    location.reload();
  }
}

window.addEventListener("pagehide", discard);
window.addEventListener("pageshow", refresh);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) discard();
  else refresh();
});
if (document.hidden) discard();
