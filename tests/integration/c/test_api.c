/* Hand-written C user of the generated API (field-number keys).
 *
 * Fills structs the way an application would, encodes them, decodes the
 * bytes into a second struct and compares every member. Also covers what
 * only C can reach: proto2 defaults, and structs that hold invalid values.
 * Built with -Wall -Wextra -Werror under ASan and UBSan by test_c_api.py.
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "editions.cbor.h"
#include "kitchen.cbor.h"
#include "legacy.cbor.h"

static int failures;

#define CHECK(condition) \
    do { \
        if (!(condition)) { \
            fprintf(stderr, "%s:%d: CHECK(%s) failed\n", __FILE__, __LINE__, #condition); \
            ++failures; \
        } \
    } while (0)

/* Encode with encode_<T>, decode the bytes into *out with decode_<T>. */
#define ROUND_TRIP(T, in, out) \
    do { \
        uint8_t buffer_[512]; \
        CborEncoder encoder_; \
        CborParser parser_; \
        CborValue it_; \
        size_t size_; \
        cbor_encoder_init(&encoder_, buffer_, sizeof(buffer_), 0); \
        CHECK(encode_##T((in), &encoder_) == CborNoError); \
        size_ = cbor_encoder_get_buffer_size(&encoder_, buffer_); \
        CHECK(cbor_parser_init(buffer_, size_, 0, &parser_, &it_) == CborNoError); \
        memset((out), 0x5a, sizeof(*(out))); \
        CHECK(decode_##T((out), &it_) == CborNoError); \
        CHECK(cbor_value_get_next_byte(&it_) == buffer_ + size_); \
    } while (0)

#define ENCODE_ERROR(T, in) encode_error_(buffer, sizeof(buffer), (in), enc_##T)
#define WRAP(T) \
    static CborError enc_##T(const void *msg, CborEncoder *encoder) { return encode_##T((const T *)msg, encoder); }
WRAP(demo_Scalars)
WRAP(demo_Repeats)
WRAP(demo_Maps)
WRAP(demo_Choice)

static CborError encode_error_(uint8_t *buffer, size_t size, const void *msg,
                               CborError (*encode)(const void *, CborEncoder *))
{
    CborEncoder encoder;
    cbor_encoder_init(&encoder, buffer, size, 0);
    return encode(msg, &encoder);
}

static void test_scalars(void)
{
    demo_Scalars in;
    demo_Scalars out;
    init_demo_Scalars(&in);
    CHECK(sizeof(in.f_string) == 17);
    CHECK(sizeof(in.f_bytes.bytes) == 8);
    in.f_int32 = INT32_MIN;
    in.f_int64 = INT64_MAX;
    in.f_uint32 = UINT32_MAX;
    in.f_uint64 = UINT64_MAX;
    in.f_sint32 = -1;
    in.f_sint64 = INT64_MIN;
    in.f_fixed32 = 7;
    in.f_fixed64 = 8;
    in.f_sfixed32 = -9;
    in.f_sfixed64 = -10;
    in.f_float = 0.1f;
    in.f_double = 1e-300;
    in.f_bool = true;
    strcpy(in.f_string, "sixteen bytes!!!");
    in.f_bytes.size = 3;
    memcpy(in.f_bytes.bytes, "\x00\x01\x02", 3);
    in.f_enum = common_Color_COLOR_NEGATIVE;
    in.f_far = 1000;
    ROUND_TRIP(demo_Scalars, &in, &out);
    CHECK(out.f_int32 == INT32_MIN);
    CHECK(out.f_int64 == INT64_MAX);
    CHECK(out.f_uint32 == UINT32_MAX);
    CHECK(out.f_uint64 == UINT64_MAX);
    CHECK(out.f_sint32 == -1);
    CHECK(out.f_sint64 == INT64_MIN);
    CHECK(out.f_fixed32 == 7);
    CHECK(out.f_fixed64 == 8);
    CHECK(out.f_sfixed32 == -9);
    CHECK(out.f_sfixed64 == -10);
    CHECK(out.f_float == 0.1f);
    CHECK(out.f_double == 1e-300);
    CHECK(out.f_bool);
    CHECK(strcmp(out.f_string, "sixteen bytes!!!") == 0);
    CHECK(out.f_bytes.size == 3 && memcmp(out.f_bytes.bytes, "\x00\x01\x02", 3) == 0);
    CHECK(out.f_enum == common_Color_COLOR_NEGATIVE);
    CHECK(out.f_far == 1000);

    /* special floating point values survive */
    init_demo_Scalars(&in);
    in.f_float = -0.0f;
    in.f_double = (double)NAN;
    ROUND_TRIP(demo_Scalars, &in, &out);
    CHECK(out.f_float == 0.0f && signbit(out.f_float));
    CHECK(isnan(out.f_double));
    init_demo_Scalars(&in);
    in.f_float = -NAN;
    in.f_double = -(double)NAN;
    ROUND_TRIP(demo_Scalars, &in, &out);
    CHECK(isnan(out.f_float));
    CHECK(isnan(out.f_double));
    in.f_float = INFINITY;
    in.f_double = -INFINITY;
    ROUND_TRIP(demo_Scalars, &in, &out);
    CHECK(isinf(out.f_float) && out.f_float > 0);
    CHECK(isinf(out.f_double) && out.f_double < 0);
}

static void test_optionals(void)
{
    demo_Optionals in;
    demo_Optionals out;
    init_demo_Optionals(&in);
    ROUND_TRIP(demo_Optionals, &in, &out);
    CHECK(!out.has_o_int32 && !out.has_o_string && !out.has_o_point && !out.has_o_bytes);

    in.has_o_int32 = true; /* present with the zero value */
    in.has_o_string = true;
    in.has_o_bool = true;
    in.has_o_point = true;
    in.has_o_double = true;
    in.o_double = 2.5;
    in.has_o_bytes = true;
    in.o_bytes.size = 4;
    memset(in.o_bytes.bytes, 0xff, 4);
    in.has_o_enum = true;
    in.o_enum = common_Color_COLOR_GREEN;
    in.o_point.y = 12;
    ROUND_TRIP(demo_Optionals, &in, &out);
    CHECK(out.has_o_int32 && out.o_int32 == 0);
    CHECK(out.has_o_string && out.o_string[0] == '\0');
    CHECK(out.has_o_bool && !out.o_bool);
    CHECK(out.has_o_double && out.o_double == 2.5);
    CHECK(out.has_o_bytes && out.o_bytes.size == 4 && out.o_bytes.bytes[3] == 0xff);
    CHECK(out.has_o_enum && out.o_enum == common_Color_COLOR_GREEN);
    CHECK(out.has_o_point && out.o_point.x == 0 && out.o_point.y == 12);
    CHECK(!out.has_o_uint64 && !out.has_o_float);
}

static void test_repeated(void)
{
    demo_Repeats in;
    demo_Repeats out;
    uint8_t buffer[512];
    init_demo_Repeats(&in);
    in.r_int32_count = 4;
    in.r_int32[0] = 1;
    in.r_int32[3] = -4;
    in.r_string_count = 2;
    strcpy(in.r_string[0], "sixsix");
    in.r_bytes_count = 1;
    in.r_bytes[0].size = 2;
    in.r_bytes[0].bytes[1] = 9;
    in.r_point_count = 3;
    in.r_point[2].x = 5;
    in.r_enum_count = 1;
    in.r_enum[0] = common_Color_COLOR_RED;
    in.r_double_count = 2;
    in.r_double[1] = -0.5;
    in.r_bool_count = 3;
    in.r_bool[1] = true;
    in.r_uint64_count = 1;
    in.r_uint64[0] = UINT64_MAX;
    ROUND_TRIP(demo_Repeats, &in, &out);
    CHECK(out.r_int32_count == 4 && out.r_int32[0] == 1 && out.r_int32[1] == 0 && out.r_int32[3] == -4);
    CHECK(out.r_string_count == 2 && strcmp(out.r_string[0], "sixsix") == 0 && out.r_string[1][0] == '\0');
    CHECK(out.r_bytes_count == 1 && out.r_bytes[0].size == 2 && out.r_bytes[0].bytes[1] == 9);
    CHECK(out.r_point_count == 3 && out.r_point[0].x == 0 && out.r_point[2].x == 5);
    CHECK(out.r_enum_count == 1 && out.r_enum[0] == common_Color_COLOR_RED);
    CHECK(out.r_double_count == 2 && out.r_double[1] == -0.5);
    CHECK(out.r_bool_count == 3 && !out.r_bool[0] && out.r_bool[1] && !out.r_bool[2]);
    CHECK(out.r_uint64_count == 1 && out.r_uint64[0] == UINT64_MAX);

    in.r_int32_count = 5; /* more than the array holds */
    CHECK(ENCODE_ERROR(demo_Repeats, &in) == CborErrorTooManyItems);
    in.r_int32_count = 4;
    in.r_enum[0] = (common_Color)77;
    CHECK(ENCODE_ERROR(demo_Repeats, &in) == CborErrorImproperValue);
    in.r_enum[0] = common_Color_COLOR_RED;
    in.r_bytes[0].size = 4;
    CHECK(ENCODE_ERROR(demo_Repeats, &in) == CborErrorDataTooLarge);
}

static void test_maps(void)
{
    demo_Maps in;
    demo_Maps out;
    uint8_t buffer[512];
    init_demo_Maps(&in);
    /* entries in arbitrary order: the encoder writes them sorted */
    in.by_id_count = 4;
    in.by_id[0].key = -1;
    strcpy(in.by_id[0].value, "b");
    in.by_id[1].key = 24;
    strcpy(in.by_id[1].value, "c");
    in.by_id[2].key = 1;
    strcpy(in.by_id[2].value, "a");
    in.by_id[3].key = -25;
    strcpy(in.by_id[3].value, "d");
    in.by_name_count = 3;
    strcpy(in.by_name[0].key, "zz");
    in.by_name[0].value = 1;
    strcpy(in.by_name[1].key, "b");
    in.by_name[1].value = 2;
    strcpy(in.by_name[2].key, "");
    in.by_name[2].value = 3;
    in.points_count = 1;
    in.points[0].key = INT64_MIN;
    in.points[0].value.x = 3;
    in.flags_count = 2;
    in.flags[0].key = true;
    in.flags[0].value.size = 1;
    in.flags[0].value.bytes[0] = 7;
    in.flags[1].key = false;
    in.weights_count = 2;
    in.weights[0].key = UINT64_MAX;
    in.weights[0].value = 0.5;
    in.weights[1].key = 0;
    in.colors_count = 1;
    in.colors[0].key = -7;
    in.colors[0].value = common_Color_COLOR_GREEN;
    in.labels_count = 1;
    strcpy(in.labels[0].key, "abc");
    strcpy(in.labels[0].value, "eightch!");
    ROUND_TRIP(demo_Maps, &in, &out);
    CHECK(out.by_id_count == 4);
    CHECK(out.by_id[0].key == 1 && strcmp(out.by_id[0].value, "a") == 0);
    CHECK(out.by_id[1].key == 24 && strcmp(out.by_id[1].value, "c") == 0);
    CHECK(out.by_id[2].key == -1 && strcmp(out.by_id[2].value, "b") == 0);
    CHECK(out.by_id[3].key == -25 && strcmp(out.by_id[3].value, "d") == 0);
    CHECK(out.by_name_count == 3);
    CHECK(strcmp(out.by_name[0].key, "") == 0 && out.by_name[0].value == 3);
    CHECK(strcmp(out.by_name[1].key, "b") == 0 && out.by_name[1].value == 2);
    CHECK(strcmp(out.by_name[2].key, "zz") == 0 && out.by_name[2].value == 1);
    CHECK(out.points_count == 1 && out.points[0].key == INT64_MIN && out.points[0].value.x == 3);
    CHECK(out.flags_count == 2 && !out.flags[0].key && out.flags[0].value.size == 0);
    CHECK(out.flags[1].key && out.flags[1].value.size == 1 && out.flags[1].value.bytes[0] == 7);
    CHECK(out.weights_count == 2 && out.weights[0].key == 0 && out.weights[1].key == UINT64_MAX);
    CHECK(out.weights[1].value == 0.5);
    CHECK(out.colors_count == 1 && out.colors[0].key == -7 && out.colors[0].value == common_Color_COLOR_GREEN);
    CHECK(out.labels_count == 1 && strcmp(out.labels[0].value, "eightch!") == 0);

    in.by_id[3].key = 24; /* the same key twice */
    CHECK(ENCODE_ERROR(demo_Maps, &in) == CborErrorMapKeysNotUnique);
    in.by_id[3].key = -25;
    strcpy(in.by_name[2].key, "zz");
    CHECK(ENCODE_ERROR(demo_Maps, &in) == CborErrorMapKeysNotUnique);
    strcpy(in.by_name[2].key, "");
    in.flags[1].key = true;
    CHECK(ENCODE_ERROR(demo_Maps, &in) == CborErrorMapKeysNotUnique);
    in.flags[1].key = false;
    in.weights[1].key = UINT64_MAX;
    CHECK(ENCODE_ERROR(demo_Maps, &in) == CborErrorMapKeysNotUnique);
    in.weights[1].key = 0;
    in.points_count = 4;
    CHECK(ENCODE_ERROR(demo_Maps, &in) == CborErrorTooManyItems);
    in.points_count = 1;
    CHECK(ENCODE_ERROR(demo_Maps, &in) == CborNoError);
}

static void test_oneof(void)
{
    demo_Choice in;
    demo_Choice out;
    uint8_t buffer[64];
    init_demo_Choice(&in);
    CHECK(in.which_value == demo_Choice_value_NOT_SET);
    ROUND_TRIP(demo_Choice, &in, &out);
    CHECK(out.which_value == demo_Choice_value_NOT_SET);

    in.which_value = demo_Choice_value_text;
    strcpy(in.value.text, "eight ch");
    in.after = 5;
    ROUND_TRIP(demo_Choice, &in, &out);
    CHECK(out.which_value == demo_Choice_value_text && strcmp(out.value.text, "eight ch") == 0 && out.after == 5);

    memset(&in.value, 0, sizeof(in.value));
    in.which_value = demo_Choice_value_point;
    in.value.point.y = -3;
    ROUND_TRIP(demo_Choice, &in, &out);
    CHECK(out.which_value == demo_Choice_value_point && out.value.point.y == -3);

    memset(&in.value, 0, sizeof(in.value));
    in.which_value = demo_Choice_value_flag; /* a set member is encoded even when zero */
    ROUND_TRIP(demo_Choice, &in, &out);
    CHECK(out.which_value == demo_Choice_value_flag && !out.value.flag);

    in.which_value = demo_Choice_value_blob;
    in.value.blob.size = 2;
    in.value.blob.bytes[0] = 1;
    ROUND_TRIP(demo_Choice, &in, &out);
    CHECK(out.which_value == demo_Choice_value_blob && out.value.blob.size == 2 && out.value.blob.bytes[0] == 1);

    in.which_value = demo_Choice_value_number;
    in.value.number = -9;
    ROUND_TRIP(demo_Choice, &in, &out);
    CHECK(out.which_value == demo_Choice_value_number && out.value.number == -9);
    in.which_value = demo_Choice_value_color;
    in.value.color = common_Color_COLOR_RED;
    ROUND_TRIP(demo_Choice, &in, &out);
    CHECK(out.which_value == demo_Choice_value_color && out.value.color == common_Color_COLOR_RED);
    in.which_value = demo_Choice_value_ratio;
    in.value.ratio = 0.25;
    ROUND_TRIP(demo_Choice, &in, &out);
    CHECK(out.which_value == demo_Choice_value_ratio && out.value.ratio == 0.25);

    in.which_value = (demo_Choice_value_case)7; /* not a member of the oneof */
    CHECK(ENCODE_ERROR(demo_Choice, &in) == CborErrorImproperValue);
}

static void test_nested_and_well_known(void)
{
    demo_Outer in;
    demo_Outer out;
    demo_Keywords keywords_in;
    demo_Keywords keywords_out;
    demo_Empty empty_in;
    demo_Empty empty_out;
    init_demo_Outer(&in);
    in.has_inner = true;
    in.inner.mode = demo_Outer_Inner_Mode_MODE_ON;
    in.inner.level = 3;
    in.inners_count = 2;
    in.inners[1].level = 4;
    in.has_created = true;
    in.created.seconds = 1700000000;
    in.created.nanos = 999999999;
    in.has_ttl = true;
    in.ttl.seconds = -1;
    in.has_boxed = true;
    in.boxed.value = -5;
    in.has_nothing = true;
    in.has_choice = true;
    in.choice.which_value = demo_Choice_value_number;
    in.choice.value.number = 6;
    ROUND_TRIP(demo_Outer, &in, &out);
    CHECK(out.has_inner && out.inner.mode == demo_Outer_Inner_Mode_MODE_ON && out.inner.level == 3);
    CHECK(out.inners_count == 2 && out.inners[0].level == 0 && out.inners[1].level == 4);
    CHECK(out.has_created && out.created.seconds == 1700000000 && out.created.nanos == 999999999);
    CHECK(out.has_ttl && out.ttl.seconds == -1 && out.ttl.nanos == 0);
    CHECK(out.has_boxed && out.boxed.value == -5);
    CHECK(out.has_nothing);
    CHECK(out.has_choice && out.choice.which_value == demo_Choice_value_number && out.choice.value.number == 6);

    init_demo_Keywords(&keywords_in);
    keywords_in.int_ = 4;
    keywords_in.default_ = true;
    strcpy(keywords_in.class_, "abcd");
    ROUND_TRIP(demo_Keywords, &keywords_in, &keywords_out);
    CHECK(keywords_out.int_ == 4 && keywords_out.default_ && strcmp(keywords_out.class_, "abcd") == 0);

    init_demo_Empty(&empty_in);
    ROUND_TRIP(demo_Empty, &empty_in, &empty_out);
}

static void test_invalid_strings_are_not_encoded(void)
{
    demo_Scalars in;
    uint8_t buffer[64];
    init_demo_Scalars(&in);
    memset(in.f_string, 'x', sizeof(in.f_string)); /* no terminator inside the array */
    CHECK(ENCODE_ERROR(demo_Scalars, &in) == CborErrorDataTooLarge);
    strcpy(in.f_string, "\xff");
    CHECK(ENCODE_ERROR(demo_Scalars, &in) == CborErrorInvalidUtf8TextString);
    strcpy(in.f_string, "ok");
    in.f_bytes.size = 9;
    CHECK(ENCODE_ERROR(demo_Scalars, &in) == CborErrorDataTooLarge);
    in.f_bytes.size = 8;
    in.f_enum = (common_Color)5;
    CHECK(ENCODE_ERROR(demo_Scalars, &in) == CborErrorImproperValue);
    in.f_enum = common_Color_COLOR_RED;
    CHECK(ENCODE_ERROR(demo_Scalars, &in) == CborNoError);
}

static void test_proto2_defaults_and_required(void)
{
    legacy_v1_Record in;
    legacy_v1_Record out;
    init_legacy_v1_Record(&in);
    CHECK(!in.has_count && in.count == -7);
    CHECK(!in.has_unit && strcmp(in.unit, "m/s") == 0);
    CHECK(!in.has_magic && in.magic.size == 2 && in.magic.bytes[0] == 0x01 && in.magic.bytes[1] == 0xff);
    CHECK(in.scale == 1.5);
    CHECK(isinf(in.gain) && in.gain > 0);
    CHECK(in.enabled);
    CHECK(in.level == legacy_v1_Level_LEVEL_HIGH);
    CHECK(in.big == UINT64_MAX);
    CHECK(in.small == INT64_MIN);
    CHECK(in.lowest == INT32_MIN);
    CHECK(isnan(in.offset));
    CHECK(in.plain == 0 && in.samples_count == 0 && !in.has_extra);
    CHECK(in.header.level == legacy_v1_Level_LEVEL_LOW); /* closed enum: first value */

    /* an absent optional field reads as its default after decoding too */
    in.header.version = 2;
    strcpy(in.header.name, "n");
    ROUND_TRIP(legacy_v1_Record, &in, &out);
    CHECK(out.header.version == 2 && strcmp(out.header.name, "n") == 0 && !out.header.has_level);
    CHECK(!out.has_count && out.count == -7 && strcmp(out.unit, "m/s") == 0 && out.enabled);

    in.has_count = true;
    in.count = 0;
    in.has_enabled = true;
    in.enabled = false;
    in.has_extra = true;
    in.extra.has_code = true;
    in.extra.code = 3;
    in.samples_count = 1;
    in.samples[0] = INT64_MIN;
    ROUND_TRIP(legacy_v1_Record, &in, &out);
    CHECK(out.has_count && out.count == 0 && out.has_enabled && !out.enabled);
    CHECK(out.has_extra && out.extra.has_code && out.extra.code == 3);
    CHECK(out.samples_count == 1 && out.samples[0] == INT64_MIN);
}

static void test_editions(void)
{
    ed_Edition in;
    ed_Edition out;
    init_ed_Edition(&in);
    CHECK(in.with_default == 42 && !in.has_with_default);
    CHECK(in.closed == ed_Closed_CLOSED_ONE);
    in.required = 1;
    in.implicit = 2;
    in.has_explicit = true;
    in.has_delimited = true;
    in.delimited.has_n = true;
    ROUND_TRIP(ed_Edition, &in, &out);
    CHECK(out.required == 1 && out.implicit == 2 && out.has_explicit && out.explicit_ == 0);
    CHECK(out.has_delimited && out.delimited.has_n && out.delimited.n == 0);
    CHECK(out.with_default == 42 && !out.has_with_default);
}

int main(void)
{
    test_scalars();
    test_optionals();
    test_repeated();
    test_maps();
    test_oneof();
    test_nested_and_well_known();
    test_invalid_strings_are_not_encoded();
    test_proto2_defaults_and_required();
    test_editions();
    if (failures != 0) {
        fprintf(stderr, "%d check(s) failed\n", failures);
        return 1;
    }
    puts("all checks passed");
    return 0;
}
