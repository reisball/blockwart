// Advisory only. The server counts the actual serialized body on every save.
(() => {
  const output = document.querySelector("#answer-budget");
  const {limit, prefix, fields, saved, storedLength} = JSON.parse(output.dataset.budget);
  const form = output.form;

  // Equality, unlike length, must ignore the order of role and review keys.
  function canonical(value) {
    return JSON.stringify(value, (_, item) => item && typeof item === "object"
      ? Object.fromEntries(Object.keys(item).sort().map(key => [key, item[key]]))
      : item);
  }
  const original = canonical(saved);

  function update() {
    const data = new FormData(form);
    const answer = {type: "answer", roles: {}, reviewed_versions: {}};
    for (const field of fields) {
      // Match Python str.strip and the answer model's LF normalization.
      answer[field] = data.get("research_" + field)
        .replace(/^[\p{White_Space}\x1c-\x1f]+|[\p{White_Space}\x1c-\x1f]+$/gu, "")
        .replace(/\r\n?/g, "\n");
    }
    const roles = data.getAll("research_role");
    data.getAll("relation_target").forEach((target, i) => {
      if (target && roles[i]) answer.roles[target] = roles[i];
    });
    for (const pair of data.getAll("reviewed_version")) {
      const [id, version] = pair.split(":");
      answer.reviewed_versions[id] = Number(version);
    }
    if (data.get("origin_page")) {
      answer.origin = {page_id: data.get("origin_page"), line: Number(data.get("origin_line"))};
    }

    // Count Unicode code points, not UTF-16 units. Title-only edits preserve
    // the original REST/MCP body, including its whitespace and escaping.
    const body = canonical(answer);
    const used = body === original ? storedLength : prefix + Array.from(body).length;
    const message = used > limit ? output.dataset.over : output.dataset.remaining;
    output.textContent = message.replace("{count}", Math.abs(limit - used));
  }

  form.addEventListener("input", update);
  form.addEventListener("change", update);
  update();
})();
