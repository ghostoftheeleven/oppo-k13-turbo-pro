// SPDX-License-Identifier: Apache-2.0
// Compile the original static-inline LOS path selector in its own translation
// unit. Substitute read-only test properties only for this header. access(R_OK)
// still checks real stock files inside the isolated filesystem.
#include <cutils/properties.h>
#include <cstdio>
#include <cstring>
#include <string>
#include <unistd.h>
#include <vector>

namespace {
int bits;
int test_get(const char* key, char* out, const char* unused) {
    const char* val =
        std::strcmp(key, "ro.boot.product.vendor.sku") == 0 && (bits & 1) ? "tuna" : unused;
    strlcpy(out, val, PROPERTY_VALUE_MAX);
    return static_cast<int>(std::strlen(out));
}
bool test_bool(const char* key, bool def) {
    const char* names[] = {"ro.vendor.qti.va_aosp.support",
                           "ro.bluetooth.a2dp_offload.supported",
                           "persist.bluetooth.bluetooth_audio_hal.disabled",
                           "persist.bluetooth.a2dp_offload.disabled",
                           "ro.bluetooth.leaudio_offload.supported",
                           "persist.bluetooth.leaudio_offload.disabled"};
    for (int i = 0; i < 6; ++i)
        if (!std::strcmp(key, names[i])) return (bits & (2 << i)) != 0;
    return def;
}
}  // namespace
#define property_get test_get
#define property_get_bool test_bool
#include <system/audio_config.h>
#undef property_get
#undef property_get_bool

void paths(int settings) {
    bits = settings;
    auto read = [](const char* name) {
        return android::audio_find_readable_configuration_file(name);
    };
    auto selected = android::audio_get_audio_policy_config_file();
    auto primary = read("audio_module_config_primary.xml");
    auto effects = read("audio_effects_config.xml");
    std::printf("policy=%s primary=%s effects=%s\n", selected.empty() ? "-" : selected.c_str(),
                primary.empty() ? "-" : primary.c_str(), effects.empty() ? "-" : effects.c_str());
}
