"""Write Value Change Dump files.

This module provides :class:`VCDWriter` for writing VCD files.

"""

from __future__ import annotations

import sys
from abc import ABC, abstractmethod
from collections.abc import Generator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from itertools import zip_longest
from numbers import Complex, Number, Real
from operator import index
from types import TracebackType
from typing import IO, Any, Generic, TypeVar, cast

# The checker is configured for the oldest supported version, so it sees only
# one side of this.
if sys.version_info >= (3, 12):
    from typing import Self, override  # pyright: ignore[reportUnreachable]
else:
    from typing_extensions import Self, override

from vcd.common import ScopeType, Timescale, TimescaleUnit, VarType


class VCDPhaseError(Exception):
    """Indicating a :class:`VCDWriter` method was called in the wrong phase.

    For example, calling :meth:`register_var()` after :meth:`close()` will raise this
    exception.

    """


ScopeTuple = tuple[str, ...]
ScopeInput = str | Sequence[str]
TimeValue = float
TimescaleLike = Timescale | tuple[int, str] | str
CompoundSize = Sequence[int]
VariableSize = int | CompoundSize

EventValue = bool | int
RealValue = float
ScalarValue = int | bool | str | None
StringValue = str | None
CompoundValue = Sequence[ScalarValue]
VarValue = EventValue | RealValue | ScalarValue | StringValue | CompoundValue


@dataclass
class _Registration:
    """State needed only until the VCD header is written."""

    header_keywords: dict[str, str]
    default_scope_type: ScopeType
    scope_types: dict[ScopeTuple, ScopeType] = field(default_factory=dict)
    scope_var_strs: dict[ScopeTuple, list[str]] = field(default_factory=dict)
    scope_var_names: dict[ScopeTuple, set[str]] = field(default_factory=dict)
    next_var_id: int = 1
    initial_events: list[str] = field(default_factory=list)


