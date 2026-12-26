"""C back end: schema IR -> C types and TinyCBOR encoders/decoders.

The mapping implemented here is specified in docs/mapping.md.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from . import __version__
from .schema import Cardinality, Enum, Field, File, Kind, Message, Schema, SchemaError, TypeRef

KEY_MODES = ("number", "name", "json")

RUNTIME_DIR = Path(__file__).parent / "runtime"
TEMPLATE_DIR = Path(__file__).parent / "templates"
RUNTIME_FILES = ("ailuropoda_cbor.h", "ailuropoda_cbor.c")

# C and C++ keywords: a field with one of these names gets a trailing underscore.
RESERVED_WORDS = frozenset(
    """
    alignas alignof and and_eq asm auto bitand bitor bool break case catch char char8_t char16_t
    char32_t class compl concept const consteval constexpr constinit const_cast continue co_await
    co_return co_yield decltype default delete do double dynamic_cast else enum explicit export
    extern false float for friend goto if inline int long mutable namespace new noexcept not not_eq
    nullptr operator or or_eq private protected public register reinterpret_cast requires restrict
    return short signed sizeof static static_assert static_cast struct switch template this
    thread_local throw true try typedef typeid typename typeof union unsigned using virtual void
    volatile wchar_t while xor xor_eq
    """.split()
)

_C_TYPES = {
    Kind.INT32: "int32_t",
    Kind.INT64: "int64_t",
    Kind.UINT32: "uint32_t",
    Kind.UINT64: "uint64_t",
    Kind.FLOAT: "float",
    Kind.DOUBLE: "double",
    Kind.BOOL: "bool",
}

_CHECK = ["if (err != CborNoError) {", "    return err;", "}"]


def _indent(lines: list[str], levels: int = 1) -> list[str]:
    return ["    " * levels + line if line else line for line in lines]


def member_name(name: str) -> str:
    return f"{name}_" if name in RESERVED_WORDS else name


def output_stem(proto_name: str) -> str:
    """demo/person.proto -> demo/person.cbor"""
    stem = proto_name[: -len(".proto")] if proto_name.endswith(".proto") else proto_name
    return f"{stem}.cbor"


def c_string_literal(data: bytes) -> str:
    plain = set(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 _-.,:;/+*=()[]{}<>!@#$%^&|~")
    return '"' + "".join(chr(b) if b in plain else f"\\{b:03o}" for b in data) + '"'


class CGenerator:
    def __init__(self, schema: Schema, keys: str = "number"):
        if keys not in KEY_MODES:
            raise SchemaError(f"unknown key mode {keys!r}: expected one of {', '.join(KEY_MODES)}")
        self.schema = schema
        self.keys = keys
        self.env = Environment(
            loader=FileSystemLoader(TEMPLATE_DIR),
            autoescape=select_autoescape(["html", "htm", "xml"]),
            keep_trailing_newline=True,
            trim_blocks=True,
            undefined=StrictUndefined,
        )

    # -- files ----------------------------------------------------------------

    def generate(self, cmake: bool = True) -> dict[str, str]:
        """Return {relative output path: content} for every file marked ``generate``."""
        outputs: dict[str, str] = {}
        sources = []
        for file in self.schema.files.values():
            if not file.generate:
                continue
            stem = output_stem(file.name)
            outputs[f"{stem}.h"] = self._header(file)
            outputs[f"{stem}.c"] = self._source(file)
            sources.append(f"{stem}.c")
        for name in RUNTIME_FILES:
            outputs[name] = (RUNTIME_DIR / name).read_text()
        if cmake:
            template = self.env.get_template("CMakeLists.txt.jinja")
            outputs["CMakeLists.txt"] = template.render(version=__version__, sources=sorted(sources))
        return outputs

    def _header(self, file: File) -> str:
        blocks = [self._enum(enum) for enum in file.enums]
        blocks += [self._struct(message) for message in file.messages]
        prototypes = []
        for enum in file.enums:
            prototypes.append(f"bool {enum.c_name}_is_valid(int32_t value);")
        for message in file.messages:
            name = message.c_name
            prototypes += [
                "",
                f"/* {message.full_name} */",
                f"void init_{name}({name} *msg);",
                f"CborError encode_{name}(const {name} *msg, CborEncoder *encoder);",
                f"CborError decode_{name}({name} *msg, CborValue *it);",
            ]
        for name, reason in file.omitted:
            prototypes += ["", f"/* {name} is not generated: {reason} */"]
        blocks.append("\n".join(prototypes).strip())
        return self.env.get_template("header.h.jinja").render(
            version=__version__,
            file=file,
            keys=self.keys,
            guard="AILUROPODA_" + re.sub(r"\W", "_", output_stem(file.name)).upper() + "_H",
            includes=[f"{output_stem(d)}.h" for d in file.dependencies],
            blocks=[b for b in blocks if b],
        )

    def _source(self, file: File) -> str:
        blocks = [self._enum_validator(enum) for enum in file.enums]
        for message in file.messages:
            blocks += [self._init(message), self._encoder(message), self._decoder(message)]
        return self.env.get_template("source.c.jinja").render(
            version=__version__,
            file=file,
            header=f"{output_stem(file.name)}.h",
            blocks=blocks,
        )

    # -- types ----------------------------------------------------------------

    def _type_name(self, type_: TypeRef) -> str:
        if type_.kind is Kind.ENUM:
            return self.schema.enums[type_.type_name].c_name
        if type_.kind is Kind.MESSAGE:
            return self.schema.messages[type_.type_name].c_name
        return _C_TYPES[type_.kind]

    def _declaration(self, type_: TypeRef, name: str, dims: str = "") -> str:
        if type_.kind is Kind.STRING:
            return f"char {name}{dims}[{type_.max_length + 1}];"
        if type_.kind is Kind.BYTES:
            return f"struct {{ size_t size; uint8_t bytes[{type_.max_size}]; }} {name}{dims};"
        return f"{self._type_name(type_)} {name}{dims};"

    def _enum(self, enum: Enum) -> str:
        lines = [f"typedef enum {enum.c_name} {{"]
        lines += [f"    {enum.c_name}_{value.name} = {_int_literal(value.number)}," for value in enum.values]
        lines[-1] = lines[-1].rstrip(",")
        lines.append(f"}} {enum.c_name};")
        return "\n".join(lines)

    def _enum_validator(self, enum: Enum) -> str:
        lines = [f"bool {enum.c_name}_is_valid(int32_t value)", "{", "    switch (value) {"]
        for number in sorted({value.number for value in enum.values}):
            lines.append(f"    case {_int_literal(number)}:")
        lines += ["        return true;", "    default:", "        return false;", "    }", "}"]
        return "\n".join(lines)

    def _case(self, message: Message, oneof: str, member: str) -> str:
        return f"{message.c_name}_{oneof}_{member}"

    def _struct(self, message: Message) -> str:
        lines: list[str] = []
        for oneof in message.oneofs:
            lines.append(f"typedef enum {self._case(message, oneof.name, 'case')} {{")
            lines.append(f"    {self._case(message, oneof.name, 'NOT_SET')} = 0,")
            lines += [f"    {self._case(message, oneof.name, f.name)} = {f.number}," for f in oneof.fields]
            lines[-1] = lines[-1].rstrip(",")
            lines += [f"}} {self._case(message, oneof.name, 'case')};", ""]

        members: list[str] = []
        body: list[str] = []
        oneofs = {oneof.name: oneof for oneof in message.oneofs}
        for field in message.fields:
            name = member_name(field.name)
            if field.cardinality is Cardinality.ONEOF:
                oneof = oneofs.pop(field.oneof, None)
                if oneof is None:
                    continue  # the union was emitted with its first member
                union = member_name(oneof.name)
                members += [f"which_{oneof.name}", union]
                body.append(f"{self._case(message, oneof.name, 'case')} which_{oneof.name};")
                body.append("union {")
                body += [f"    {self._declaration(f.type, member_name(f.name))}" for f in oneof.fields]
                body.append(f"}} {union};")
            elif field.cardinality is Cardinality.OPTIONAL:
                members += [f"has_{field.name}", name]
                body += [f"bool has_{field.name};", self._declaration(field.type, name)]
            elif field.cardinality is Cardinality.REPEATED:
                members += [f"{field.name}_count", name]
                body.append(f"size_t {field.name}_count;")
                body.append(self._declaration(field.type, name, f"[{field.max_count}]"))
            elif field.cardinality is Cardinality.MAP:
                members += [f"{field.name}_count", name]
                body.append(f"size_t {field.name}_count;")
                body.append("struct {")
                body.append(f"    {self._declaration(field.key_type, 'key')}")
                body.append(f"    {self._declaration(field.type, 'value')}")
                body.append(f"}} {name}[{field.max_count}];")
            else:
                members.append(name)
                body.append(self._declaration(field.type, name))
        for name in sorted({m for m in members if members.count(m) > 1}):
            raise SchemaError(f"{message.full_name}: two fields map to the C member name {name}; rename one of them")
        if not body:
            body.append("char dummy_field; /* C has no empty structs */")
        lines += [f"typedef struct {message.c_name} {{", *_indent(body), f"}} {message.c_name};"]
        return "\n".join(lines)

    # -- keys -----------------------------------------------------------------

    def _key(self, field: Field) -> int | str:
        if self.keys == "number":
            return field.number
        return field.name if self.keys == "name" else field.json_name

    def _fields_in_key_order(self, message: Message) -> list[Field]:
        """RFC 8949 deterministic order: ascending numbers; text by length, then bytes."""
        if self.keys == "number":
            return sorted(message.fields, key=lambda f: f.number)
        keys = [self._key(f) for f in message.fields]
        for key in sorted({k for k in keys if keys.count(k) > 1}):
            raise SchemaError(f"{message.full_name}: two fields map to the CBOR key {key!r}")
        return sorted(message.fields, key=lambda f: (len(self._key(f).encode()), self._key(f).encode()))

    def _encode_key(self, field: Field, encoder: str) -> list[str]:
        key = self._key(field)
        if isinstance(key, int):
            return [f"err = cbor_encode_uint({encoder}, {key}u);", *_CHECK]
        data = key.encode()
        return [f"err = cbor_encode_text_string({encoder}, {c_string_literal(data)}, {len(data)});", *_CHECK]

    # -- values ---------------------------------------------------------------

    def _access(self, field: Field) -> str:
        if field.cardinality is Cardinality.ONEOF:
            return f"msg->{member_name(field.oneof)}.{member_name(field.name)}"
        return f"msg->{member_name(field.name)}"

    def _encode_value(self, type_: TypeRef, value: str, encoder: str) -> list[str]:
        kind = type_.kind
        if kind in (Kind.INT32, Kind.INT64):
            call = f"cbor_encode_int({encoder}, (int64_t){value})"
        elif kind in (Kind.UINT32, Kind.UINT64):
            call = f"cbor_encode_uint({encoder}, (uint64_t){value})"
        elif kind is Kind.FLOAT:
            call = f"ailuropoda_encode_float({encoder}, {value})"
        elif kind is Kind.DOUBLE:
            call = f"ailuropoda_encode_double({encoder}, {value})"
        elif kind is Kind.BOOL:
            call = f"cbor_encode_boolean({encoder}, {value})"
        elif kind is Kind.STRING:
            call = f"ailuropoda_encode_text({encoder}, {value}, sizeof({value}))"
        elif kind is Kind.BYTES:
            call = f"ailuropoda_encode_bytes({encoder}, {value}.bytes, {value}.size, sizeof({value}.bytes))"
        elif kind is Kind.ENUM:
            return [
                f"if (!{self._type_name(type_)}_is_valid((int32_t){value})) {{",
                "    return CborErrorImproperValue;",
                "}",
                f"err = cbor_encode_int({encoder}, (int64_t){value});",
                *_CHECK,
            ]
        else:
            call = f"encode_{self._type_name(type_)}(&{value}, {encoder})"
        return [f"err = {call};", *_CHECK]

    def _decode_value(self, type_: TypeRef, target: str, it: str) -> list[str]:
        kind = type_.kind
        if kind is Kind.STRING:
            call = f"ailuropoda_decode_text({it}, {target}, sizeof({target}))"
        elif kind is Kind.BYTES:
            call = f"ailuropoda_decode_bytes({it}, {target}.bytes, sizeof({target}.bytes), &{target}.size)"
        elif kind is Kind.ENUM:
            name = self._type_name(type_)
            return [
                "{",
                "    int32_t number;",
                f"    err = ailuropoda_decode_int32({it}, &number);",
                *_indent(_CHECK),
                f"    if (!{name}_is_valid(number)) {{",
                "        return CborErrorImproperValue;",
                "    }",
                f"    {target} = ({name})number;",
                "}",
            ]
        elif kind is Kind.MESSAGE:
            call = f"decode_{self._type_name(type_)}(&{target}, {it})"
        else:
            call = f"ailuropoda_decode_{kind.value}({it}, &{target})"
        return [f"err = {call};", *_CHECK]

    @staticmethod
    def _is_set(type_: TypeRef, value: str) -> str:
        """Condition under which a field without presence is encoded."""
        kind = type_.kind
        if kind is Kind.FLOAT:
            return f"!ailuropoda_float_is_zero({value})"
        if kind is Kind.DOUBLE:
            return f"!ailuropoda_double_is_zero({value})"
        if kind is Kind.BOOL:
            return value
        if kind is Kind.STRING:
            return f"{value}[0] != '\\0'"
        if kind is Kind.BYTES:
            return f"{value}.size != 0"
        return f"{value} != 0"

    @staticmethod
    def _key_less(type_: TypeRef, a: str, b: str) -> str:
        if type_.kind in (Kind.INT32, Kind.INT64):
            return f"ailuropoda_key_less_int((int64_t){a}, (int64_t){b})"
        if type_.kind is Kind.STRING:
            return f"ailuropoda_key_less_text({a}, sizeof({a}), {b}, sizeof({b}))"
        if type_.kind is Kind.BOOL:
            return f"(!{a} && {b})"
        return f"({a} < {b})"

    @staticmethod
    def _key_equal(type_: TypeRef, a: str, b: str) -> str:
        if type_.kind is Kind.STRING:
            return f"strcmp({a}, {b}) == 0"
        return f"{a} == {b}"

    # -- init -----------------------------------------------------------------

    def _init(self, message: Message) -> str:
        lines = [f"void init_{message.c_name}({message.c_name} *msg)", "{", "    memset(msg, 0, sizeof(*msg));"]
        for field in message.fields:
            if field.cardinality in (Cardinality.REPEATED, Cardinality.MAP, Cardinality.ONEOF):
                continue
            target = self._access(field)
            if field.type.kind is Kind.MESSAGE:
                lines.append(f"    init_{self._type_name(field.type)}(&{target});")
            elif field.default is not None:
                lines += _indent(self._assign_default(field, target))
        lines.append("}")
        return "\n".join(lines)

    def _assign_default(self, field: Field, target: str) -> list[str]:
        kind, default = field.type.kind, field.default
        if kind is Kind.STRING:
            data = default.encode()
            return [f"memcpy({target}, {c_string_literal(data)}, {len(data) + 1});"]
        if kind is Kind.BYTES:
            return [
                f"memcpy({target}.bytes, {c_string_literal(default)}, {len(default)});",
                f"{target}.size = {len(default)};",
            ]
        if kind is Kind.ENUM:
            enum = self.schema.enums[field.type.type_name]
            value = next(v for v in enum.values if v.number == default)
            return [f"{target} = {enum.c_name}_{value.name};"]
        if kind is Kind.BOOL:
            return [f"{target} = true;"]
        if kind in (Kind.FLOAT, Kind.DOUBLE):
            return [f"{target} = {_float_literal(default, kind)};"]
        return [f"{target} = {_int_literal(default, kind)};"]

    # -- encoder --------------------------------------------------------------

    def _encoder(self, message: Message) -> str:
        fields = self._fields_in_key_order(message)
        count: list[str] = []
        body: list[str] = []
        for oneof in message.oneofs:
            count.append(f"switch (msg->which_{oneof.name}) {{")
            count.append(f"case {self._case(message, oneof.name, 'NOT_SET')}:")
            count.append("    break;")
            count += [f"case {self._case(message, oneof.name, f.name)}:" for f in oneof.fields]
            count += ["    ++count;", "    break;", "default:", "    return CborErrorImproperValue;", "}"]
        for field in fields:
            value = self._access(field)
            name = field.name
            key = self._encode_key(field, "&map")
            if field.cardinality is Cardinality.REQUIRED:
                count.append("++count;")
                body += [*key, *self._encode_value(field.type, value, "&map")]
                continue
            if field.cardinality is Cardinality.ONEOF:
                condition = f"msg->which_{field.oneof} == {self._case(message, field.oneof, name)}"
                block = [*key, *self._encode_value(field.type, value, "&map")]
            elif field.cardinality is Cardinality.REPEATED:
                condition = f"msg->{name}_count != 0"
                count += [f"if (msg->{name}_count > {field.max_count}) {{", "    return CborErrorTooManyItems;", "}"]
                block = self._encode_repeated(field, key)
            elif field.cardinality is Cardinality.MAP:
                condition = f"msg->{name}_count != 0"
                count += [f"if (msg->{name}_count > {field.max_count}) {{", "    return CborErrorTooManyItems;", "}"]
                block = self._encode_map(field, key)
            else:
                if field.cardinality is Cardinality.OPTIONAL:
                    condition = f"msg->has_{name}"
                else:
                    condition = self._is_set(field.type, value)
                block = [*key, *self._encode_value(field.type, value, "&map")]
            if field.cardinality is not Cardinality.ONEOF:
                count += [f"if ({condition}) {{", "    ++count;", "}"]
            body += [f"if ({condition}) {{", *_indent(block), "}"]

        lines = [
            f"CborError encode_{message.c_name}(const {message.c_name} *msg, CborEncoder *encoder)",
            "{",
            "    CborEncoder map;",
            "    CborError err;",
            "    size_t count = 0;",
            *(["    (void)msg;"] if not message.fields else []),
            *_indent(count),
            "    err = cbor_encoder_create_map(encoder, &map, count);",
            *_indent(_CHECK),
            *_indent(body),
            "    return cbor_encoder_close_container(encoder, &map);",
            "}",
        ]
        return "\n".join(lines)

    def _encode_repeated(self, field: Field, key: list[str]) -> list[str]:
        value = self._access(field)
        count = f"msg->{field.name}_count"
        return [
            "CborEncoder array;",
            "size_t i;",
            *key,
            f"err = cbor_encoder_create_array(&map, &array, {count});",
            *_CHECK,
            f"for (i = 0; i < {count}; ++i) {{",
            *_indent(self._encode_value(field.type, f"{value}[i]", "&array")),
            "}",
            "err = cbor_encoder_close_container(&map, &array);",
            *_CHECK,
        ]

    def _encode_map(self, field: Field, key: list[str]) -> list[str]:
        """Entries are written in deterministic key order without sorting in place."""
        value = self._access(field)
        count = f"msg->{field.name}_count"
        after_last = self._key_less(field.key_type, f"{value}[last].key", f"{value}[i].key")
        before_best = self._key_less(field.key_type, f"{value}[i].key", f"{value}[best].key")
        return [
            "CborEncoder entries;",
            "size_t emitted;",
            "size_t last = 0;",
            *key,
            f"err = cbor_encoder_create_map(&map, &entries, {count});",
            *_CHECK,
            f"for (emitted = 0; emitted < {count}; ++emitted) {{",
            f"    size_t best = {count};",
            "    size_t i;",
            f"    for (i = 0; i < {count}; ++i) {{",
            f"        if (emitted != 0 && !{after_last}) {{",
            "            continue;",
            "        }",
            f"        if (best == {count} || {before_best}) {{",
            "            best = i;",
            "        }",
            "    }",
            f"    if (best == {count}) {{",
            "        return CborErrorMapKeysNotUnique;",
            "    }",
            *_indent(self._encode_value(field.key_type, f"{value}[best].key", "&entries")),
            *_indent(self._encode_value(field.type, f"{value}[best].value", "&entries")),
            "    last = best;",
            "}",
            "err = cbor_encoder_close_container(&map, &entries);",
            *_CHECK,
        ]

    # -- decoder --------------------------------------------------------------

    def _decoder(self, message: Message) -> str:
        head = [
            f"CborError decode_{message.c_name}({message.c_name} *msg, CborValue *it)",
            "{",
            "    CborValue map;",
            "    CborError err;",
        ]
        enter = [
            f"    init_{message.c_name}(msg);",
            "    if (!cbor_value_is_map(it)) {",
            "        return ailuropoda_type_error(it);",
            "    }",
            "    err = cbor_value_enter_container(it, &map);",
            *_indent(_CHECK),
        ]
        skip_value = ["err = ailuropoda_skip(&map);", *_CHECK]
        skip_entry = [*skip_value, *skip_value, "continue;"]
        leave = ["    return cbor_value_leave_container(it, &map);", "}"]
        if not message.fields:
            loop = ["while (!cbor_value_at_end(&map)) {", *_indent(skip_entry[:-1]), "}"]
            return "\n".join([*head, *enter, *_indent(loop), *leave])

        seen: dict[str, int] = {}
        cases: list[tuple[Field, list[str]]] = []
        for field in self._fields_in_key_order(message):
            slot = f"oneof {field.oneof}" if field.cardinality is Cardinality.ONEOF else field.name
            index = seen.setdefault(slot, len(seen))
            block = [
                f"if (seen[{index}]) {{",
                "    return CborErrorDuplicateObjectKeys;",
                "}",
                f"seen[{index}] = true;",
                *self._decode_field(message, field),
            ]
            cases.append((field, block))
        required = [
            line
            for field in message.fields
            if field.cardinality is Cardinality.REQUIRED
            for line in (f"if (!seen[{seen[field.name]}]) {{", "    return CborErrorTooFewItems;", "}")
        ]

        if self.keys == "number":
            loop = [
                "while (!cbor_value_at_end(&map)) {",
                "    uint64_t key;",
                "    if (!cbor_value_is_unsigned_integer(&map)) {",
                *_indent(skip_entry, 2),
                "    }",
                "    cbor_value_get_raw_integer(&map, &key);",
                "    err = cbor_value_advance_fixed(&map);",
                *_indent(_CHECK),
                "    switch (key) {",
            ]
            for field, block in cases:
                loop += [f"    case {field.number}u: {{", *_indent(block, 2), "        break;", "    }"]
            loop += ["    default:", *_indent(skip_value, 2), "        break;", "    }", "}"]
        else:
            longest = max(len(self._key(f).encode()) for f in message.fields)
            loop = [
                "while (!cbor_value_at_end(&map)) {",
                f"    char key[{longest}];",
                "    size_t length;",
                "    if (!cbor_value_is_text_string(&map)) {",
                *_indent(skip_entry, 2),
                "    }",
                "    err = ailuropoda_decode_text_key(&map, key, sizeof(key), &length);",
                *_indent(_CHECK),
            ]
            keyword = "if"
            for field, block in cases:
                data = self._key(field).encode()
                test = f"length == {len(data)} && memcmp(key, {c_string_literal(data)}, {len(data)}) == 0"
                loop += [f"    {keyword} ({test}) {{", *_indent(block, 2)]
                keyword = "} else if"
            loop += ["    } else {", *_indent(skip_value, 2), "    }", "}"]

        return "\n".join(
            [
                *head,
                f"    bool seen[{len(seen)}] = {{false}};",
                *enter,
                *_indent(loop),
                "    err = cbor_value_leave_container(it, &map);",
                *_indent(_CHECK),
                *_indent(required),
                "    return CborNoError;",
                "}",
            ]
        )

    def _decode_field(self, message: Message, field: Field) -> list[str]:
        target = self._access(field)
        name = field.name
        if field.cardinality is Cardinality.ONEOF:
            return [
                f"msg->which_{field.oneof} = {self._case(message, field.oneof, name)};",
                *self._decode_value(field.type, target, "&map"),
            ]
        if field.cardinality is Cardinality.OPTIONAL:
            return [*self._decode_value(field.type, target, "&map"), f"msg->has_{name} = true;"]
        if field.cardinality is Cardinality.REPEATED:
            count = f"msg->{name}_count"
            return [
                "CborValue array;",
                "if (!cbor_value_is_array(&map)) {",
                "    return ailuropoda_type_error(&map);",
                "}",
                "err = cbor_value_enter_container(&map, &array);",
                *_CHECK,
                "while (!cbor_value_at_end(&array)) {",
                f"    if ({count} >= {field.max_count}) {{",
                "        return CborErrorTooManyItems;",
                "    }",
                *_indent(self._decode_value(field.type, f"{target}[{count}]", "&array")),
                f"    ++{count};",
                "}",
                "err = cbor_value_leave_container(&map, &array);",
                *_CHECK,
            ]
        if field.cardinality is Cardinality.MAP:
            count = f"msg->{name}_count"
            same = self._key_equal(field.key_type, f"{target}[i].key", f"{target}[{count}].key")
            return [
                "CborValue entries;",
                "if (!cbor_value_is_map(&map)) {",
                "    return ailuropoda_type_error(&map);",
                "}",
                "err = cbor_value_enter_container(&map, &entries);",
                *_CHECK,
                "while (!cbor_value_at_end(&entries)) {",
                "    size_t i;",
                f"    if ({count} >= {field.max_count}) {{",
                "        return CborErrorTooManyItems;",
                "    }",
                *_indent(self._decode_value(field.key_type, f"{target}[{count}].key", "&entries")),
                f"    for (i = 0; i < {count}; ++i) {{",
                f"        if ({same}) {{",
                "            return CborErrorDuplicateObjectKeys;",
                "        }",
                "    }",
                *_indent(self._decode_value(field.type, f"{target}[{count}].value", "&entries")),
                f"    ++{count};",
                "}",
                "err = cbor_value_leave_container(&map, &entries);",
                *_CHECK,
            ]
        return self._decode_value(field.type, target, "&map")


def _int_literal(value: int, kind: Kind = Kind.INT32) -> str:
    if kind is Kind.UINT32:
        return f"{value}u"
    if kind is Kind.UINT64:
        return f"UINT64_C({value})"
    if kind is Kind.INT64:
        return "INT64_MIN" if value == -(2**63) else f"INT64_C({value})"
    return "INT32_MIN" if value == -(2**31) else str(value)


def _float_literal(value: float, kind: Kind) -> str:
    if math.isnan(value):
        return "NAN"
    if math.isinf(value):
        return "INFINITY" if value > 0 else "-INFINITY"
    return value.hex() + ("f" if kind is Kind.FLOAT else "")


def generate(schema: Schema, keys: str = "number", cmake: bool = True) -> dict[str, str]:
    return CGenerator(schema, keys).generate(cmake)
