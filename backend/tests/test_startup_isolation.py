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
