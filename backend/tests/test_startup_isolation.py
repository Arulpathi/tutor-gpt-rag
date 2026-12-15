"""Tests verifying zero network I/O or model downloads on module import."""

import importlib
import socket
import sys

import pytest


def test_app_import_performs_no_network_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Network access is forbidden during module import")

    monkeypatch.setattr(socket, "create_connection", fail_network)
    monkeypatch.setattr(socket.socket, "connect", fail_network)

    sys.modules.pop("backend.app.main", None)
    module = importlib.import_module("backend.app.main")
    assert module.app.title == "TutorGPT"


def test_create_app_with_fastembed_and_remote_qdrant_performs_no_network_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.core.config import Settings
    from backend.app.main import create_app

    def fail_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Network access is forbidden during app creation")

    monkeypatch.setattr(socket, "create_connection", fail_network)
    monkeypatch.setattr(socket.socket, "connect", fail_network)

    app = create_app(
        Settings(
            app_env="test",
            embedding_provider="fastembed",
            qdrant_mode="remote",
            readiness_check_db=False,
            readiness_check_qdrant=False,
        )
    )
    assert app.state.embedding_provider.model_name == "BAAI/bge-small-en-v1.5"
    assert app.state.vector_store.mode == "remote"
