// SPDX-License-Identifier: Apache-2.0
// Test stock categories in two real framework readers. Do not output curve
// points, create a replacement policy, or apply any volume changes.
#include <EngineConfig.h>
#include <TypeConverter.h>
#include <Volume.h>
#include <android_audio_policy_configuration.h>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <string>
#include <vector>

namespace ac = android::media::audio::common;
namespace engine = android::engineConfig;
namespace xsd = android::audio::policy::configuration;

static void check(bool result) {
    if (!result) std::exit(2);
}

void curves(const char* path) {
    engine::VolumeGroups legacy;
    check(engine::parseLegacyVolumeFile(path, legacy) == android::OK);
    int known = 0, rejected = 0;
    for (const auto& group : legacy)
        for (const auto& curve : group.volumeCurves) {
            device_category cat = DEVICE_CATEGORY_SPEAKER;
            if (android::DeviceCategoryConverter::fromString(curve.deviceCategory, cat))
                ++known;
            else
                ++rejected;
        }
    const auto source = xsd::read(path);
    check(source.has_value());
    std::map<std::string, std::vector<std::string>> refs;
    std::map<xsd::AudioStreamType, ac::AudioHalVolumeGroup> groups;
    for (const auto& bag : source->getVolumes())
        for (const auto& ref : bag.getReference()) {
            check(refs.emplace(ref.getName(), ref.getPoint()).second);
        }
    int unknown = 0, total = 0;
    for (const auto& bag : source->getVolumes())
        for (const auto& element : bag.getVolume()) {
            check(element.hasDeviceCategory() && element.hasStream());
            auto stream = element.getStream();
            check(stream != xsd::AudioStreamType::UNKNOWN);
            auto& group = groups[stream];
            group.name = xsd::toString(stream);
            const bool deferred = static_cast<int>(stream) < AUDIO_STREAM_PUBLIC_CNT;
            group.minIndex = deferred ? -1 : 0;
            group.maxIndex = deferred ? -1 : 100;
            auto category = element.getDeviceCategory();
            if (category == xsd::DeviceCategory::UNKNOWN) ++unknown;
            ac::AudioHalVolumeCurve curve;
            // Test the same numeric correspondence as the AIDL reference converter.
            // An unknown XSdc enumerator remains -1. No category is substituted.
            curve.deviceCategory = static_cast<ac::AudioHalVolumeCurve::DeviceCategory>(category);
            check(!element.hasRef() || refs.count(element.getRef()));
            const auto& points = element.hasRef() ? refs.at(element.getRef()) : element.getPoint();
            check(!points.empty());
            for (const auto& text : points) {
                ac::AudioHalVolumeCurve::CurvePoint point;
                int index = -1;
                char tail = '\0';
                check(std::sscanf(text.c_str(), "%d,%d %c", &index, &point.attenuationMb, &tail) ==
                      2);
                check(index >= 0 && index <= 100);
                point.index = static_cast<int8_t>(index);
                curve.curvePoints.push_back(point);
                ++total;
            }
            group.volumeCurves.push_back(curve);
        }
    ac::AudioHalEngineConfig projected;
    int accepted = 0;
    for (const auto& [_, group] : groups) {
        projected.volumeGroups.push_back(group);
        ac::AudioHalEngineConfig single;
        single.volumeGroups.push_back(group);
        if (engine::convert(single).parsedConfig) ++accepted;
    }
    auto result = engine::convert(projected);
    printf(
        " legacy_groups=%zu legacy_known=%d legacy_unknown=%d x_unknown=%d points=%d "
        "engine_groups=%zu convertible_groups=%d converted=%d",
        legacy.size(), known, rejected, unknown, total, groups.size(), accepted,
        int(bool(result.parsedConfig)));
}
