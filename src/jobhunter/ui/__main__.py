"""`uv run python -m jobhunter.ui` (SAC bloquea los lanzadores .exe de uv)."""

import sys

from jobhunter.ui.app import main

sys.exit(main())
