"""Unit tests for the MZ loader, against a synthetic executable."""

import struct

import pytest

from binoracle.loaders import load, mz


def make_mz(payload: bytes, header_paragraphs: int = 2) -> bytes:
    header = bytearray(header_paragraphs * 16)
    header[0:2] = b"MZ"
    struct.pack_into("<H", header, 8, header_paragraphs)
    return bytes(header) + payload


def test_strips_header():
    assert mz.load_module(make_mz(b"CODE")) == b"CODE"
    assert mz.load_module(make_mz(b"CODE", header_paragraphs=4)) == b"CODE"


def test_zm_magic_accepted():
    raw = bytearray(make_mz(b"X"))
    raw[0:2] = b"ZM"
    assert mz.load_module(bytes(raw)) == b"X"


def test_rejects_non_mz():
    with pytest.raises(ValueError):
        mz.load_module(b"\x7fELF....")


def test_flat_loader_passthrough(tmp_path):
    p = tmp_path / "blob.bin"
    p.write_bytes(b"\x90\x90\xc3")
    assert load("flat", p) == b"\x90\x90\xc3"
    with pytest.raises(ValueError):
        load("pe", p)
