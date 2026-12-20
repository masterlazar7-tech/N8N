"""Run one email through the agents locally and print the result.

    python scripts/try_email.py samples/order_delay.json

Needs Claude credentials (ANTHROPIC_API_KEY, or `ant auth login`). Connectors use
demo data unless their credentials are set.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.api import get_pipeline  # noqa: E402
from app.models import EmailIn  # noqa: E402

email = EmailIn.model_validate_json(Path(sys.argv[1]).read_text(encoding="utf-8"))
email.message_id = None  # always process, even if run before
result = get_pipeline().process(email)
print(json.dumps(result.model_dump(), indent=2, ensure_ascii=False))