class VCDWriter:
    """Value Change Dump writer.

    A VCD file captures time-ordered changes to the value of variables.

    :param file file: A file-like object to write the VCD data.
    :param timescale:
        Scale of the VCD timestamps. The timescale may either be a string or a tuple
        containing an (int, str) pair. IEEE 1800-2023 allows only the magnitudes 1,
        10, and 100; other positive magnitudes are accepted, but beware that some
        tools mishandle the resulting nonstandard timescales.
    :type timescale: str, tuple
    :param str date: Optional `$date` string used in the VCD header.
    :param str comment: Optional `$comment` string used in the VCD header.
    :param str version: Optional `$version` string used in the VCD header.
    :param str default_scope_type: Scope type for scopes where :meth:`set_scope_type()`
            is not called explicitly.
    :param str scope_sep: Separator for scopes specified as strings.
    :param int init_timestamp: The initial timestamp. default=0
    :raises ValueError: for invalid timescale values

    """

    def __init__(
        self,
        file: IO[str],
        timescale: TimescaleLike = "1 us",
        date: str | None = None,
        comment: str = "",
        version: str = "",
        default_scope_type: ScopeType | str = ScopeType.module,
        scope_sep: str = ".",
        check_values: bool = True,
        init_timestamp: TimeValue = 0,
    ) -> None:
        self._ofile: IO[str] = file
        # None once the header is written, which ends the registration phase.
        self._registration: _Registration | None = _Registration(
            default_scope_type=ScopeType(default_scope_type),
            header_keywords={
                "$timescale": self._check_timescale(timescale),
                "$date": str(datetime.now()) if date is None else date,
                "$comment": comment,
                "$version": version,
            },
        )
        self._scope_sep: str = scope_sep
        self._check_values: bool = check_values
        self._closed: bool = False
        self._dumping: bool = True
        self._vars: list[Variable[Any]] = []
        self._timestamp: int = int(init_timestamp)
        self._last_dumped_ts: int | None = None

    def set_scope_type(self, scope: ScopeInput, scope_type: ScopeType | str) -> None:
        """Set the scope_type for a given scope.

        The scope's type may be set to one of the valid :class:`ScopeType` values. VCD
        viewer applications may display different scope types differently.

        :param scope: The scope to set the type of.
        :type scope: str or sequence of str
        :param str scope_type: A valid scope type string.
        :raises VCDPhaseError: if the registration phase has ended
        :raises ValueError: for invalid `scope_type`

        """
        if self._closed:
            raise VCDPhaseError("Cannot set scope type after close().")
        elif self._registration is None:
            raise VCDPhaseError("Cannot set scope type after registration phase.")
        scope_type = ScopeType(scope_type)
        scope_tuple = self._get_scope_tuple(scope)
        self._registration.scope_types[scope_tuple] = scope_type

    def register_var(
        self,
        scope: ScopeInput,
        name: str,
        var_type: VarType | str,
        size: VariableSize | None = None,
        init: VarValue = None,
        bit_index: int | tuple[int, int] | None = None,
    ) -> Variable[Any]:
        """Register a new VCD variable.

        All VCD variables must be registered prior to any value changes.

        :param scope: The hierarchical scope that the variable belongs within.
        :type scope: str or sequence of str
        :param str name: Name of the variable.
        :param VarType var_type: Type of the variable.
        :param size:
            Size, in bits, of the variable. The *size* may be expressed as an int or,
            for vector variable types, a tuple of int. When the size is expressed as a
            tuple, the *value* passed to :meth:`change()` must also be a tuple of same
            arity as the *size* tuple. Some variable types ('integer', 'real',
            'realtime', 'real_parameter', 'shortreal', and 'event') have a default
            size and thus *size* may be ``None`` for those variable types.
        :type size: int or tuple(int) or None
        :param init: Optional initial value; defaults to 'x'.
        :param bit_index:
            Optional bit index or ``(msb, lsb)`` index range appended to the
            variable's reference name, e.g. ``name[3]`` or ``name[7:0]``. A negative
            LSB, e.g. ``name[2:-2]``, is a nonstandard convention for annotating the
            integer and fractional parts of a fixed-point variable.
        :type bit_index: int or tuple(int, int) or None
        :raises VCDPhaseError: if any values have been changed
        :raises ValueError: for invalid var_type or bit_index values
        :raises TypeError: for invalid parameter types
        :raises KeyError: for duplicate var name
        :returns: :class:`Variable` instance appropriate for use with :meth:`change()`.

        """
        if self._closed:
            raise VCDPhaseError("Cannot register after close().")
        elif self._registration is None:
            raise VCDPhaseError("Cannot register after registration phase.")
        var_type = VarType(var_type)

        # Without whitespace, the brackets are part of the escaped identifier.
        if bit_index is not None and name.startswith("\\") and not name[-1].isspace():
            name += " "

        if bit_index is None:
            ref = name
        elif isinstance(bit_index, int):
            ref = f"{name}[{bit_index}]"
        elif (
            isinstance(bit_index, tuple)  # pyright: ignore[reportUnnecessaryIsInstance]
            and len(bit_index) == 2
            and all(isinstance(index, int) for index in bit_index)  # pyright: ignore[reportUnnecessaryIsInstance]
        ):
            ref = f"{name}[{bit_index[0]}:{bit_index[1]}]"
        else:
            raise ValueError(f"Invalid bit_index ({bit_index!r})")

        scope_tuple = self._get_scope_tuple(scope)

        scope_names = self._registration.scope_var_names.setdefault(scope_tuple, set())
        if ref in scope_names:
            raise KeyError(
                f"Duplicate var {ref} in scope {self._scope_sep.join(scope_tuple)}"
            )

        if size is None:
            if var_type in [
                VarType.integer,
                VarType.real,
                VarType.realtime,
                VarType.real_parameter,
            ]:
                size = 64
            elif var_type == VarType.shortreal:
                size = 32
            elif var_type in [VarType.event, VarType.string]:
                size = 1
            else:
                raise ValueError(f"Must supply size for {var_type} var_type")

        raw_sizes = size if isinstance(size, Sequence) else (size,)
        if not raw_sizes:
            raise ValueError("Variable size must not be empty")
        sizes: list[int] = []
        for item in raw_sizes:
            # bool passes index(), but would be written as "True" or "False"
            if isinstance(item, bool):
                raise TypeError(f"Invalid variable size {item!r}")
            try:
                item_size = index(item)
            except TypeError:
                raise TypeError(f"Invalid variable size {item!r}") from None
            if item_size < 1:
                raise ValueError(f"Variable size must be positive, not {item_size}")
            sizes.append(item_size)

        if isinstance(size, Sequence):
            size = tuple(sizes)
            var_size = sum(size)
        else:
            size = var_size = sizes[0]

        ident = _encode_identifier(self._registration.next_var_id)

        var_str = f"$var {var_type} {var_size} {ident} {ref} $end"

        var: Variable[Any]
        if var_type == VarType.string:
            if init is None:
                init = ""
            elif not isinstance(init, str):
                raise ValueError("string init value must be str")
            var = StringVariable(ident, var_type, size, init)
        elif var_type == VarType.event:
            if init is None:
                init = True
            elif not isinstance(init, (bool, int)):
                raise ValueError("event init value must be int, bool, or None")
            var = EventVariable(ident, var_type, size, init)
        elif var_type in [
            VarType.real,
            VarType.realtime,
            VarType.shortreal,
            VarType.real_parameter,
        ]:
            if init is None:
                init = 0.0
            var = RealVariable(ident, var_type, size, cast(RealValue, init))
        elif size == 1:
            if init is None:
                init = "x"
            elif not isinstance(init, (int, bool, str)):
                raise ValueError("scalar init value must be int, bool, str, or None")
            var = ScalarVariable(ident, var_type, size, init)
        elif isinstance(size, tuple):
            if init is None:
                init = tuple("x" * len(size))
            elif not isinstance(init, Sequence):
                raise ValueError("compound init value must be a sequence")
            elif len(init) != len(size):
                raise ValueError("compound init value must be same length as size")
            elif not all(isinstance(v, (int, bool, str)) for v in init):
                raise ValueError("compound init values must be int, bool, or str")
            var = CompoundVectorVariable(ident, var_type, size, tuple(init))
        else:
            if init is None:
                init = "x"
            elif not isinstance(init, (int, bool, str)):
                raise ValueError("vector init value must be int, bool, str, or None")
            var = VectorVariable(ident, var_type, size, init)

        # The branches above narrow init to suit the variable they construct,
        # but that correspondence is not visible to a type checker, so validate
        # through the value the variable is holding rather than through init.
        var._check_value()  # pyright: ignore[reportPrivateUsage]

        # Only alter state after the init value is known to be valid
        self._vars.append(var)
        self._registration.next_var_id += 1
        self._registration.scope_var_strs.setdefault(scope_tuple, []).append(var_str)
        scope_names.add(ref)

        return var

    def register_alias(self, scope: ScopeInput, name: str, var: Variable[Any]) -> None:
        """Register a variable alias.

        The same VCD identifier may be associated with multiple reference names ("$var"
        declarations). This method associates an existing :class:`Variable` instance
        with a different variable scope and/or name. The alias shares the same
        identifier, type, size, and value as the reference variable. Because the
        identifier is shared, calling :meth:`change()` with ``var`` changes the value of
        of all associated reference names.

        :param scope: The hierarchical scope that the variable belongs within.
        :type scope: str or sequence of str
        :param str name: Name of the variable.
        :param Variable var: Existing variable to alias.

        """
        if self._closed:
            raise VCDPhaseError("Cannot register after close().")
        elif self._registration is None:
            raise VCDPhaseError("Cannot register after registration phase.")

        scope_tuple = self._get_scope_tuple(scope)
        scope_names = self._registration.scope_var_names.setdefault(scope_tuple, set())
        if name in scope_names:
            raise KeyError(
                f"Duplicate var {name} in scope {self._scope_sep.join(scope_tuple)}"
            )

        var_size = sum(var.size) if isinstance(var.size, Sequence) else var.size
        var_str = f"$var {var.type} {var_size} {var.ident} {name} $end"
        self._registration.scope_var_strs.setdefault(scope_tuple, []).append(var_str)
        scope_names.add(name)

    def dump_off(self, timestamp: TimeValue) -> None:
        """Suspend dumping to VCD file."""
        if self._closed:
            raise VCDPhaseError("Cannot dump_off() after close()")
        if self._registration is not None:
            self._finalize_registration()
        self._set_timestamp(timestamp)
        if not self._dumping:
            return
        self._dump_timestamp()
        _ = self._ofile.write("$dumpoff\n")
        for var in self._vars:
            val_str = var.dump_off()
            if val_str:
                _ = self._ofile.write(val_str + "\n")
        _ = self._ofile.write("$end\n")
        self._dumping = False

    def dump_on(self, timestamp: TimeValue) -> None:
        """Resume dumping to VCD file."""
        if self._closed:
            raise VCDPhaseError("Cannot dump_on() after close()")
        if self._registration is not None:
            self._finalize_registration()
        self._set_timestamp(timestamp)
        if self._dumping:
            return
        self._dumping = True
        self._dump_timestamp()
        self._dump_values("$dumpon")

    def _dump_values(self, keyword: str) -> None:
        _ = self._ofile.write(keyword + "\n")
        for var in self._vars:
            val_str = var.dump(self._check_values)
            if val_str:
                _ = self._ofile.write(val_str + "\n")
        _ = self._ofile.write("$end\n")

    def _set_timestamp(self, timestamp: TimeValue) -> None:
        if timestamp < self._timestamp:
            raise VCDPhaseError(f"Out of order timestamp: {timestamp}")
        elif timestamp > self._timestamp:
            self._timestamp = int(timestamp)

    def _dump_timestamp(self) -> None:
        if (self._timestamp != self._last_dumped_ts and self._dumping) or (
            self._last_dumped_ts is None
        ):
            self._last_dumped_ts = self._timestamp
            _ = self._ofile.write(f"#{self._timestamp}\n")

    def change(self, var: Variable[Any], timestamp: TimeValue, value: VarValue) -> None:
        """Change variable's value in VCD stream.

        This is the fundamental behavior of a :class:`VCDWriter` instance. Each time a
        variable's value changes, this method should be called.

        The *timestamp* must be in-order relative to timestamps from previous calls to
        :meth:`change()`. It is okay to call :meth:`change()` multiple times with the
        same *timestamp*, but never with a past *timestamp*.

        .. Note::

            :meth:`change()` may be called multiple times before the timestamp
            progresses past the initial timestamp. The last value change for each
            variable will go into the $dumpvars section.

        .. Note::

            Events have no value to include in the $dumpvars section. Events that occur
            at the initial timestamp are instead written immediately after it, once for
            each call to :meth:`change()`.

        :param Variable var: :class:`Variable` instance (i.e. from
                             :meth:`register_var()`).
        :param int timestamp: Current simulation time.
        :param value:
            New value for *var*. For :class:`VectorVariable`, if the variable's *size*
            is a tuple, then *value* must be a tuple of the same arity.

        :raises ValueError: if the value is not valid for *var*.
        :raises VCDPhaseError: if the timestamp is out of order or the
                               :class:`VCDWriter` instance is closed.

        """
        if self._closed:
            raise VCDPhaseError("Cannot change value after close()")

        # Format value early to catch any errors before writing output.
        if value == var.value and var.type != VarType.event:  # pyright: ignore[reportAny]
            val_str = ""
        elif var.__class__ is CompoundVectorVariable:
            # The caller may reuse a mutable sequence, so compare and keep a copy.
            compound = cast(CompoundValue, value)
            value = tuple(compound)
            if value == var.value:  # pyright: ignore[reportAny]
                val_str = ""
            else:
                val_str = var.format_value(compound, self._check_values)
        else:
            val_str = var.format_value(value, self._check_values)

        # Unroll for performance: self._set_timestamp(timestamp)
        if timestamp < self._timestamp:
            raise VCDPhaseError(f"Out of order timestamp: {timestamp}")
        elif timestamp > self._timestamp:
            if self._registration is not None:
                self._finalize_registration()
            self._timestamp = int(timestamp)

        if not val_str:
            return

        var.value = value
        if self._dumping and self._registration is None:
            # Unroll for performance: self._dump_timestamp()
            if self._timestamp != self._last_dumped_ts:
                self._last_dumped_ts = self._timestamp
                _ = self._ofile.write(f"#{self._timestamp}\n{val_str}\n")
            else:
                _ = self._ofile.write(f"{val_str}\n")
        elif self._registration is not None and var.type == VarType.event:
            # The value dump excludes events, so hold on to those that occur before the
            # header is written.
            self._registration.initial_events.append(val_str)

    # The remaining checks below guard against callers that are not themselves
    # type checked, which is why the checker considers them redundant.
    def _get_scope_tuple(self, scope: ScopeInput) -> ScopeTuple:
        if isinstance(scope, str):
            return tuple(scope.split(self._scope_sep))
        if isinstance(scope, Sequence):  # pyright: ignore[reportUnnecessaryIsInstance]
            return tuple(scope)
        else:
            raise TypeError(f"Invalid scope {scope}")  # pyright: ignore[reportUnreachable]

    @classmethod
    def _check_timescale(cls, timescale: TimescaleLike) -> str:
        if isinstance(timescale, Timescale):
            return str(timescale)
        elif isinstance(timescale, (list, tuple)):
            if len(timescale) != 2:
                raise ValueError(f"Invalid timescale {timescale}")  # pyright: ignore[reportUnreachable]
            mag, unit = timescale
            if not isinstance(mag, int) or mag < 1:  # pyright: ignore[reportUnnecessaryIsInstance]
                raise ValueError(f"Invalid timescale magnitude {mag!r}")
            return str(Timescale(mag, TimescaleUnit(unit)))
        elif isinstance(timescale, str):  # pyright: ignore[reportUnnecessaryIsInstance]
            return str(Timescale.from_str(timescale))
        else:
            raise TypeError(f"Invalid timescale type {type(timescale).__name__}")  # pyright: ignore[reportUnreachable]

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self, timestamp: TimeValue | None = None) -> None:
        """Close VCD writer.

        Any buffered VCD data is flushed to the output file. After :meth:`close()`, no
        variable registration or value changes will be accepted.

        :param int timestamp: optional final timestamp to insert into VCD stream.

        .. Note::

            The output file is not automatically closed. It is up to the user to ensure
            the output file is closed after the :class:`VCDWriter` instance is closed.

        """
        if not self._closed:
            self.flush(timestamp)
            self._closed = True

    def flush(self, timestamp: TimeValue | None = None) -> None:
        """Flush any buffered VCD data to output file.

        If the VCD header has not already been written, calling `flush()` will force the
        header to be written thus disallowing any further variable registration.

        :param int timestamp: optional timestamp to insert into VCD stream.

        """
        if self._closed:
            raise VCDPhaseError("Cannot flush() after close()")
        if self._registration is not None:
            self._finalize_registration()
        if timestamp is not None:
            self._set_timestamp(timestamp)
            self._dump_timestamp()
        self._ofile.flush()

    def _gen_header(self, registration: _Registration) -> Generator[str, None, None]:
        for kwname, kwvalue in sorted(registration.header_keywords.items()):
            if not kwvalue:
                continue
            lines = kwvalue.split("\n")
            if len(lines) == 1:
                yield f"{kwname} {lines[0]} $end"
            else:
                yield kwname
                for line in lines:
                    yield "\t" + line
                yield "$end"

        prev_scope: ScopeTuple = ()
        for scope, var_strs in sorted(registration.scope_var_strs.items()):
            for i, (prev, this) in enumerate(zip_longest(prev_scope, scope)):
                if prev != this:
                    for _ in prev_scope[i:]:
                        yield "$upscope $end"

                    for j, name in enumerate(scope[i:]):
                        scope_type = registration.scope_types.get(
                            scope[: i + j + 1], registration.default_scope_type
                        )
                        yield f"$scope {scope_type.value} {name} $end"
                    break
            else:
                assert scope != prev_scope  # pragma no cover

            yield from var_strs

            prev_scope = scope

        for _ in prev_scope:
            yield "$upscope $end"

        yield "$enddefinitions $end"

    def _finalize_registration(self) -> None:
        assert self._registration is not None
        _ = self._ofile.write("\n".join(self._gen_header(self._registration)) + "\n")
        if self._vars:
            self._dump_timestamp()
            self._dump_values("$dumpvars")
        for val_str in self._registration.initial_events:
            _ = self._ofile.write(f"{val_str}\n")
        self._registration = None


