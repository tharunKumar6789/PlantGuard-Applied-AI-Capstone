"""Shared pytest setup.

LiteLLM reads LITELLM_LOCAL_MODEL_COST_MAP when it is imported. Defaulting it here keeps
unit tests offline and deterministic; an explicitly set environment value still wins.
"""

import os

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")


import socket

import pytest


@pytest.fixture
def no_network(monkeypatch):
    """Refuse every outgoing connection for one test (Phase 2 fix F-08: the one shared socket-refusal fixture)."""

    def refuse(*args, **kwargs):
        raise RuntimeError("network access attempted during an offline test")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
