"""Read Value Change Dump (VCD) files.

The primary interface is the :func:`tokenize()` generator function,
parses a binary VCD stream, yielding tokens as they are encountered.

.. code::

   >>> import io
   >>> from vcd.reader import TokenKind, tokenize
   >>> vcd = b"$date today $end $timescale 1 ns $end"
   >>> tokens = tokenize(io.BytesIO(vcd))
   >>> token = next(tokens)
   >>> assert token.kind is TokenKind.DATE
   >>> assert token.date == "today"
   >>> token = next(tokens)
   >>> assert token.kind is TokenKind.TIMESCALE
   >>> assert token.timescale.magnitude == 1
   >>> assert token.timescale.unit.value == "ns"

"""

from __future__ import annotations

import io
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum
from typing import NamedTuple

from vcd.common import ScopeType, Timescale, TimescaleUnit, VarType


class TokenKind(Enum):
    """Kinds of VCD tokens."""

    COMMENT = 1
    DATE = 2
    ENDDEFINITIONS = 3
    SCOPE = 4
    TIMESCALE = 5
    UPSCOPE = 6
    VAR = 7
    VERSION = 8
    DUMPALL = 9
    DUMPOFF = 10
    DUMPON = 11
    DUMPVARS = 12
    END = 13
    CHANGE_TIME = 14
    CHANGE_SCALAR = 15
    CHANGE_VECTOR = 16
    CHANGE_REAL = 17
    CHANGE_STRING = 18
    ATTRBEGIN = 19
    ATTREND = 20


class VarDecl(NamedTuple):
    """VCD variable declaration.

    Examples::

       $var wire 4 !@# foobar [ 3 : 1 ] $end
       $var real 1 aaa foobar $end
       $var integer 32 > foobar[8] $end
       $var reg 178 /Y mem_array[0] [177:0] $end

    """

    type_: VarType  #: Type of variable
    size: int  #: Size, in bits, of variable
    id_code: str
    """Identifier code of variable.

    This code is used in subsequent value change descriptors
    to map-back to this variable declaration."""

    reference: str
    """Reference name of variable.

    This human-readable name typically corresponds to the name of a
    variable in the model that output the VCD."""

    bit_index: int | tuple[int, int] | None
    """Optional range of bits to select from the variable.

    May select a single bit index, e.g. ``ref [ 3 ]``. Or a range of
    bits, e.g. from ``ref [ 7 : 3 ]`` (MSB index then LSB index).

    Only the final bracketed section of a reference is a candidate bit
    index, and only when its contents are possibly-negative decimal
    indices. Any earlier bracketed sections belong to
    :attr:`reference`, as do brackets within an escaped identifier.

    Negative indices, e.g. ``ref[2:-2]``, are a nonstandard convention
    for annotating the integer and fractional parts of a fixed-point
    variable."""

    @property
    def ref_str(self) -> str:
        if self.bit_index is None:
            return self.reference
        elif isinstance(self.bit_index, int):
            return f"{self.reference}[{self.bit_index}]"
        else:
            return f"{self.reference}[{self.bit_index[0]}:{self.bit_index[1]}]"


class ScopeDecl(NamedTuple):
    """VCD scope declaration.

    Examples::

       $scope module Foo $end
       $scope
          fork alpha_beta
       $end

    """

    type_: ScopeType  #: Type of scope
    ident: str  #: Scope name; empty for unnamed scopes


class VectorChange(NamedTuple):
    """Vector value change descriptor.

    A vector value consists of multiple state values. IEEE 1800
    specifies the four states 0, 1, X, and Z; VHDL simulators such as
    GHDL also emit the nine-state std_logic values, which add U, W, L,
    H, and -. When a vector value consists entirely of 0 and 1 states,
    :attr:`value` will be an int. Otherwise :attr:`value` will be a str
    with letter case preserved from the VCD stream.

    """

    id_code: str  #: Identifier code of associated variable.
    value: int | str  #: New value of associated vector variable.


class RealChange(NamedTuple):
    """Real value (floating point) change descriptor."""

    id_code: str  #: Identifier code of associated variable.
    value: float  #: New value of associated real variable.