ValueType = TypeVar("ValueType")


class Variable(ABC, Generic[ValueType]):
    """VCD variable details needed to call :meth:`VCDWriter.change()`."""

    __slots__: tuple[str, ...] = ("ident", "size", "type", "value")

    def __init__(self, ident: str, type: VarType, size: VariableSize, init: ValueType):
        #: Identifier used in VCD output stream.
        self.ident: str = ident
        #: VCD variable type; one of :const:`VCDWriter.VAR_TYPES`.
        self.type: VarType = type
        #: Size, in bits, of variable.
        self.size: VariableSize = size
        #: Last value of variable.
        self.value: ValueType = init

    @abstractmethod
    def format_value(self, value: ValueType, check: bool = True) -> str:
        """Format value change for use in VCD stream."""

    def _check_value(self) -> None:
        _ = self.format_value(self.value, check=True)

    def dump(self, check: bool = True) -> str | None:
        return self.format_value(self.value, check)

    def dump_off(self) -> str | None:
        return None


class ScalarVariable(Variable[ScalarValue]):
    """One-bit VCD scalar.

    This is a 4-state variable and thus may have values of 0, 1, 'z', or 'x'.

    """

    __slots__: tuple[str, ...] = ()

    @override
    def format_value(self, value: ScalarValue, check: bool = True) -> str:
        """Format scalar value change for VCD stream.

        :param value: 1-bit (4-state) scalar value.
        :type value: str, bool, int, or None
        :raises ValueError: for invalid *value*.
        :returns: string representing value change for use in a VCD stream.

        """
        if isinstance(value, str):
            if check and (len(value) != 1 or value not in "01xzXZ"):
                raise ValueError(f"Invalid scalar value ({value})")
            return value + self.ident
        elif value is None:
            return "z" + self.ident
        elif value:
            return "1" + self.ident
        else:
            return "0" + self.ident

    @override
    def dump_off(self) -> str:
        return "x" + self.ident


