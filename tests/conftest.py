"""Shared pytest setup.

LiteLLM reads LITELLM_LOCAL_MODEL_COST_MAP when it is imported. Defaulting it here keeps
unit tests offline and deterministic; an explicitly set environment value still wins.
"""

import os

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
