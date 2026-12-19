"""Write the FastAPI OpenAPI spec to a file (no server or DB needed).

Usage: uv run python scripts/export_openapi.py <output.json>
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import app  # noqa: E402

out = Path(sys.argv[1])
out.write_text(json.dumps(app.openapi(), indent=2) + "\n", encoding="utf-8", newline="\n")
print(f"Wrote {out}")
