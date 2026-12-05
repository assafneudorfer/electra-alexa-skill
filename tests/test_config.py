"""Unit tests for the SSM-backed mode memory (fake SSM, no AWS)."""

from __future__ import annotations

from electra_alexa import config


def test_ssm_mode_memory_returns_none_when_unknown(fake_ssm):
    memory = config.SsmModeMemory(fake_ssm)

    assert memory.get("123456") is None


def test_ssm_mode_memory_persists_per_ac(fake_ssm):
    config.SsmModeMemory(fake_ssm).set("123456", "HEAT")

    assert fake_ssm.params == {"/electra-alexa/last-mode/123456": "HEAT"}
    # A fresh instance (cold Lambda container) reads it back from SSM.
    assert config.SsmModeMemory(fake_ssm).get("123456") == "HEAT"
    assert config.SsmModeMemory(fake_ssm).get("789012") is None


def test_ssm_mode_memory_skips_unchanged_writes(fake_ssm):
    memory = config.SsmModeMemory(fake_ssm)

    memory.set("123456", "HEAT")
    memory.set("123456", "HEAT")
    memory.set("123456", "COOL")

    assert fake_ssm.put_count == 2
    assert fake_ssm.params["/electra-alexa/last-mode/123456"] == "COOL"
