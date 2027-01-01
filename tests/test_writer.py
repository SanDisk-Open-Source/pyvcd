"""Tests for VCDWriter."""

import os
import sys
import timeit
from collections import UserList, deque
from collections.abc import Callable, MutableSequence
from decimal import Decimal
from fractions import Fraction

import pytest

from vcd.common import ScopeType, Timescale, TimescaleMagnitude, TimescaleUnit, VarType
from vcd.writer import (
    CompoundSize,
    CompoundValue,
    CompoundVectorVariable,
    TimescaleLike,
    Variable,
    VCDPhaseError,
    VCDWriter,
    VectorVariable,
)


def split_lines(capsys: pytest.CaptureFixture[str]):
    return capsys.readouterr()[0].splitlines()


def test_vcd_init():
    _ = VCDWriter(sys.stdout, date="today")
    with pytest.raises(ValueError):
        _ = VCDWriter(sys.stdout, default_scope_type="InVaLiD")


@pytest.mark.parametrize(
    "timescale, expected",
    [
        ("1 us", "1 us"),
        ("us", "1 us"),
        ((1, "ns"), "1 ns"),
        ("100ps", "100 ps"),
        ((TimescaleMagnitude.ten, TimescaleUnit.femtosecond), "10 fs"),
        (Timescale(TimescaleMagnitude.hundred, TimescaleUnit.millisecond), "100 ms"),
        ("1 as", "1 as"),
        ("10zs", "10 zs"),
        # Nonstandard magnitudes are permitted, though beware that some tools
        # mishandle them.
        ("2 us", "2 us"),
        ((244, "ns"), "244 ns"),
    ],
)
def test_vcd_timescales(
    capsys: pytest.CaptureFixture[str], timescale: TimescaleLike, expected: str
) -> None:
    with VCDWriter(sys.stdout, date="", timescale=timescale):
        pass
    lines = split_lines(capsys)
    assert lines == [f"$timescale {expected} $end", "$enddefinitions $end"]


@pytest.mark.parametrize(
    "timescale, exc_type",
    [
        ("1 Gs", ValueError),
        ("0 ns", ValueError),
        ((), ValueError),
        (("1", "ns"), ValueError),
        ((0, "ns"), ValueError),
        ((-1, "ns"), ValueError),
        ((1, "us", "ns"), ValueError),
        (100, TypeError),
    ],
)
# The invalid arguments below are the subject of these tests.
def test_vcd_timescale_invalid(timescale: object, exc_type: type[Exception]) -> None:
    with pytest.raises(exc_type):
        _ = VCDWriter(sys.stdout, timescale=timescale)  # pyright: ignore[reportArgumentType]


def test_vcd_init_empty_date(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date=""):
        pass
    assert "$date" not in capsys.readouterr()[0]


def test_vcd_init_none_date(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date=None):
        pass
    assert "$date" in capsys.readouterr()[0]


def test_vcd_flush(capsys: pytest.CaptureFixture[str]):
    vcd = VCDWriter(sys.stdout, date="today")
    assert not split_lines(capsys)
    vcd.flush(17)
    lines = split_lines(capsys)
    assert lines[-1] == "#17"


def test_vcd_close(capsys: pytest.CaptureFixture[str]):
    vcd = VCDWriter(sys.stdout, date="")
    assert not split_lines(capsys)
    vcd.close()
    lines = split_lines(capsys)
    assert lines == ["$timescale 1 us $end", "$enddefinitions $end"]
    with pytest.raises(VCDPhaseError):
        _ = vcd.register_var("a", "b", "integer")
    vcd.close()  # Idempotency test
    assert not split_lines(capsys)


def test_vcd_change_after_close(capsys: pytest.CaptureFixture[str]):
    vcd = VCDWriter(sys.stdout, date="")
    var = vcd.register_var("a", "b", "integer")
    assert not split_lines(capsys)
    vcd.close()
    with pytest.raises(VCDPhaseError):
        vcd.change(var, 1, 1)
    with pytest.raises(VCDPhaseError):
        vcd.flush()


def test_vcd_alias_after_close(capsys: pytest.CaptureFixture[str]):
    vcd = VCDWriter(sys.stdout)
    var = vcd.register_var("a", "b", "integer")
    assert not split_lines(capsys)
    vcd.close()
    with pytest.raises(VCDPhaseError):
        vcd.register_alias("c", "d", var)


