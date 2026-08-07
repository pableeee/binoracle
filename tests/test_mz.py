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
    image = load("flat", p)
    assert image.flatten() == b"\x90\x90\xc3"
    with pytest.raises(ValueError):
        load("pe", p)


def test_mz_is_one_segment_at_linear_zero():
    """The degenerate case of the segment-list protocol.

    MZ has exactly the shape v1 assumed — one lump at 0 — so widening the
    protocol for LE must leave it placing the same bytes at the same address.
    """
    image = mz.load_image(make_mz(b"CODE"))
    assert len(image.segments) == 1
    seg = image.segments[0]
    assert (seg.base, seg.data, seg.vsize) == (0, b"CODE", 4)
    assert image.flatten() == b"CODE"
    assert image.entry is None and image.applied == 0
