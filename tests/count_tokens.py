"""Token and byte counts of synthetic catalog outputs only."""

import json
from pathlib import Path
import tiktoken

codec = tiktoken.get_encoding("o200k_base")
samples = json.loads(
    Path("test-runtime/catalog-metrics.json").read_text(encoding="utf-8")
)
for name, payload in samples.items():
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    print(name, len(text.encode()), "bytes", len(codec.encode(text)), "tokens")
skill = Path("skills/blockwart/SKILL.md").read_text(encoding="utf8")
print("skill", len(codec.encode(skill)), "tokens")
