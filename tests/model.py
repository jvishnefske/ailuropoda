"""Reference model of the mapping in docs/mapping.md, independent of the C code.

A message value is a dict keyed by protobuf field name; unset fields are
absent. ``canonical`` returns the bytes the generated encoder must produce
for a value. Scalars are encoded by cbor2; floats use Python's struct module
to find the shortest exact form (cbor2's canonical mode does not always pick
it, e.g. for 65504.0); maps are laid out here in RFC 8949 bytewise key order
(cbor2's canonical mode uses the older length-first order of RFC 7049).
"""

from __future__ import annotations

import math
import struct

import cbor2

from ailuropoda.schema import Cardinality, Field, Kind, Message, Schema, TypeRef


def head(major: int, argument: int) -> bytes:
    """CBOR initial bytes for a major type and its argument, shortest form."""
    if argument < 24:
        return bytes([major << 5 | argument])
    for extra, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
        if argument < 1 << (8 * size):
            return bytes([major << 5 | extra]) + argument.to_bytes(size, "big")
    raise ValueError(argument)


def shortest_float(value: float) -> bytes:
    if math.isnan(value):
        return bytes.fromhex("f97e00")
    for code, initial in ((">e", 0xF9), (">f", 0xFA)):
        try:
            packed = struct.pack(code, value)
        except OverflowError:
            continue
        if struct.unpack(code, packed)[0] == value:
            return bytes([initial]) + packed
    return b"\xfb" + struct.pack(">d", value)


def key_of(field: Field, keys: str):
    return {"number": field.number, "name": field.name, "json": field.json_name}[keys]


def is_zero(type_: TypeRef, value) -> bool:
    if type_.kind in (Kind.FLOAT, Kind.DOUBLE):
        return struct.pack(">d", value) == bytes(8)  # +0.0 only
    return not value


class Model:
    def __init__(self, schema: Schema, keys: str = "number"):
        self.schema = schema
        self.keys = keys

    def message(self, name: str) -> Message:
        return self.schema.messages[name]

    # -- canonical bytes ------------------------------------------------------

    def value(self, type_: TypeRef, value) -> bytes:
        if type_.kind is Kind.MESSAGE:
            return self.canonical(type_.type_name, value)
        if type_.kind in (Kind.FLOAT, Kind.DOUBLE):
            return shortest_float(value)
        return cbor2.dumps(value)

    def present(self, field: Field, value: dict) -> bool:
        if field.cardinality is Cardinality.REQUIRED:
            return True
        if field.name not in value:
            return False
        if field.cardinality in (Cardinality.REPEATED, Cardinality.MAP):
            return len(value[field.name]) > 0
        if field.cardinality is Cardinality.SINGULAR:
            return not is_zero(field.type, value[field.name])
        return True

    def canonical(self, name: str, value: dict) -> bytes:
        entries = []
        for field in self.message(name).fields:
            if not self.present(field, value):
                continue
            item = value[field.name]
            if field.cardinality is Cardinality.REPEATED:
                encoded = head(4, len(item)) + b"".join(self.value(field.type, v) for v in item)
            elif field.cardinality is Cardinality.MAP:
                pairs = sorted((self.value(field.key_type, k), self.value(field.type, v)) for k, v in item.items())
                encoded = head(5, len(pairs)) + b"".join(k + v for k, v in pairs)
            else:
                encoded = self.value(field.type, item)
            entries.append((cbor2.dumps(key_of(field, self.keys)), encoded))
        entries.sort()
        return head(5, len(entries)) + b"".join(k + v for k, v in entries)

    def expected_object(self, name: str, value: dict) -> dict:
        """What a generic CBOR decoder must see in the generated encoder's output."""
        kept = {f.name: value[f.name] for f in self.message(name).fields if self.present(f, value)}
        return self.to_object(name, kept, self.expected_object)

    # -- plain objects for cbor2 ----------------------------------------------

    def to_object(self, name: str, value: dict, nested=None) -> dict:
        """The value as a plain {key: item} object, every given field included."""
        nested = nested or self.to_object

        def convert(type_: TypeRef, item):
            return nested(type_.type_name, item) if type_.kind is Kind.MESSAGE else item

        result = {}
        for field in self.message(name).fields:
            if field.name not in value:
                continue
            item = value[field.name]
            if field.cardinality is Cardinality.REPEATED:
                converted = [convert(field.type, v) for v in item]
            elif field.cardinality is Cardinality.MAP:
                converted = {k: convert(field.type, v) for k, v in item.items()}
            else:
                converted = convert(field.type, item)
            result[key_of(field, self.keys)] = converted
        return result


def same(a, b) -> bool:
    """Equality that treats NaN as equal to NaN and keeps 0.0 and -0.0 apart."""
    if isinstance(a, float) and isinstance(b, float):
        return (math.isnan(a) and math.isnan(b)) or struct.pack(">d", a) == struct.pack(">d", b)
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b