class ScalarChange(NamedTuple):
    """Scalar value change descriptor.

    A scalar is a single value. IEEE 1800 specifies the four states '0',
    '1', 'X', and 'Z'. VHDL simulators such as GHDL also emit the
    nine-state std_logic values, which add 'U', 'W', 'L', 'H', and '-'.
    Letter case is preserved from the VCD stream.

    """

    id_code: str  #: Identifier code of associated variable.
    value: str  #: New value of associated scalar variable.


class StringChange(NamedTuple):
    """String value change descriptor.

    Strings are VCD extension supported by GTKWave.

    """

    id_code: str  #: Identifier code of associated variable.
    value: str  #: New value of associated string variable.


class Location(NamedTuple):
    """Describe location within VCD stream/file."""

    line: int  #: Line number
    column: int  #: Column number


class Span(NamedTuple):
    """Describe location span within VCD stream/file."""

    start: Location  #: Start of span
    end: Location  #: End of span


class Token(NamedTuple):
    """VCD token yielded from :func:`tokenize()`.

    These are relatively high-level tokens insofar as each token fully
    captures an entire VCD declaration, command, or change descriptor.

    The :attr:`kind` attribute determines the :attr:`data` type. Various
    kind-specific properties provide runtime type-checked access to the
    kind-specific data.

    .. Note::

       The :attr:`data` attribute may be accessed directly to avoid
       runtime type checks and thus achieve better runtime performance
       versus accessing kind-specific properties such as
       :attr:`scalar_change`.

    """

    kind: TokenKind
    "The kind of token."

    span: Span
    "The start and end location of the token within the file/stream."

    data: (
        int  # time change
        | str  # $comment, $date, $version, $attrbegin
        | ScopeDecl  # $scope
        | Timescale  # $timescale
        | VarDecl  # $var
        | ScalarChange
        | VectorChange
        | RealChange
        | StringChange
        | None  # $enddefinitions $upscope $dump* $end $attrend
    )
    "Data associated with the token. The data type depends on :attr:`kind`."

    @property
    def attr(self) -> str:
        """Unstructured text from an ``$attrbegin`` declaration.

        Attribute declarations are a nonstandard VCD extension emitted
        by nvc and GTKWave's fst2vcd, carrying FST-style attributes such
        as source locations and VHDL type information.

        """
        assert self.kind is TokenKind.ATTRBEGIN
        assert isinstance(self.data, str)
        return self.data

    @property
    def comment(self) -> str:
        """Unstructured text from a ``$comment`` declaration."""
        assert self.kind is TokenKind.COMMENT
        assert isinstance(self.data, str)
        return self.data

    @property
    def date(self) -> str:
        """Unstructured text from a ``$date`` declaration."""
        assert self.kind is TokenKind.DATE
        assert isinstance(self.data, str)
        return self.data

    @property
    def scope(self) -> ScopeDecl:
        """Scope type and identifier from ``$scope`` declaration."""
        assert self.kind is TokenKind.SCOPE
        assert isinstance(self.data, ScopeDecl)
        return self.data

    @property
    def timescale(self) -> Timescale:
        """Magnitude and unit from ``$timescale`` declaration."""
        assert self.kind is TokenKind.TIMESCALE
        assert isinstance(self.data, Timescale)
        return self.data

    @property
    def var(self) -> VarDecl:
        """Details from a ``$var`` declaration."""
        assert self.kind is TokenKind.VAR
        assert isinstance(self.data, VarDecl)
        return self.data

    @property
    def version(self) -> str:
        """Unstructured text from a ``$version`` declaration."""
        assert self.kind is TokenKind.VERSION
        assert isinstance(self.data, str)
        return self.data

    @property
    def time_change(self) -> int:
        """Simulation time change."""
        assert self.kind is TokenKind.CHANGE_TIME
        assert isinstance(self.data, int)
        return self.data

    @property
    def scalar_change(self) -> ScalarChange:
        """Scalar value change descriptor."""
        assert self.kind is TokenKind.CHANGE_SCALAR
        assert isinstance(self.data, ScalarChange)
        return self.data

    @property
    def vector_change(self) -> VectorChange:
        """Vector value change descriptor."""
        assert self.kind is TokenKind.CHANGE_VECTOR
        assert isinstance(self.data, VectorChange)
        return self.data

    @property
    def real_change(self) -> RealChange:
        """Real (float) value change descriptor."""
        assert self.kind is TokenKind.CHANGE_REAL
        assert isinstance(self.data, RealChange)
        return self.data

    @property
    def string_change(self) -> StringChange:
        "String value change descriptor."
        assert self.kind is TokenKind.CHANGE_STRING
        assert isinstance(self.data, StringChange)
        return self.data