class EventVariable(Variable[EventValue]):
    """VCD event variable.

    An event is transient--it only exists at the time it is changed.

    """

    @override
    def format_value(self, value: EventValue, check: bool = True) -> str:
        if value:
            return "1" + self.ident
        else:
            raise ValueError("Invalid event value")

    @override
    def dump(self, check: bool = True) -> str | None:
        return None


# GTKWave ends a token at any character up to and including space, so all of
# those are escaped, as is the backslash that introduces an escape.
_STRING_ESCAPES = {c: f"\\x{c:02x}" for c in range(33)} | {
    9: "\\t",
    10: "\\n",
    13: "\\r",
    92: "\\\\",
}


class StringVariable(Variable[StringValue]):
    """String variable as known by GTKWave.

    Any "string" (character-chain) can be displayed as a change. This type is only
    supported by GTKWave.

    """

    __slots__: tuple[str, ...] = ()

    @override
    def format_value(self, value: StringValue, check: bool = True) -> str:
        """Format scalar value change for VCD stream.

        :param value: a string, str()
        :type value: str
        :raises ValueError: for invalid *value*.
        :returns: string representing value change for use in a VCD stream.

        """
        if value is None:
            value_str = ""
        elif check and not isinstance(value, str):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValueError(f"Invalid string value ({value!r})")  # pyright: ignore[reportUnreachable]
        else:
            value_str = value.translate(_STRING_ESCAPES)
        return f"s{value_str} {self.ident}"


