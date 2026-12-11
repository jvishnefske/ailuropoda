"""Property tests: random valid messages and mutated bytes through the C decoder.

The harness runs under AddressSanitizer and UBSan and decodes into a heap
block of exactly sizeof(T), so any out-of-bounds access or undefined
behaviour aborts it and fails the test.
"""

from __future__ import annotations

import random

import cbor2
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from ailuropoda.schema import Cardinality, Kind
from model import Model
from samples import SAMPLES

FUZZED = sorted(SAMPLES)
SETTINGS = settings(max_examples=200, deadline=None, suppress_health_check=list(HealthCheck), database=None)

_INTEGERS = {
    Kind.INT32: st.integers(-(2**31), 2**31 - 1),
    Kind.INT64: st.integers(-(2**63), 2**63 - 1),
    Kind.UINT32: st.integers(0, 2**32 - 1),
    Kind.UINT64: st.integers(0, 2**64 - 1),
}
_TEXT = st.text(st.characters(exclude_categories=["Cs"], exclude_characters="\0"))


def _fit(text: str, max_length: int) -> str:
    while len(text.encode()) > max_length:
        text = text[:-1]
    return text


def values(schema, type_):
    """Strategy for one value of ``type_`` within its capacity."""
    kind = type_.kind
    if kind in _INTEGERS:
        return _INTEGERS[kind]
    if kind is Kind.FLOAT:
        return st.floats(width=32)
    if kind is Kind.DOUBLE:
        return st.floats()
    if kind is Kind.BOOL:
        return st.booleans()
    if kind is Kind.STRING:
        return _TEXT.map(lambda text: _fit(text, type_.max_length))
    if kind is Kind.BYTES:
        return st.binary(max_size=type_.max_size)
    if kind is Kind.ENUM:
        return st.sampled_from(sorted({v.number for v in schema.enums[type_.type_name].values}))
    return messages(schema, type_.type_name)


def messages(schema, name):
    """Strategy for a message value: {field name: value}, unset fields absent."""
    message = schema.messages[name]

    @st.composite
    def strategy(draw):
        value = {}
        for oneof in message.oneofs:
            member = draw(st.none() | st.sampled_from(range(len(oneof.fields))))
            if member is not None:
                value[oneof.fields[member].name] = draw(values(schema, oneof.fields[member].type))
        for field in message.fields:
            if field.cardinality is Cardinality.ONEOF:
                continue
            if field.cardinality is not Cardinality.REQUIRED and not draw(st.booleans()):
                continue
            element = values(schema, field.type)
            if field.cardinality is Cardinality.REPEATED:
                value[field.name] = draw(st.lists(element, max_size=field.max_count))
            elif field.cardinality is Cardinality.MAP:
                keys = values(schema, field.key_type)
                value[field.name] = draw(st.dictionaries(keys, element, max_size=field.max_count))
            else:
                value[field.name] = draw(element)
        return value

    return strategy()


def shuffled(obj, rng: random.Random):
    """Reorder every map and sprinkle in unknown keys: decoders must not care."""
    if isinstance(obj, list):
        return [shuffled(item, rng) for item in obj]
    if not isinstance(obj, dict):
        return obj
    items = [(key, shuffled(item, rng)) for key, item in obj.items()]
    rng.shuffle(items)
    return dict(items)


def with_unknown_keys(obj: dict, rng: random.Random, keys: str) -> dict:
    extra = {}
    for _ in range(rng.randrange(3)):
        key = rng.choice([5000 + rng.randrange(100), -1 - rng.randrange(100), "unknown_" + str(rng.randrange(100))])
        extra[key] = rng.choice([None, 1, "text", [1, [2]], {"a": {"b": b"c"}}, 1.5, cbor2.CBORTag(42, [1])])
    items = [*obj.items(), *extra.items()]
    rng.shuffle(items)
    return dict(items)


@pytest.mark.parametrize("keys", ["number", "name"])
@pytest.mark.parametrize("name", FUZZED)
def test_random_valid_messages_round_trip(build, keys, name):
    built = build(keys)
    model = Model(built.schema, keys)

    @SETTINGS
    @given(value=messages(built.schema, name), rng=st.randoms(use_true_random=False))
    def check(value, rng):
        obj = with_unknown_keys(shuffled(model.to_object(name, value), rng), rng, keys)
        wire = cbor2.dumps(obj)
        result = built.transcode(name, wire)
        assert result.ok, (result, wire.hex())
        assert result.consumed == len(wire)
        assert result.output == model.canonical(name, value), (result.output.hex(), wire.hex())

    check()


def mutate(data: bytes, rng: random.Random) -> bytes:
    mutated = bytearray(data)
    for _ in range(rng.randrange(1, 4)):
        choice = rng.randrange(5)
        position = rng.randrange(len(mutated) + 1)
        if choice == 0 and mutated:
            mutated[position % len(mutated)] ^= 1 << rng.randrange(8)
        elif choice == 1 and mutated:
            mutated[position % len(mutated)] = rng.randrange(256)
        elif choice == 2:
            mutated.insert(position, rng.randrange(256))
        elif choice == 3 and mutated:
            del mutated[position % len(mutated)]
        else:
            del mutated[position:]
    return bytes(mutated)


@pytest.mark.parametrize("keys", ["number", "name"])
@pytest.mark.parametrize("name", FUZZED)
def test_mutated_bytes_never_break_the_decoder(build, keys, name):
    built = build(keys)
    model = Model(built.schema, keys)

    @SETTINGS
    @given(value=messages(built.schema, name), rng=st.randoms(use_true_random=False))
    def check(value, rng):
        wire = mutate(model.canonical(name, value), rng)
        result = built.transcode(name, wire)  # raises if the sanitized harness dies
        if result.decode_error == 0:
            assert result.encode_error == 0, (wire.hex(), result)  # what decodes can be encoded
            # whatever was accepted re-encodes to well-formed CBOR that is a fixed point
            cbor2.loads(result.output)
            again = built.transcode(name, result.output)
            assert again.ok and again.output == result.output, (wire.hex(), result.output.hex())

    check()


@given(data=st.binary(max_size=64))
@settings(max_examples=2000, deadline=None, suppress_health_check=list(HealthCheck), database=None)
def test_arbitrary_bytes_never_break_the_decoder(number_build, data):
    for name in ("demo.Scalars", "demo.Maps", "demo.Repeats", "demo.Outer", "legacy.v1.Record"):
        result = number_build.transcode(name, data)
        if result.ok:
            assert number_build.transcode(name, result.output).output == result.output
