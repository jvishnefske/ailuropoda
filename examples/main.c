/* Example for the README: encode a telemetry.Reading, print the CBOR bytes,
 * decode them again. Build: see README.md. */
#include <stdio.h>
#include <string.h>

#include "telemetry.cbor.h"

int main(void)
{
    uint8_t buffer[64];
    size_t size, i;
    CborEncoder encoder;
    CborParser parser;
    CborValue it;
    telemetry_Reading reading, decoded;

    init_telemetry_Reading(&reading);
    reading.sensor_id = 7;
    strcpy(reading.label, "boiler");
    reading.samples_count = 2;
    reading.samples[0] = 1.5f;
    reading.samples[1] = -2.25f;
    reading.status = telemetry_Status_STATUS_OK;

    cbor_encoder_init(&encoder, buffer, sizeof(buffer), 0);
    if (encode_telemetry_Reading(&reading, &encoder) != CborNoError) {
        return 1;
    }
    size = cbor_encoder_get_buffer_size(&encoder, buffer);
    for (i = 0; i < size; ++i) {
        printf("%02x", buffer[i]);
    }
    printf("\n");

    if (cbor_parser_init(buffer, size, 0, &parser, &it) != CborNoError ||
        decode_telemetry_Reading(&decoded, &it) != CborNoError) {
        return 1;
    }
    printf("sensor %u \"%s\": %zu samples, status %d, offset %s\n", (unsigned)decoded.sensor_id, decoded.label,
           decoded.samples_count, (int)decoded.status, decoded.has_offset ? "set" : "not set");
    return 0;
}