class RealVariable(Variable[RealValue]):
    """Real (IEEE-754 double-precision floating point) variable.

    Values must be numeric and cannot be 'x' or 'z' states.

    """

    __slots__: tuple[str, ...] = ()

    @override
    def format_value(self, value: RealValue, check: bool = True) -> str:
        """Format real value change for VCD stream.

        :param value: Numeric changed value.
        :param type: float or int
        :raises ValueError: for invalid real *value*.
        :returns: string representing value change for use in a VCD stream.

        """
        if (
            not check
            or isinstance(value, (float, int, Real))  # pyright: ignore[reportUnnecessaryIsInstance]
            or (isinstance(value, Number) and not isinstance(value, Complex))  # pyright: ignore[reportUnnecessaryIsInstance]
        ):
            return f"r{value:.16g} {self.ident}"
        else:
            raise ValueError(f"Invalid real value ({value})")  # pyright: ignore[reportUnreachable]


class VectorVariable(Variable[ScalarValue]):
    """Bit vector variable type.

    This is for the various non-scalar and non-real variable types including integer,
    register, wire, etc.

    """

    __slots__: tuple[str, ...] = ()

    # Fixed at construction, so narrowing the base declaration is safe.
    size: int  # pyright: ignore[reportIncompatibleVariableOverride]

    @override
    def format_value(self, value: ScalarValue, check: bool = True) -> str:
        """Format value change for VCD stream.

        :param value: New value for the variable.
        :types value: int, str, or None
        :raises ValueError: for *some* invalid values.

        A *value* of `None` is the same as `'z'`.

        .. Warning::

            If *value* is of type :py:class:`str`, all characters must be one of
            `'01xzXZ'`. For the sake of performance, checking **is not** done to ensure
            value strings only contain conforming characters. Thus it is possible to
            produce invalid VCD streams with invalid string values.

        """
        value_str = _format_scalar_value(value, self.size, check)
        return f"b{value_str} {self.ident}"

    @override
    def dump_off(self) -> str:
        return self.format_value("x", check=False)