class VCDParseError(Exception):
    """Catch-all error for any VCD parsing errors."""

    def __init__(self, loc: Location, msg: str) -> None:
        super().__init__(f"{loc.line}:{loc.column}: {msg}")
        self.loc: Location = loc
        "Location within VCD file where error was detected."


HasReadinto = io.BufferedIOBase | io.RawIOBase


def tokenize(stream: HasReadinto, buf_size: int | None = None) -> Iterator[Token]:
    """Parse VCD stream into tokens.

    The input stream must be opened in binary mode. E.g. with ``open(path, 'rb')``.

    Declaration text, such as ``$comment`` and ``$date``, scope and variable names, and
    string values are decoded as UTF-8. Bytes that are not valid UTF-8 are kept as
    ``\\xNN`` escapes.

    """
    if buf_size is None:
        buf_size = io.DEFAULT_BUFFER_SIZE

    s = _TokenizerState(stream, bytearray(buf_size))

    try:
        while True:
            _ = s.advance()
            yield _parse_token(s)
    except StopIteration:
        return


@dataclass
class _TokenizerState:
    stream: HasReadinto
    buf: bytearray
    pos: int = 0
    end: int = 0
    lineno: int = 1
    column: int = 0

    @property
    def loc(self) -> Location:
        return Location(self.lineno, self.column)

    def span(self, start: Location) -> Span:
        return Span(start, self.loc)

    def advance(self, raise_on_eof: bool = True) -> int:
        prev = self.buf[self.pos]  # Reading more data overwrites it
        if self.pos < self.end:
            self.pos += 1
        else:
            n = self.stream.readinto(self.buf)
            if n:
                self.end = n - 1
                self.pos = 0
            elif raise_on_eof:
                raise StopIteration
            else:
                return 0
        # A newline is the last character of its line
        if prev == 10:
            self.lineno += 1
            self.column = 1
        else:
            self.column += 1
        return self.buf[self.pos]

    def skip_ws(self) -> int:
        c = self.buf[self.pos]
        while c == 32 or 9 <= c <= 13:
            c = self.advance()
        return c

    def take_ws_after_kw(self, kw: str) -> None:
        if _is_ws(self.buf[self.pos]):
            _ = self.advance()
        else:
            raise VCDParseError(self.loc, f"Expected whitespace after identifier ${kw}")

    def take_decimal(self) -> int:
        digits: list[int] = []
        c = self.buf[self.pos]
        while 48 <= c <= 57:  # '0' <= c <= '9'
            digits.append(c)
            c = self.advance(raise_on_eof=False)
        if digits:
            return int(bytes(digits))
        else:
            raise VCDParseError(self.loc, "Expected decimal value")

    def take_id_code(self) -> str:
        printables: list[int] = []
        c = self.buf[self.pos]
        while 33 <= c <= 126:  # printable character
            printables.append(c)
            c = self.advance(raise_on_eof=False)
        if printables:
            return bytes(printables).decode("ascii")
        else:
            raise VCDParseError(self.loc, "Expected id code")

    def take_identifier(self) -> str:
        c = self.buf[self.pos]

        # Simple identifiers must start with letter or underscore
        if (
            65 <= c <= 90  # 'A' <= c <= 'Z'
            or 97 <= c <= 122  # 'a' - 'z'
            or c == 95  # '_'
        ):
            identifier = self.take_simple_identifier()
        elif c == 92:  # '\'
            identifier = self.take_escaped_identifier()
        else:
            raise VCDParseError(self.loc, "Simple identifier must start with a-zA-Z_")

        return _decode_text(identifier)

    def take_simple_identifier(self) -> list[int]:
        identifier = [self.buf[self.pos]]
        c = self.advance()

        while (
            48 <= c <= 57  # '0' - '9'
            or 65 <= c <= 90  # 'A' - 'Z'
            or 97 <= c <= 122  # 'a' - 'z'
            or c == 95  # '_'
            or c == 36  # '$'
        ):
            identifier.append(c)
            c = self.advance(raise_on_eof=False)

        return identifier

    def take_escaped_identifier(self) -> list[int]:
        identifier: list[int] = []
        c = self.advance()
        while c not in (9, 10, 32):  # '\t', '\n', ' '
            if not _is_name_char(c):
                raise VCDParseError(
                    self.loc,
                    "Escaped identifier cannot contain control characters",
                )
            identifier.append(c)
            c = self.advance()

        return identifier

    def take_name_chars(self) -> list[int]:
        # Whitespace separates a bracketed section from the name it qualifies,
        # but whitespace within such a section does not end the name, as in
        # "$var wire 4 ! foo[ 3 : 1 ] $end".
        chars: list[int] = []
        depth = 0
        c = self.buf[self.pos]

        while _is_name_char(c) or (depth and _is_ws(c)):
            if c == 91:  # '['
                depth += 1
            elif c == 93 and depth:  # ']'
                depth -= 1
            chars.append(c)
            c = self.advance(raise_on_eof=False)

        return chars

    def take_scope_ident(self) -> str:
        # Consumes the declaration's terminating $end along with the
        # identifier: a scope name may start with '$', as in the "$unit"
        # scopes emitted by VCS, so only a whole token spelled "$end"
        # terminates the declaration, denoting an unnamed scope.
        c = self.buf[self.pos]
        if c == 92:  # '\'
            ident = _decode_text(self.take_escaped_identifier())
            self.take_end()
        else:
            ident = _decode_text(self.take_name_chars())
            if ident == "$end":
                ident = ""
            else:
                self.take_end()
        return ident

    def take_var_ref(self) -> tuple[str, int | tuple[int, int] | None]:
        c = self.buf[self.pos]
        if c == 92:  # '\'
            chars = self.take_escaped_identifier()
            # An escaped identifier is opaque; brackets within it are part of
            # the name and never a bit index.
            index_start = len(chars)
        else:
            # A reference may start with '$', as in the "$signal" names
            # emitted by Amaranth and Yosys, but a reference is required, so
            # a whole token spelled "$end" is the declaration's terminator.
            loc = self.loc
            chars = self.take_name_chars()
            if bytes(chars) == b"$end":
                raise VCDParseError(loc, "Expected variable reference")
            index_start = 0

        while self.skip_ws() == 91:  # '['
            chars.extend(self.take_name_chars())

        name, bit_index = _split_bit_index(bytes(chars), index_start)
        return _decode_text(name), bit_index

    def take_to_end(self) -> str:
        chars = [
            self.buf[self.pos],  # $
            self.advance(),  # --> e
            self.advance(),  # --> n
            self.advance(),  # --> d
        ]
        while not (  # Check for 'd' 'n' 'e' '$'
            chars[-1] == 100
            and chars[-2] == 110
            and chars[-3] == 101
            and chars[-4] == 36
        ):
            chars.append(self.advance())

        if len(chars) > 4 and not _is_ws(chars[-5]):
            loc = Location(self.lineno, self.column - 4)
            raise VCDParseError(loc, "Expected whitespace before $end")

        return _decode_text(chars[:-5])

    def take_end(self) -> None:
        if (
            self.skip_ws() != 36  # '$'
            or self.advance() != 101  # 'e'
            or self.advance() != 110  # 'n'
            or self.advance() != 100  # 'd'
        ):
            raise VCDParseError(self.loc, "Expected $end")