def test_vcd_no_scopes(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today", version="some\nversion", comment="hello"):
        pass
    lines = split_lines(capsys)
    expected_lines = [
        "$comment hello $end",
        "$date today $end",
        "$timescale 1 us $end",
        "$version",
        "\tsome",
        "\tversion",
        "$end",
        "$enddefinitions $end",
    ]
    assert expected_lines == lines


def test_vcd_one_var(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today") as vcd:
        var = vcd.register_var("sss", "nnn", "integer", 32)
        vcd.change(var, 0, 0)
        vcd.change(var, 1, 10)
    lines = split_lines(capsys)
    assert "$var integer 32 ! nnn $end" in lines
    assert lines[-1] == "b1010 !"


def test_vcd_invalid_vector_init():
    with VCDWriter(sys.stdout) as vcd:
        with pytest.raises(ValueError):
            _ = vcd.register_var("scope", "a", "integer", 8, init="eight")
        with pytest.raises(ValueError):
            _ = vcd.register_var("scope", "b", "integer", 8, init=8.0)


def test_vcd_no_duplicates(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today") as vcd:
        var = vcd.register_var("sss", "nnn", "integer", 32)
        vcd.change(var, 0, "x")
        vcd.change(var, 1, 10)
        vcd.change(var, 2, 10)
        vcd.change(var, 3, 10)
        vcd.change(var, 4, 15)
        vcd.change(var, 5, 15)
        vcd.change(var, 6, 10)
    assert split_lines(capsys) == [
        "$date today $end",
        "$timescale 1 us $end",
        "$scope module sss $end",
        "$var integer 32 ! nnn $end",
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        "$dumpvars",
        "bx !",
        "$end",
        "#1",
        "b1010 !",
        "#4",
        "b1111 !",
        "#6",
        "b1010 !",
    ]


def test_vcd_aliases(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today") as vcd:
        var = vcd.register_var("sss", "nnn", "integer", 32)
        vcd.register_alias("sss", "mmm", var)
        vcd.register_alias("ttt", "nnn", var)
        vcd.change(var, 0, "x")
        vcd.change(var, 1, 10)
        vcd.change(var, 2, 11)
    assert split_lines(capsys) == [
        "$date today $end",
        "$timescale 1 us $end",
        "$scope module sss $end",
        "$var integer 32 ! nnn $end",
        "$var integer 32 ! mmm $end",
        "$upscope $end",
        "$scope module ttt $end",
        "$var integer 32 ! nnn $end",
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        "$dumpvars",
        "bx !",
        "$end",
        "#1",
        "b1010 !",
        "#2",
        "b1011 !",
    ]


@pytest.mark.parametrize(
    "size, value, width, expected",
    [
        ((2, 2), (3, 1), 4, "b1101 !"),
        ((1, 3), (1, 5), 4, "b1101 !"),
        ((3, 5, 8), (5, 17, 129), 16, "b1011000110000001 !"),
    ],
)
def test_vcd_compound_aliases(
    capsys: pytest.CaptureFixture[str],
    size: CompoundSize,
    value: CompoundValue,
    width: int,
    expected: str,
) -> None:
    with VCDWriter(sys.stdout, date="") as vcd:
        var = vcd.register_var("top", "original", "reg", size)
        vcd.register_alias("top", "copy", var)
        vcd.register_alias("top.child", "copy", var)
        vcd.change(var, 1, value)
    assert split_lines(capsys) == [
        "$timescale 1 us $end",
        "$scope module top $end",
        f"$var reg {width} ! original $end",
        f"$var reg {width} ! copy $end",
        "$scope module child $end",
        f"$var reg {width} ! copy $end",
        "$upscope $end",
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        "$dumpvars",
        "bx !",
        "$end",
        "#1",
        expected,
    ]


def test_vcd_scopes(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today") as vcd:
        vcd.set_scope_type("eee.fff.ggg", ScopeType.task)
        _ = vcd.register_var("aaa.bbb", "nn0", "integer", 8, init="z")
        _ = vcd.register_var("aaa.bbb", "nn1", "integer", 8)
        _ = vcd.register_var("aaa", "nn2", "integer", 8)
        _ = vcd.register_var("aaa.bbb.ccc", "nn3", "integer", 8)
        _ = vcd.register_var("aaa.bbb.ddd", "nn4", "integer", 8)
        _ = vcd.register_var("eee.fff.ggg", "nn5", "integer", 8)
        vcd.set_scope_type("aaa.bbb", "fork")
        with pytest.raises(TypeError):
            vcd.set_scope_type({"a", "b", "c"}, "module")  # pyright: ignore[reportArgumentType]

    expected_lines = [
        "$date",
        "$timescale",
        "$scope module aaa",
        "$var",
        "$scope fork bbb",
        "$var",
        "$var",
        "$scope module ccc",
        "$var",
        "$upscope",
        "$scope module ddd",
        "$var",
        "$upscope",
        "$upscope",
        "$upscope",
        "$scope module eee",
        "$scope module fff",
        "$scope task ggg",
        "$var",
        "$upscope",
        "$upscope",
        "$upscope",
        "$enddefinitions",
        "#0",
        "$dumpvars",
        "bz !",
        'bx "',
        "bx #",
        "bx $",
        "bx %",
        "bx &",
        "$end",
    ]
    for line, expected in zip(split_lines(capsys), expected_lines, strict=True):
        print(line, "|", expected)
        assert line.startswith(expected)


def test_vcd_init_timestamp(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today", init_timestamp=123) as vcd:
        _ = vcd.register_var("a", "n", "integer", 8, init="z")

    expected_lines = [
        "$date",
        "$timescale",
        "$scope module a",
        "$var integer 8 ! n $end",
        "$upscope",
        "$enddefinitions",
        "#123",
        "$dumpvars",
        "bz !",
        "$end",
    ]
    for line, expected in zip(split_lines(capsys), expected_lines, strict=True):
        print(line, "|", expected)
        assert line.startswith(expected)


def test_vcd_scope_tuple(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today") as vcd:
        _ = vcd.register_var(("aaa",), "nn0", "integer", 8)
        _ = vcd.register_var(("aaa", "bbb"), "nn1", "integer", 8)
        _ = vcd.register_var("aaa.bbb.ccc", "nn2", "integer", 8)
    lines = split_lines(capsys)
    for line, expected in zip(
        lines,
        [
            "$date",
            "$timescale",
            "$scope module aaa",
            "$var",
            "$scope module bbb",
            "$var",
            "$scope module ccc",
            "$var",
        ],
        strict=False,
    ):
        assert line.startswith(expected)


def test_vcd_late_registration():
    with VCDWriter(sys.stdout, date="today") as vcd:
        var0 = vcd.register_var("aaa.bbb", "nn0", "integer", 8)
        vcd.change(var0, 0, 123)

        # Still at t0, registration okay...
        _ = vcd.register_var("aaa.bbb", "nn1", "integer", 8)

        vcd.change(var0, 1, 210)

        with pytest.raises(VCDPhaseError):
            _ = vcd.register_var("aaa.bbb", "nn2", "integer", 8)


def test_vcd_late_alias_registration():
    with VCDWriter(sys.stdout, date="today") as vcd:
        var0 = vcd.register_var("aaa.bbb", "nn0", "integer", 8)
        vcd.change(var0, 0, 123)

        # Still at t0, registration okay...
        vcd.register_alias("aaa.bbb", "nn1", var0)

        vcd.change(var0, 1, 210)

        with pytest.raises(VCDPhaseError):
            vcd.register_alias("aaa.bbb", "nn2", var0)


def test_vcd_missing_size():
    with VCDWriter(sys.stdout, date="today") as vcd:
        with pytest.raises(ValueError):
            _ = vcd.register_var("a.b.c", "name", "wire", size=None)


@pytest.mark.parametrize(
    "var_type, size",
    [
        ("integer", 64),
        ("real", 64),
        ("realtime", 64),
        ("real_parameter", 64),
        ("shortreal", 32),
        ("event", 1),
        ("string", 1),
    ],
)
def test_vcd_default_size(
    capsys: pytest.CaptureFixture[str], var_type: str, size: int
) -> None:
    with VCDWriter(sys.stdout, date="") as vcd:
        var = vcd.register_var("top", "name", var_type)
        assert var.size == size
    assert f"$var {var_type} {size} ! name $end" in split_lines(capsys)


def test_vcd_invalid_var_type():
    with VCDWriter(sys.stdout, date="today") as vcd:
        with pytest.raises(ValueError):
            _ = vcd.register_var("aaa.bbb", "nn0", "InVaLiD", 8)


def test_vcd_invalid_scope_type():
    with VCDWriter(sys.stdout, date="today") as vcd:
        with pytest.raises(ValueError):
            vcd.set_scope_type("aaa.bbb", "InVaLiD")


def test_vcd_set_scope_type_after_registration():
    vcd = VCDWriter(sys.stdout, date="today")
    var = vcd.register_var("aaa.bbb", "nn0", "integer", 8)
    vcd.change(var, 0, 1)
    vcd.set_scope_type("aaa.bbb", "fork")
    vcd.change(var, 1, 2)
    with pytest.raises(VCDPhaseError, match="after registration phase"):
        vcd.set_scope_type("aaa.bbb", "task")
    vcd.close()
    with pytest.raises(VCDPhaseError, match="after close"):
        vcd.set_scope_type("aaa.bbb", "task")


def test_vcd_duplicate_var_name():
    with VCDWriter(sys.stdout, date="today") as vcd:
        _ = vcd.register_var("aaa.bbb", "nn0", "integer", 8)
        with pytest.raises(KeyError):
            _ = vcd.register_var("aaa.bbb", "nn0", "wire", 1)


def test_vcd_duplicate_alias():
    with VCDWriter(sys.stdout, date="today") as vcd:
        var = vcd.register_var("aaa.bbb", "nn0", "integer", 8)
        vcd.register_alias("aaa.bbb", "nn1", var)
        with pytest.raises(KeyError):
            vcd.register_alias("aaa.bbb", "nn0", var)
        with pytest.raises(KeyError):
            vcd.register_alias("aaa.bbb", "nn1", var)


def test_vcd_change_out_of_order():
    with VCDWriter(sys.stdout, date="") as vcd:
        var = vcd.register_var("scope", "a", "wire", 1)
        vcd.change(var, 3, True)
        with pytest.raises(VCDPhaseError):
            vcd.change(var, 1, False)


def test_vcd_register_int(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="") as vcd:
        _ = vcd.register_var("scope", "a", "integer")
    out = capsys.readouterr()[0]
    assert "$var integer 64 ! a $end" in out
    assert "bx !" in out


def test_vcd_register_var_with_bit_index(capsys: pytest.CaptureFixture[str]) -> None:
    with VCDWriter(sys.stdout, date="") as vcd:
        _ = vcd.register_var("scope", "b", "wire", 1, bit_index=3)
        _ = vcd.register_var("scope", "v", "wire", 8, bit_index=(7, 0))
        # A negative LSB annotates a fixed-point variable.
        _ = vcd.register_var("scope", "fxp", "wire", 5, bit_index=(2, -2))
        # Memory words are distinct references of a common name.
        _ = vcd.register_var("scope", "mem", "wire", 8, bit_index=0)
        _ = vcd.register_var("scope", "mem", "wire", 8, bit_index=1)
    out = capsys.readouterr()[0]
    assert "$var wire 1 ! b[3] $end" in out
    assert '$var wire 8 " v[7:0] $end' in out
    assert "$var wire 5 # fxp[2:-2] $end" in out
    assert "$var wire 8 $ mem[0] $end" in out
    assert "$var wire 8 % mem[1] $end" in out


@pytest.mark.parametrize(
    "name, size, bit_index, expected",
    [
        (r"\a.b", 1, 3, r"\a.b [3]"),
        (r"\mem[0]", 8, (7, 0), r"\mem[0] [7:0]"),
        ("\\mem[0] ", 8, (7, 0), r"\mem[0] [7:0]"),
        (r"\mem[0]", 8, None, r"\mem[0]"),
    ],
)
def test_vcd_register_var_escaped_name(
    capsys: pytest.CaptureFixture[str],
    name: str,
    size: int,
    bit_index: int | tuple[int, int] | None,
    expected: str,
) -> None:
    with VCDWriter(sys.stdout, date="") as vcd:
        _ = vcd.register_var("scope", name, "wire", size, bit_index=bit_index)
    assert f"$var wire {size} ! {expected} $end" in split_lines(capsys)


def test_vcd_register_var_duplicate_bit_index() -> None:
    with VCDWriter(sys.stdout, date="") as vcd:
        _ = vcd.register_var("scope", "mem", "wire", 8, bit_index=0)
        # The bit index is part of the reference, so the same name may be
        # registered with and without an index, but not twice with the same
        # index.
        _ = vcd.register_var("scope", "mem", "wire", 8)
        with pytest.raises(KeyError):
            _ = vcd.register_var("scope", "mem", "wire", 8, bit_index=0)


@pytest.mark.parametrize("bit_index", ["3", (1,), (1, 2, 3), (1, "0"), 1.5])
# The invalid arguments below are the subject of this test.
def test_vcd_register_var_invalid_bit_index(bit_index: object) -> None:
    with VCDWriter(sys.stdout, date="") as vcd:
        with pytest.raises(ValueError):
            _ = vcd.register_var(
                "scope",
                "v",
                "wire",
                8,
                bit_index=bit_index,  # pyright: ignore[reportArgumentType]
            )


def test_vcd_register_int_tuple(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="") as vcd:
        _ = vcd.register_var("scope", "a", "integer", (8, 4, 1))
    out = capsys.readouterr()[0]
    assert "$var integer 13 ! a $end" in out
    assert "bx !" in out


def test_vcd_register_int_tuple_invalid_init_type():
    with VCDWriter(sys.stdout, date="") as vcd:
        with pytest.raises(ValueError):
            _ = vcd.register_var("scope", "a", "integer", (8, 4, 1), 0)


def test_vcd_register_int_tuple_invalid_init_len():
    with VCDWriter(sys.stdout, date="") as vcd:
        with pytest.raises(ValueError):
            _ = vcd.register_var("scope", "a", "integer", (8, 4, 1), (0, 0, 0, 0))


def test_vcd_register_int_tuple_invalid_init_values():
    with VCDWriter(sys.stdout, date="") as vcd:
        with pytest.raises(ValueError):
            _ = vcd.register_var("scope", "a", "integer", (8, 4, 1), (1.0, 0, 0))  # pyright: ignore[reportArgumentType]


def test_vcd_register_real(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="") as vcd:
        _ = vcd.register_var("scope", "a", "real")
        _ = vcd.register_var("scope", "b", "real", init=123)
        _ = vcd.register_var("scope", "c", "real", init=1.23)
        with pytest.raises(ValueError):
            _ = vcd.register_var("scope", "f", "real", init="real")

    expected_last = [
        "$scope module scope $end",
        "$var real 64 ! a $end",
        '$var real 64 " b $end',
        "$var real 64 # c $end",
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        "$dumpvars",
        "r0 !",
        'r123 "',
        "r1.23 #",
        "$end",
    ]
    lines = split_lines(capsys)
    assert lines[-len(expected_last) :] == expected_last


def test_vcd_register_event(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="") as vcd:
        _ = vcd.register_var("scope", "a", "event")
        _ = vcd.register_var("scope", "b", "event", init=True)
        with pytest.raises(ValueError):
            _ = vcd.register_var("scope", "f", "event", init="yes")
    expected_last = [
        "$scope module scope $end",
        "$var event 1 ! a $end",
        '$var event 1 " b $end',
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        "$dumpvars",
        "$end",
    ]
    lines = split_lines(capsys)
    assert lines[-len(expected_last) :] == expected_last


def test_vcd_bad_event():
    with VCDWriter(sys.stdout, date="") as vcd:
        var = vcd.register_var("scope", "a", "event")
        vcd.change(var, 1, True)
        with pytest.raises(ValueError):
            vcd.change(var, 2, False)


def test_vcd_multiple_events(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="") as vcd:
        var = vcd.register_var("scope", "a", "event")
        vcd.change(var, 1, True)
        vcd.change(var, 2, True)
        vcd.change(var, 2, True)
        vcd.change(var, 2, True)
        vcd.change(var, 3, True)

    expected_lines = [
        "$timescale 1 us $end",
        "$scope module scope $end",
        "$var event 1 ! a $end",
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        "$dumpvars",
        "$end",
        "#1",
        "1!",
        "#2",
        "1!",
        "1!",
        "1!",
        "#3",
        "1!",
    ]

    assert expected_lines == split_lines(capsys)


@pytest.mark.parametrize("init_timestamp", (0, 5))
def test_vcd_initial_events(capsys: pytest.CaptureFixture[str], init_timestamp: int):
    with VCDWriter(sys.stdout, date="", init_timestamp=init_timestamp) as vcd:
        a = vcd.register_var("scope", "a", "event")
        b = vcd.register_var("scope", "b", "wire", 1, init=0)
        _ = vcd.register_var("scope", "c", "event")
        vcd.change(a, init_timestamp, True)
        vcd.change(b, init_timestamp, 1)
        vcd.change(a, init_timestamp, True)
        vcd.change(a, init_timestamp + 1, True)

    expected_lines = [
        "$timescale 1 us $end",
        "$scope module scope $end",
        "$var event 1 ! a $end",
        '$var wire 1 " b $end',
        "$var event 1 # c $end",
        "$upscope $end",
        "$enddefinitions $end",
        f"#{init_timestamp}",
        "$dumpvars",
        '1"',
        "$end",
        "1!",
        "1!",
        f"#{init_timestamp + 1}",
        "1!",
    ]

    assert expected_lines == split_lines(capsys)


def test_vcd_scalar_var(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today") as vcd:
        v0 = vcd.register_var("aaa", "nn0", "integer", 1)
        _ = vcd.register_var("aaa", "nn1", "integer", 1, False)
        with pytest.raises(ValueError):
            _ = vcd.register_var("aaa", "fff", "integer", 1, init=1.23)
        vcd.change(v0, 1, True)
        vcd.change(v0, 2, False)
        vcd.change(v0, 3, "z")
        vcd.change(v0, 4, "x")
        vcd.change(v0, 5, 0)
        vcd.change(v0, 6, 1)
        with pytest.raises(ValueError):
            vcd.change(v0, 7, "bogus")
        vcd.change(v0, 7, None)
    lines = split_lines(capsys)
    expected = [
        "$enddefinitions $end",
        "#0",
        "$dumpvars",
        "x!",
        '0"',
        "$end",
        "#1",
        "1!",
        "#2",
        "0!",
        "#3",
        "z!",
        "#4",
        "x!",
        "#5",
        "0!",
        "#6",
        "1!",
        "#7",
        "z!",
    ]
    assert lines[-len(expected) :] == expected


def test_vcd_real_var(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today") as vcd:
        v0 = vcd.register_var("aaa", "nn0", "real", 32)
        v1 = vcd.register_var("aaa", "nn1", "real", 64)
        vcd.change(v0, 1, 1234.5)
        vcd.change(v1, 1, 5432.1)
        vcd.change(v0, 2, 0)
        vcd.change(v1, 2, 1)
        vcd.change(v0, 3, 999.9)
        vcd.change(v1, 3, -999.9)
        with pytest.raises(ValueError):
            vcd.change(v0, 4, "z")
        with pytest.raises(ValueError):
            vcd.change(v0, 4, "x")
        with pytest.raises(ValueError):
            vcd.change(v0, 4, "InVaLiD")
    lines = split_lines(capsys)
    expected_last = [
        "#1",
        "r1234.5 !",
        'r5432.1 "',
        "#2",
        "r0 !",
        'r1 "',
        "#3",
        "r999.9 !",
        'r-999.9 "',
    ]

    assert lines[-len(expected_last) :] == expected_last


@pytest.mark.parametrize(
    "var_type",
    [
        "realtime",
        VarType.realtime,
        "shortreal",
        VarType.shortreal,
        "real_parameter",
        VarType.real_parameter,
    ],
)
@pytest.mark.parametrize("initial, changed", [(1, 2), (1.25, 2.5), (1, 2.5)])
def test_vcd_real_typed_var(
    capsys: pytest.CaptureFixture[str],
    var_type: str | VarType,
    initial: float,
    changed: float,
) -> None:
    with VCDWriter(sys.stdout, timescale="1 ns", date="") as vcd:
        var = vcd.register_var("top", "elapsed", var_type, size=64, init=initial)
        vcd.change(var, 1, changed)

    assert split_lines(capsys) == [
        "$timescale 1 ns $end",
        "$scope module top $end",
        f"$var {VarType(var_type)} 64 ! elapsed $end",
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        "$dumpvars",
        f"r{initial} !",
        "$end",
        "#1",
        f"r{changed} !",
    ]


def test_vcd_integer_var(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today") as vcd:
        v0 = vcd.register_var("aaa", "nn0", "integer", 16)
        v1 = vcd.register_var("aaa", "nn1", "integer", 8)
        vcd.change(v0, 1, 4)
        vcd.change(v1, 1, -4)
        vcd.change(v0, 2, "z")
        vcd.change(v1, 2, "X")
        vcd.change(v1, 3, None)
        vcd.change(v0, 3, "1010")
        with pytest.raises(ValueError):
            vcd.change(v1, 4, -129)
        with pytest.raises(ValueError):
            vcd.change(v1, 4, "111100001")  # Too long
        with pytest.raises(ValueError):
            vcd.change(v1, 4, 1.234)

    expected_last = [
        "#1",
        "b100 !",
        'b11111100 "',
        "#2",
        "bz !",
        'bX "',
        "#3",
        'bz "',
        "b1010 !",
    ]

    lines = split_lines(capsys)
    assert lines[-len(expected_last) :] == expected_last


def test_vcd_dump_on_no_op(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today") as vcd:
        v0 = vcd.register_var("scope", "a", "integer", 8)
        vcd.dump_on(0)  # Should be a no-op
        vcd.change(v0, 1, 1)
        vcd.dump_on(2)  # Also a no-op

    expected_lines = [
        "$date today $end",
        "$timescale 1 us $end",
        "$scope module scope $end",
        "$var integer 8 ! a $end",
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        "$dumpvars",
        "bx !",
        "$end",
        "#1",
        "b1 !",
    ]

    assert expected_lines == split_lines(capsys)


def test_vcd_dump_off_early(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today") as vcd:
        v0 = vcd.register_var("scope", "a", "integer", 8, init=7)
        vcd.dump_off(0)
        vcd.change(v0, 5, 1)
        vcd.dump_on(10)
        vcd.change(v0, 15, 2)

    expected_lines = [
        "$date today $end",
        "$timescale 1 us $end",
        "$scope module scope $end",
        "$var integer 8 ! a $end",
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        "$dumpvars",
        "b111 !",
        "$end",
        "$dumpoff",
        "bx !",
        "$end",
        "#10",
        "$dumpon",
        "b1 !",
        "$end",
        "#15",
        "b10 !",
    ]

    assert expected_lines == split_lines(capsys)


class RealScalar(Fraction):
    """Real that is neither float nor int, like NumPy's float32."""

    def __format__(self, format_spec: str, /) -> str:  # pyright: ignore[reportImplicitOverride]
        return format(float(self), format_spec)


@pytest.mark.parametrize("value", [Decimal("1.5"), RealScalar(3, 2)])
def test_vcd_real_var_other_real_types(
    capsys: pytest.CaptureFixture[str], value: Decimal | RealScalar
) -> None:
    with VCDWriter(sys.stdout, date="") as vcd:
        v0 = vcd.register_var("scope", "a", "real", init=value)  # pyright: ignore[reportArgumentType]
        vcd.change(v0, 1, 2.5)
        vcd.change(v0, 2, value)  # pyright: ignore[reportArgumentType]

    assert split_lines(capsys)[-6:] == [
        "r1.5 !",
        "$end",
        "#1",
        "r2.5 !",
        "#2",
        "r1.5 !",
    ]


def test_vcd_real_var_complex(capsys: pytest.CaptureFixture[str]) -> None:
    with VCDWriter(sys.stdout, date="") as vcd:
        with pytest.raises(ValueError, match="Invalid real value"):
            _ = vcd.register_var("scope", "a", "real", init=1 + 2j)  # pyright: ignore[reportArgumentType]
        v0 = vcd.register_var("scope", "a", "real")
        with pytest.raises(ValueError, match="Invalid real value"):
            vcd.change(v0, 1, 1 + 2j)  # pyright: ignore[reportArgumentType]

    assert split_lines(capsys)[-4:] == ["#0", "$dumpvars", "r0 !", "$end"]


def test_vcd_dump_off_real(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="") as vcd:
        v0 = vcd.register_var("scope", "a", "real")
        vcd.change(v0, 1, 1.0)
        vcd.dump_off(2)
        vcd.change(v0, 3, 3.0)
        vcd.dump_on(4)
        vcd.change(v0, 5, 5.0)

    assert v0.ident == "!"

    expected_lines = [
        "$timescale 1 us $end",
        "$scope module scope $end",
        "$var real 64 ! a $end",
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        "$dumpvars",
        "r0 !",
        "$end",
        "#1",
        "r1 !",
        "#2",
        "$dumpoff",
        "$end",
        "#4",
        "$dumpon",
        "r3 !",
        "$end",
        "#5",
        "r5 !",
    ]

    assert expected_lines == split_lines(capsys)


def test_vcd_dump_off_on(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today") as vcd:
        v0 = vcd.register_var("scope", "a", "integer", 8)
        v1 = vcd.register_var("scope", "b", "wire", 1)
        v2 = vcd.register_var("scope", "c", "event")
        v3 = vcd.register_var("scope", "d", "real", init=1.23)

        vcd.change(v0, 1, 10)
        vcd.change(v1, 2, True)

        vcd.dump_off(4)
        vcd.dump_off(5)  # Idempotent

        vcd.change(v0, 6, 11)
        vcd.change(v1, 7, False)
        vcd.change(v2, 8, True)  # should not show up in next dump

        vcd.dump_on(9)
        vcd.dump_off(10)
        vcd.dump_on(10)

        vcd.change(v0, 11, 12)
        vcd.change(v1, 11, True)
        vcd.change(v3, 11, 3.21)

    expected_lines = [
        "$date today $end",
        "$timescale 1 us $end",
        "$scope module scope $end",
        "$var integer 8 ! a $end",
        '$var wire 1 " b $end',
        "$var event 1 # c $end",
        "$var real 64 $ d $end",
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        "$dumpvars",
        "bx !",
        'x"',
        "r1.23 $",
        "$end",
        "#1",
        "b1010 !",
        "#2",
        '1"',
        "#4",
        "$dumpoff",
        "bx !",
        'x"',
        "$end",
        "#9",
        "$dumpon",
        "b1011 !",
        '0"',
        "r1.23 $",
        "$end",
        "#10",
        "$dumpoff",
        "bx !",
        'x"',
        "$end",
        "$dumpon",
        "b1011 !",
        '0"',
        "r1.23 $",
        "$end",
        "#11",
        "b1100 !",
        '1"',
        "r3.21 $",
    ]

    assert expected_lines == split_lines(capsys)


def test_vcd_dump_off_time_order(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today") as vcd:
        v0 = vcd.register_var("scope", "a", "integer", 8)
        vcd.dump_off(1)

        with pytest.raises(VCDPhaseError):
            vcd.dump_off(0)

        assert v0.value == "x"  # pyright: ignore[reportAny]
        vcd.change(v0, 1, 10)

    expected_lines = [
        "$date today $end",
        "$timescale 1 us $end",
        "$scope module scope $end",
        "$var integer 8 ! a $end",
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        "$dumpvars",
        "bx !",
        "$end",
        "#1",
        "$dumpoff",
        "bx !",
        "$end",
    ]

    assert expected_lines == split_lines(capsys)


def test_variable():
    with pytest.raises(TypeError):
        _ = Variable("ident0", VarType.integer, 16, 0)  # pyright: ignore[reportAbstractUsage]


@pytest.mark.parametrize(
    "expected, unsigned, signed",
    [
        ("b0 v", 0, 0),
        ("b1 v", 1, 1),
        ("b10 v", 2, 2),
        ("b11 v", 3, 3),
        ("b100 v", 4, -4),
        ("b101 v", 5, -3),
        ("b110 v", 6, -2),
        ("b111 v", 7, -1),
    ],
)
def test_vector_var_3bit(expected: str, unsigned: int, signed: int) -> None:
    var = VectorVariable("v", VarType.integer, 3, unsigned)
    assert expected == var.format_value(unsigned)
    assert expected == var.format_value(signed)


def test_vector_var_3bit_invalid():
    var = VectorVariable("v", VarType.integer, 3, 0)

    with pytest.raises(ValueError):
        _ = var.format_value(8)

    with pytest.raises(ValueError):
        _ = var.format_value(-5)


@pytest.mark.parametrize(
    "size, value, expected",
    [
        ((8, 4, 1), (0, 0, 0), "b0 v"),
        ((8, 4, 1), (1, 0, 0), "b100000 v"),
        ((8, 4, 1), (0, 0, 1), "b1 v"),
        ((8, 4, 1), (1, 1, 1), "b100011 v"),
        ((8, 4, 1), ("z", "x", "-"), "bzxxxx- v"),
        ((8, 4, 1), ("0", "1", None), "b1z v"),
        ((8, 4, 1), (0xF, 0, 1), "b111100001 v"),
        ((8, 4, 1), (None, "x", None), "bzxxxxz v"),
        ((8,), (1,), "b1 v"),
        ((8, 32), (0b1010, 0xFF00FF00), "b101011111111000000001111111100000000 v"),
    ],
)
def test_compound_vector(
    size: CompoundSize, value: CompoundValue, expected: str
) -> None:
    var = CompoundVectorVariable("v", VarType.integer, size, value)
    assert expected == var.format_value(value)


@pytest.mark.parametrize(
    "size, value", [((1, 2, 3), (0, 0)), ((1, 2, 3), (0, 0, 0, 0)), ((1,), (0, 0))]
)
def test_compound_vector_invalid_values(
    size: CompoundSize, value: CompoundValue
) -> None:
    var = CompoundVectorVariable("v", VarType.integer, size, ())
    with pytest.raises(ValueError):
        _ = var.format_value(value)


@pytest.mark.parametrize("sequence_type", [list, UserList, deque, bytearray])
def test_compound_vector_reused_sequence(
    capsys: pytest.CaptureFixture[str],
    sequence_type: Callable[[list[int]], MutableSequence[int]],
):
    value = sequence_type([0, 0])
    with VCDWriter(sys.stdout, date="") as vcd:
        var = vcd.register_var("top", "v", "wire", size=(4, 4), init=value)
        vcd.change(var, 1, value)  # Not a change
        for timestamp in range(2, 5):
            value[1] = timestamp - 1
            vcd.change(var, timestamp, value)
        vcd.change(var, 5, value)  # Not a change
    assert split_lines(capsys)[-10:] == [
        "#0",
        "$dumpvars",
        "b0 !",
        "$end",
        "#2",
        "b1 !",
        "#3",
        "b10 !",
        "#4",
        "b11 !",
    ]


def test_compound_vector_list_modified_before_header(
    capsys: pytest.CaptureFixture[str],
):
    init = [0, 1]
    value = [0, 2]
    with VCDWriter(sys.stdout, date="") as vcd:
        _ = vcd.register_var("top", "v0", "wire", size=(4, 4), init=init)
        v1 = vcd.register_var("top", "v1", "wire", size=(4, 4))
        vcd.change(v1, 0, value)
        init[1] = value[1] = 15
    assert split_lines(capsys)[-5:] == [
        "#0",
        "$dumpvars",
        "b1 !",
        'b10 "',
        "$end",
    ]


def test_dump_off_compound_vector(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout) as vcd:
        v0 = vcd.register_var("aaa", "n0", "integer", size=(4, 4, 8), init=None)
        _ = vcd.register_var(
            "aaa", "n1", "integer", size=(4, 4, 8), init=("z", "x", "-")
        )
        _ = vcd.register_var("aaa", "n2", "integer", size=(1, 1), init=(True, False))
        v3 = vcd.register_var("aaa", "n3", "integer", size=(1, 2, 3), init="xxx")
        with pytest.raises(ValueError):
            _ = vcd.register_var("aaa", "n4", "integer", size=(1, 2, 3), init=(1, 2))
        vcd.change(v0, 1, (0, 0, 0))
        vcd.change(v0, 2, (15, 0, 0xFF))
        vcd.dump_off(3)
        vcd.change(v3, 4, "1-1")
        vcd.dump_on(5)
    expected = [
        "$var integer 16 ! n0 $end",
        '$var integer 16 " n1 $end',
        "$var integer 2 # n2 $end",
        "$var integer 6 $ n3 $end",
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        "$dumpvars",
        "bx !",
        'bzxxxx-------- "',
        "b10 #",
        "bx $",
        "$end",
        "#1",
        "b0 !",
        "#2",
        "b1111000011111111 !",
        "#3",
        "$dumpoff",
        "bx !",
        'bx "',
        "bx #",
        "bx $",
        "$end",
        "#5",
        "$dumpon",
        "b1111000011111111 !",
        'bzxxxx-------- "',
        "b10 #",
        "b1--001 $",
        "$end",
    ]
    lines = split_lines(capsys)
    assert expected == lines[-len(expected) :]


def test_vcd_string_var(capsys: pytest.CaptureFixture[str]):
    with VCDWriter(sys.stdout, date="today") as vcd:
        v0 = vcd.register_var("aaa", "nn0", "string")
        _ = vcd.register_var("aaa", "nn1", "string", init="foobar")
        with pytest.raises(ValueError):
            _ = vcd.register_var("aaa", "fff", "string", init=123)
        vcd.change(v0, 1, "hello")
        vcd.change(v0, 2, "")
        vcd.change(v0, 3, "world")
        vcd.change(v0, 4, "spaces are\tok")
        vcd.change(v0, 5, "newlines\r\ntoo")
        vcd.change(v0, 6, "slash\\slash")
        vcd.change(v0, 7, None)
        vcd.change(v0, 8, "!")
        with pytest.raises(ValueError) as e:
            vcd.change(v0, 9, 42)
        assert "Invalid string value" in e.value.args[0]
        vcd.dump_off(8)
    expected = [
        "#0",
        "$dumpvars",
        "s !",
        'sfoobar "',
        "$end",
        "#1",
        "shello !",
        "#2",
        "s !",
        "#3",
        "sworld !",
        "#4",
        "sspaces\\x20are\\tok !",
        "#5",
        "snewlines\\r\\ntoo !",
        "#6",
        "sslash\\\\slash !",
        "#7",
        "s !",
        "#8",
        "s! !",
        "$dumpoff",
        "$end",
    ]
    lines = split_lines(capsys)
    assert expected == lines[-len(expected) :]


def test_vcd_string_var_control_chars(capsys: pytest.CaptureFixture[str]):
    # GTKWave ends a token at any character up to and including space.
    with VCDWriter(sys.stdout, date="today") as vcd:
        v0 = vcd.register_var("aaa", "nn0", "string")
        vcd.change(v0, 1, "page\x0cbreak")
        vcd.change(v0, 2, "vertical\x0btab")
        vcd.change(v0, 3, "nul\x00esc\x1b[0m")
    expected = [
        "#1",
        "spage\\x0cbreak !",
        "#2",
        "svertical\\x0btab !",
        "#3",
        "snul\\x00esc\\x1b[0m !",
    ]
    lines = split_lines(capsys)
    assert expected == lines[-len(expected) :]


def test_execution_speed():
    """Manual test for how fast we can write to a VCD file

    See https://github.com/westerndigitalcorporation/pyvcd/issues/9

    pytest -vvs -k test_execution_speed

    """
    t0 = timeit.default_timer()
    with open(os.devnull, "w") as f:
        with VCDWriter(f, timescale=(10, "ns"), date="today") as writer:
            counter_var = writer.register_var("a.b.c", "counter", "integer", size=8)
            compound_var = writer.register_var(
                "a.b.c", "compound", "integer", size=(1, 3, 4)
            )
            for i in range(1000, 300000, 300):
                for timestamp, value in enumerate(range(10, 200, 2)):
                    writer.change(counter_var, i + timestamp, value)
                    writer.change(
                        compound_var,
                        i + timestamp,
                        (timestamp & 0b1, timestamp & 0b111, timestamp & 0b1111),
                    )
    elapsed = timeit.default_timer() - t0
    print("Elapsed:", elapsed)


def test_vcd_dump_on_off_after_close(capsys: pytest.CaptureFixture[str]):
    vcd = VCDWriter(sys.stdout, date="")
    _ = vcd.register_var("a", "b", "integer")
    vcd.close()
    _ = capsys.readouterr()
    with pytest.raises(VCDPhaseError):
        vcd.dump_off(1)
    with pytest.raises(VCDPhaseError):
        vcd.dump_on(2)
    assert not split_lines(capsys)


@pytest.mark.parametrize(
    "size, exc",
    [
        (0, ValueError),
        (-1, ValueError),
        ((), ValueError),
        ((4, 0), ValueError),
        (True, TypeError),
        (1.5, TypeError),
        ("8", TypeError),
        ((4, 1.5), TypeError),
    ],
)
def test_vcd_invalid_size(size: object, exc: type[Exception]):
    with VCDWriter(sys.stdout, date="today") as vcd:
        with pytest.raises(exc):
            _ = vcd.register_var("a", "b", "wire", size=size)  # pyright: ignore[reportArgumentType]


def test_vcd_index_size(capsys: pytest.CaptureFixture[str]):
    class Width:
        def __index__(self) -> int:
            return 4

    with VCDWriter(sys.stdout, date="today") as vcd:
        _ = vcd.register_var("a", "b", "wire", size=Width())  # pyright: ignore[reportArgumentType]
        _ = vcd.register_var("a", "c", "wire", size=(Width(), 2))  # pyright: ignore[reportArgumentType]
    lines = split_lines(capsys)
    assert "$var wire 4 ! b $end" in lines
    assert '$var wire 6 " c $end' in lines
