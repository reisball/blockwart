(() => {
  const toolbar = document.querySelector(".topology-types");
  if (toolbar) {
    document.addEventListener("click", event => {
      if (!toolbar.contains(event.target)) toolbar.open = false;
    });
    toolbar.addEventListener("keydown", event => {
      if (event.key === "Escape" && toolbar.open) {
        toolbar.open = false;
        toolbar.querySelector("summary").focus();
        event.stopPropagation();
      }
    });
  }

  const scene = document.getElementById("topology-scene");
  if (!scene?.querySelector(".map-node")) return;
  const canvas = scene.parentElement;
  const controls = document.querySelector(".topology-zoom");
  const zoomIn = controls.querySelector('[data-zoom-action="in"]');
  const zoomOut = controls.querySelector('[data-zoom-action="out"]');
  const label = controls.querySelector("[data-zoom-label]");
  const levels = [25, 40, 50, 65, 80, 90, 100, 110, 125, 150, 175, 200];
  const normal = levels.indexOf(100);
  let index = normal;

  // A device or network anchor may also appear in one or more paths.
  function selection() {
    return scene.querySelector(".map-node.is-inspected:focus") ||
      scene.querySelector(".map-node.is-inspected");
  }

  function revealSelection(block, expand = true) {
    let node = selection();
    // Only expand ancestors of the chosen occurrence. Native disclosure keeps
    // the inspector button independent of opening or closing a branch.
    for (let branch = node?.closest("[data-placement-fold]"); branch;
         branch = branch.parentElement.closest("[data-placement-fold]")) {
      if (expand) branch.open = true;
      else if (!branch.open) node = branch.querySelector("summary");
    }
    node?.scrollIntoView({block, inline: block});
  }

  // Account for the new column layout when the inspector opens or the initial
  // selection is restored. The shared inspector owns selection and focus.
  document.addEventListener("blockwart:inspecting", () => revealSelection("nearest"));
  // Do not unfold the first branch just because the wide layout previews
  // a node automatically. An explicit selection or return reveals its path.
  const params = new URL(location.href).searchParams;
  if (!selection()?.closest("[data-placement-fold]") || params.has("selected") ||
      params.has("restore") || history.state?.blockwartExplorerState) {
    revealSelection("nearest");
  }

  function setZoom(next) {
    index = next;
    scene.dataset.scale = levels[index];
    label.textContent = levels[index] + "%";
    zoomIn.disabled = index === levels.length - 1;
    zoomOut.disabled = index === 0;
  }

  function fit() {
    // At most a few layout checks even for long, wrapped route lists. Keep
    // vertical scrolling for inventories that would be illegible below 25%.
    let low = 0;
    let high = normal;
    while (low < high) {
      const mid = Math.ceil((low + high) / 2);
      scene.dataset.scale = levels[mid];
      if (canvas.scrollHeight <= canvas.clientHeight && canvas.scrollWidth <= canvas.clientWidth) {
        low = mid;
      } else {
        high = mid - 1;
      }
    }
    setZoom(low);
    canvas.scrollTo(0, 0);
    revealSelection("nearest", false);
  }

  controls.addEventListener("click", event => {
    const action = event.target.closest("[data-zoom-action]")?.dataset.zoomAction;
    if (!action) return;
    if (action === "center") return revealSelection("center");
    if (action === "fit") return fit();

    const next = action === "reset" ? normal : index + (action === "in" ? 1 : -1);
    const anchor = document.elementFromPoint(
      canvas.getBoundingClientRect().left + canvas.clientWidth / 2,
      canvas.getBoundingClientRect().top + canvas.clientHeight / 2,
    )?.closest(".map-node, .topology-cluster, .network-path-group, .device-chain-map");
    setZoom(next);
    if (selection()) revealSelection("nearest", false);
    else if (anchor && scene.contains(anchor)) anchor.scrollIntoView({block: "center"});
  });

  const restored = levels.indexOf(Number(scene.dataset.scale));
  if (restored !== -1) setZoom(restored);
  controls.hidden = false;
})();