def _is_ws(c: int) -> bool:
    return c == 32 or 9 <= c <= 13


def _is_name_char(c: int) -> bool:
    # The standard limits names to printable ASCII characters. Bytes above that
    # range are accepted because they encode the non-ASCII characters of a name.
    return 33 <= c <= 126 or c >= 128


def _decode_text(chars: list[int] | bytes) -> str:
    """Decode names and free text, which are not necessarily ASCII.

    Bytes that are not valid UTF-8 are kept as ``\\xNN`` escapes.

    """
    return bytes(chars).decode("utf-8", errors="backslashreplace")


# Value state characters: the IEEE 1800 four-state values plus the VHDL
# std_logic states emitted by GHDL and other VHDL simulators.
_STATE_CHARS = frozenset(b"01xXzZuUwWhHlL-")


def _split_bit_index(
    ref: bytes, start: int
) -> tuple[bytes, int | tuple[int, int] | None]:
    """Split a trailing bit index from a variable reference.

    Names such as ``mem_array[0]`` are indistinguishable from a bit
    index, so only the final bracketed section of *ref* is considered,
    and only from offset *start* onwards. A section is a bit index only
    if it holds one or two possibly-negative decimal indices; anything
    else, including an unbalanced bracket, stays part of the reference.
    Negative indices, e.g. ``signal[2:-2]``, are a nonstandard
    convention for annotating fixed-point variables.

    """
    if not ref.endswith(b"]"):
        return ref, None

    depth = 0
    for open_pos in range(len(ref) - 1, start - 1, -1):
        if ref[open_pos] == 93:  # ']'
            depth += 1
        elif ref[open_pos] == 91:  # '['
            depth -= 1
            if not depth:
                break
    else:
        return ref, None

    if open_pos == 0:  # A reference is never empty
        return ref, None

    indices = [index.strip() for index in ref[open_pos + 1 : -1].split(b":")]
    if len(indices) > 2 or not all(
        index.removeprefix(b"-").isdigit() for index in indices
    ):
        return ref, None
    elif len(indices) == 1:
        return ref[:open_pos], int(indices[0])
    else:
        return ref[:open_pos], (int(indices[0]), int(indices[1]))