class CompoundVectorVariable(Variable[CompoundValue]):
    """Bit vector variable type with a compound size.

    This is for the various non-scalar and non-real variable types including integer,
    register, wire, etc.

    """

    __slots__: tuple[str, ...] = ()

    # Fixed at construction, so narrowing the base declaration is safe.
    size: CompoundSize  # pyright: ignore[reportIncompatibleVariableOverride]

    @override
    def format_value(self, value: CompoundValue, check: bool = True) -> str:
        """Format value change for VCD stream.

        :param value: Sequence of scalar components of the variable's value. The
                      sequence must be the same length as the variable's size tuple.
        :returns: string representing value change for use in a VCD stream.

        """
        if len(value) != len(self.size):
            raise ValueError(
                f"Compound value ({value}) must be length {len(self.size)}"
            )
        # The string is built-up right-to-left in order to minimize/avoid left-extension
        # in the final value string.
        vstr_list: list[str] = []
        vstr_len = 0
        size_sum = 0
        for v, size in zip(reversed(value), reversed(self.size), strict=True):
            vstr = _format_scalar_value(v, size, check)
            if not vstr_list:
                vstr_list.insert(0, vstr)
                vstr_len += len(vstr)
            else:
                leftc = vstr_list[0][0]
                rightc = vstr[0]
                if len(vstr) > 1 or (
                    (rightc != leftc or leftc == "1")
                    and (rightc != "0" or leftc != "1")
                ):
                    extendc = "0" if leftc == "1" else leftc
                    extend_size = size_sum - vstr_len
                    vstr_list.insert(0, extendc * extend_size)
                    vstr_list.insert(0, vstr)
                    vstr_len += extend_size + len(vstr)
            size_sum += size
        value_str = "".join(vstr_list)
        return f"b{value_str} {self.ident}"

    @override
    def dump_off(self) -> str:
        return self.format_value(tuple("x" * len(self.size)), check=False)


def _format_scalar_value(value: ScalarValue, size: int, check: bool) -> str:
    if isinstance(value, int):
        max_val = 1 << size
        if check and (-value > (max_val >> 1) or value >= max_val):
            raise ValueError(f"Value ({value}) not representable in {size} bits")
        if value < 0:
            value += max_val
        return format(value, "b")
    elif value is None:
        return "z"
    else:
        if check and (
            not isinstance(value, str)  # pyright: ignore[reportUnnecessaryIsInstance]
            or len(value) > size
            or any(c not in "01xzXZ-" for c in value)
        ):
            raise ValueError(f"Invalid vector value ({value})")
        return value


def _encode_identifier(v: int) -> str:
    """Encode identifer value into base-94 string."""
    assert v > 0, "identifier codes must be > 0"
    encoded = ""
    while v != 0:
        v -= 1
        encoded += chr((v % 94) + 33)
        v //= 94
    return encoded
