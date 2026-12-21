"""Locate contract or prospectus wording in the local file's own PDF text layer."""
from __future__ import annotations

import re

CLAUSE = re.compile(
    r"信托资金(?:主要投资于|主要用于|投资范围包括|投资范围为|投资于|可投资于|可运用于|运用于)"
    r"|信托计划依法投资于|(?:信托资金的?)?投资范围[：:]"
)