def _parse_token(s: _TokenizerState) -> Token:
    c = s.skip_ws()
    start = s.loc
    if c == 35:  # '#'
        # Parse time change
        _ = s.advance()
        time = s.take_decimal()
        if s.buf[s.pos] == 46:  # '.'
            # Migen emits time changes with a zero fractional part, e.g.
            # "#3.0". Times are integral, so a nonzero fraction is an error.
            c = s.advance(raise_on_eof=False)
            while 48 <= c <= 57:  # '0' <= c <= '9'
                if c != 48:  # '0'
                    raise VCDParseError(s.loc, "Expected zero fraction in time change")
                c = s.advance(raise_on_eof=False)
        return Token(TokenKind.CHANGE_TIME, s.span(start), time)
    elif c in _STATE_CHARS:
        # Parse scalar change
        scalar_value = chr(c)
        _ = s.advance()
        id_code = s.take_id_code()
        return Token(
            TokenKind.CHANGE_SCALAR, s.span(start), ScalarChange(id_code, scalar_value)
        )
    elif c == 66 or c == 98:  # 'B' or 'b'
        # Parse vector change
        vector: list[int] = []
        binary = True
        c = s.advance()
        while c in _STATE_CHARS:
            if c != 48 and c != 49:  # not '0' or '1'
                binary = False
            vector.append(c)
            c = s.advance()

        vector_value: int | str
        if not vector:
            if _is_ws(c):
                # GHDL emits `b` with no value digits for zero-width variables.
                vector_value = 0
            else:
                raise VCDParseError(s.loc, "Expected vector value")
        elif binary:
            vector_value = int(bytes(vector), 2)
        else:
            vector_value = bytes(vector).decode("ascii")

        if not _is_ws(c):
            raise VCDParseError(s.loc, "Expected whitespace after vector value")

        _ = s.skip_ws()

        id_code = s.take_id_code()

        return Token(
            TokenKind.CHANGE_VECTOR, s.span(start), VectorChange(id_code, vector_value)
        )
    elif c == 82 or c == 114:  # 'R' or 'r'
        # Parse real change
        real_digits: list[int] = []
        c = s.advance()

        while not _is_ws(c):
            real_digits.append(c)
            c = s.advance()

        try:
            real = float(bytes(real_digits))
        except ValueError:
            real_str = _decode_text(real_digits)
            raise VCDParseError(
                start, f"Expected real value, got: {real_str}"
            ) from None

        _ = s.skip_ws()

        id_code = s.take_id_code()

        return Token(TokenKind.CHANGE_REAL, s.span(start), RealChange(id_code, real))
    elif c == 83 or c == 115:  # 'S' or 's'
        chars: list[int] = []
        c = s.advance()
        while not _is_ws(c):
            chars.append(c)
            c = s.advance()
        _ = s.skip_ws()
        id_code = s.take_id_code()
        string_value = _decode_text(chars)
        return Token(
            TokenKind.CHANGE_STRING, s.span(start), StringChange(id_code, string_value)
        )
    elif c == 36:  # '$'
        _ = s.advance()
        kw = s.take_identifier()

        if kw == "attrbegin":
            # Nonstandard attribute declarations emitted by nvc and fst2vcd.
            s.take_ws_after_kw(kw)
            attr = s.take_to_end()
            return Token(TokenKind.ATTRBEGIN, s.span(start), attr)
        elif kw == "attrend":
            s.take_ws_after_kw(kw)
            s.take_end()
            return Token(TokenKind.ATTREND, s.span(start), None)
        elif kw == "comment":
            s.take_ws_after_kw(kw)
            comment = s.take_to_end()
            return Token(TokenKind.COMMENT, s.span(start), comment)
        elif kw == "date":
            s.take_ws_after_kw(kw)
            date_str = s.take_to_end()
            return Token(TokenKind.DATE, s.span(start), date_str)
        elif kw == "enddefinitions":
            s.take_ws_after_kw(kw)
            s.take_end()
            return Token(TokenKind.ENDDEFINITIONS, s.span(start), None)
        elif kw == "scope":
            s.take_ws_after_kw(kw)
            _ = s.skip_ws()
            identifier = s.take_identifier()
            try:
                scope_type = ScopeType(identifier)
            except ValueError:
                raise VCDParseError(
                    s.loc, f"Invalid $scope type: {identifier}"
                ) from None

            _ = s.skip_ws()

            scope_ident = s.take_scope_ident()

            scope_decl = ScopeDecl(scope_type, scope_ident)

            return Token(TokenKind.SCOPE, s.span(start), scope_decl)
        elif kw == "timescale":
            s.take_ws_after_kw(kw)
            _ = s.skip_ws()
            magnitude = s.take_decimal()
            _ = s.skip_ws()
            unit_str = s.take_identifier()
            try:
                unit = TimescaleUnit(unit_str)
            except ValueError:
                valid_units = ", ".join(u.value for u in TimescaleUnit)
                raise VCDParseError(
                    s.loc,
                    (
                        f"Invalid $timescale unit: {unit_str}. "
                        f"Must be one of: {valid_units}."
                    ),
                ) from None

            s.take_end()

            timescale = Timescale(magnitude, unit)
            return Token(TokenKind.TIMESCALE, s.span(start), timescale)
        elif kw == "upscope":
            s.take_ws_after_kw(kw)
            s.take_end()
            return Token(TokenKind.UPSCOPE, s.span(start), None)
        elif kw == "var":
            s.take_ws_after_kw(kw)
            _ = s.skip_ws()
            type_str = s.take_identifier()
            try:
                type_ = VarType(type_str)
            except ValueError:
                valid_types = ", ".join(t.value for t in VarType)
                raise VCDParseError(
                    s.loc,
                    f"Invalid $var type: {type_str}. Must be one of: {valid_types}",
                ) from None

            _ = s.skip_ws()
            size = s.take_decimal()
            _ = s.skip_ws()
            id_code = s.take_id_code()
            _ = s.skip_ws()
            reference, bit_index = s.take_var_ref()

            s.take_end()
            var_decl = VarDecl(type_, size, id_code, reference, bit_index)
            return Token(TokenKind.VAR, s.span(start), var_decl)
        elif kw == "version":
            s.take_ws_after_kw(kw)
            version = s.take_to_end()
            return Token(TokenKind.VERSION, s.span(start), version)
        elif kw == "dumpall":
            return Token(TokenKind.DUMPALL, s.span(start), None)
        elif kw == "dumpoff":
            return Token(TokenKind.DUMPOFF, s.span(start), None)
        elif kw == "dumpon":
            return Token(TokenKind.DUMPON, s.span(start), None)
        elif kw == "dumpvars":
            return Token(TokenKind.DUMPVARS, s.span(start), None)
        elif kw == "end":
            return Token(TokenKind.END, s.span(start), None)
        else:
            raise VCDParseError(s.loc, f"invalid keyword ${kw}")
    else:
        raise VCDParseError(s.loc, f"confused: {chr(c)}")
