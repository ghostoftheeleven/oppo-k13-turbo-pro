// SPDX-License-Identifier: Apache-2.0
// Host-only Android x86_64 probe. No HAL service, Binder IPC, playback or property writes.
// Only signed-off stock XMLs or bounded test fixtures are bound into the namespace.
#include <AudioPolicyConfig.h>
#include <Serializer.h>
#include <binder/Parcel.h>
#include <media/AidlConversionCppNdk.h>
#include <system/audio.h>
#include <android_audio_policy_configuration.h>
#include <algorithm>
#include <array>
#include <charconv>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <memory>
#include <set>
#include <sstream>
#include <string>
#include <string_view>
#include <vector>

namespace ac = android::media::audio::common;
namespace xsd = android::audio::policy::configuration;
using Policy = android::AudioPolicyConfig;
using Meta = android::media::AudioPolicyConfig;
using Port = ac::AudioPort;
using Ext = ac::AudioPortExt;
using Layout = ac::AudioChannelLayout;
using Flags = ac::AudioIoFlags;
using std::string;

[[noreturn]] static void bad() {
    std::fputs("Invalid projection input\n", stderr);
    std::exit(2);
}

static void require(bool test) {
    if (!test) bad();
}

static string attr(xmlNode* node, const char* name) {
    auto* value = xmlGetProp(node, BAD_CAST name);
    if (!value) return {};
    string result(reinterpret_cast<char*>(value));
    xmlFree(value);
    return result;
}

static int number(const string& s) {
    if (s.empty()) return 0;
    int result = 0;
    const auto parsed = std::from_chars(s.data(), s.data() + s.size(), result);
    require(parsed.ec == std::errc{} && parsed.ptr == s.data() + s.size() && result >= 0);
    return result;
}

static std::vector<string> words(string s) {
    std::replace(s.begin(), s.end(), ',', ' ');
    std::istringstream input(s);
    std::vector<string> result;
    for (string part; input >> part;) result.push_back(part);
    return result;
}

static std::vector<xmlNode*> children(xmlNode* node, const char* tag) {
    std::vector<xmlNode*> result;
    for (auto* p = node->children; p != nullptr; p = p->next) {
        if (p->type == XML_ELEMENT_NODE && xmlStrEqual(p->name, BAD_CAST tag)) result.push_back(p);
    }
    return result;
}

static xmlNode* one(xmlNode* node, const char* tag) {
    auto list = children(node, tag);
    require(list.size() == 1);
    return list[0];
}

template <class Enum>
static Enum asEnum(const string& value) {
    for (const auto option : android::enum_range<Enum>()) {
        if (ac::toString(option) == value) return option;
    }
    bad();
}

static Layout channel(const string& value) {
#define MASK(field, name) \
    if (value == #name) return Layout::make<Layout::field>(Layout::name)
    MASK(indexMask, INDEX_MASK_2);
    MASK(indexMask, INDEX_MASK_3);
    MASK(indexMask, INDEX_MASK_4);
    MASK(indexMask, INDEX_MASK_6);
    MASK(indexMask, INDEX_MASK_8);
    MASK(layoutMask, LAYOUT_2POINT0POINT2);
    MASK(layoutMask, LAYOUT_2POINT1);
    MASK(layoutMask, LAYOUT_3POINT0POINT2);
    MASK(layoutMask, LAYOUT_5POINT1);
    MASK(layoutMask, LAYOUT_6POINT1);
    MASK(layoutMask, LAYOUT_7POINT1);
    MASK(layoutMask, LAYOUT_FRONT_BACK);
    MASK(layoutMask, LAYOUT_MONO);
    MASK(layoutMask, LAYOUT_PENTA);
    MASK(layoutMask, LAYOUT_QUAD);
    MASK(layoutMask, LAYOUT_STEREO);
    MASK(layoutMask, LAYOUT_STEREO_HAPTIC_A);
#undef MASK
    bad();
}

static Port projectPort(xmlNode* xml, int id, bool mix) {
    Port port;
    port.id = id;
    port.name = attr(xml, mix ? "name" : "tagName");
    const bool input = attr(xml, "role") == (mix ? "sink" : "source");
    int flags = 0;
    if (mix) {
        ac::AudioPortMixExt details;
        details.maxOpenStreamCount = number(attr(xml, "maxOpenCount"));
        details.maxActiveStreamCount = number(attr(xml, "maxActiveCount"));
        details.recommendedMuteDurationMs = number(attr(xml, "recommendedMuteDurationMs"));
        port.ext.set<Ext::mix>(details);
        for (const auto& name : words(attr(xml, "flags"))) {
            int index = input ? static_cast<int>(asEnum<ac::AudioInputFlags>(name))
                              : static_cast<int>(asEnum<ac::AudioOutputFlags>(name));
            require(0 <= index && index < 31);
            flags |= 1 << index;
        }
    } else {
        ac::AudioPortDeviceExt details;
        details.device.type.type = asEnum<ac::AudioDeviceType>(attr(xml, "deviceType"));
        details.device.type.connection = attr(xml, "connection");
        require(details.device.type.connection.empty() == (attr(xml, "attached") == "true"));
        details.device.address.set<ac::AudioDeviceAddress::id>(attr(xml, "address"));
        if (attr(xml, "defaultDevice") == "true") {
            details.flags = 1 << ac::AudioPortDeviceExt::FLAG_INDEX_DEFAULT_DEVICE;
        }
        for (const auto& encoding : words(attr(xml, "encodings"))) {
            ac::AudioFormatDescription format;
            format.encoding = encoding;
            details.encodedFormats.push_back(format);
        }
        port.ext.set<Ext::device>(details);
    }
    port.flags = input ? Flags::make<Flags::input>(flags) : Flags::make<Flags::output>(flags);
    for (auto* profile : children(xml, "profile")) {
        ac::AudioProfile spec;
        spec.name = attr(profile, "name");
        if (attr(profile, "formatType") == "PCM") {
            spec.format.type = ac::AudioFormatType::PCM;
            spec.format.pcm = asEnum<ac::PcmType>(attr(profile, "pcmType"));
        } else {
            require(attr(profile, "formatType") == "NON_PCM");
            spec.format.encoding = attr(profile, "encoding");
            require(!spec.format.encoding.empty());
        }
        for (const auto& s : words(attr(profile, "samplingRates")))
            spec.sampleRates.push_back(number(s));
        for (const auto& s :
             words(attr(profile, "channelLayouts") + " " + attr(profile, "channelMasks"))) {
            spec.channelMasks.push_back(channel(s));
        }
        port.profiles.push_back(spec);
    }
    return port;
}

static const char* device(const android::sp<android::DeviceDescriptor>& output) {
    if (output == nullptr) return "none";
    if (output->type() == AUDIO_DEVICE_OUT_SPEAKER) return "speaker";
    if (output->type() == AUDIO_DEVICE_OUT_STUB) return "stub";
    return "other";
}

static void summary(const Policy& policy) {
    size_t devices = 0, routes = 0, mixes = 0;
    string names;
    for (const auto& m : policy.getHwModules()) {
        if (!names.empty()) names += ',';
        names += m->getName();
        devices += m->getDeclaredDevices().size();
        mixes += m->getInputProfiles().size() + m->getOutputProfiles().size();
        routes += m->getRoutes().size();
    }
    printf(
        " modules=%s attached_in=%zu attached_out=%zu default=%s devices=%zu mixes=%zu routes=%zu",
        names.empty() ? "-" : names.c_str(), policy.getInputDevices().size(),
        policy.getOutputDevices().size(), device(policy.getDefaultOutputDevice()), devices, mixes,
        routes);
}

void curves(const char* path);
void validateSchemas(const char* config);
static void legacy(const char* path) {
    const auto direct = Policy::createWritableForTests();
    const int status = android::deserializeAudioPolicyFile(path, direct.get());
    const auto policy = Policy::loadFromApmXmlConfigWithFallback(path);
    printf("status=%d used_xml=%d", status, int(policy->getSource() == path));
    summary(*policy);
    curves(path);
    validateSchemas(path);
    const auto schema = xsd::read(path);
    printf(" xsdc=%d", int(schema.has_value()));
    if (schema) {
        int modules = 0, routes = 0, curves = 0, refs = 0, mixes = 0, devices = 0;
        for (const auto& group : schema->getModules())
            for (const auto& m : group.get_module()) {
                ++modules;
                for (const auto& bag : m.getRoutes()) routes += bag.getRoute().size();
                for (const auto& bag : m.getMixPorts()) mixes += bag.getMixPort().size();
                for (const auto& bag : m.getDevicePorts()) devices += bag.getDevicePort().size();
            }
        for (const auto& group : schema->getVolumes()) {
            curves += group.getVolume().size();
            refs += group.getReference().size();
        }
        printf(" x_modules=%d x_routes=%d x_mixes=%d x_devices=%d curves=%d refs=%d", modules,
               routes, mixes, devices, curves, refs);
    }
    std::puts("");
}

static void project(const char* path, std::string_view kind) {
    std::unique_ptr<xmlDoc, decltype(&xmlFreeDoc)> doc(xmlReadFile(path, nullptr, XML_PARSE_NONET),
                                                       xmlFreeDoc);
    require(doc && xmlDocGetRootElement(doc.get()));
    auto* module = one(xmlDocGetRootElement(doc.get()), "module");
    require(attr(module, "name") == "default");
    const bool core = kind == "core" || kind == "nodefault";
    const std::set<string> coreNames{"speaker",           "earpiece",        "built_in_mic",
                                     "built_in_back_mic", "low_latency_out", "primary_in"};
    std::map<string, int> ids;
    Meta input;
    android::media::AudioHwModule primary;
    primary.handle = 1;
    primary.name = "primary";
    size_t profiles = 0;
    std::vector<string> rejected;
    for (bool mix : {true, false}) {
        auto* list = one(module, mix ? "mixPorts" : "devicePorts");
        for (auto* node : children(list, mix ? "mixPort" : "devicePort")) {
            Port port = projectPort(node, int(ids.size()) + 1, mix);
            if (core && !coreNames.count(port.name)) continue;
            if (kind == "nodefault" && !mix) port.ext.get<Ext::device>().flags = 0;
            require(ids.emplace(port.name, port.id).second);
            profiles += port.profiles.size();
            if (!android::aidl2legacy_AudioPort_audio_port_v7(port,
                                                              port.flags.getTag() == Flags::input)
                     .ok()) {
                rejected.push_back(port.name);
            }
            primary.ports.push_back(port);
        }
    }
    for (auto* route : children(one(module, "routes"), "route")) {
        android::media::AudioRoute link;
        const auto sink = ids.find(attr(route, "sink"));
        if (sink == ids.end()) {
            require(core);
            continue;
        }
        link.sinkPortId = sink->second;
        require(attr(route, "type") == "mix");
        for (const auto& name : words(attr(route, "sources"))) {
            if (ids.count(name))
                link.sourcePortIds.push_back(ids.at(name));
            else
                require(core);
        }
        if (!link.sourcePortIds.empty()) primary.routes.push_back(link);
    }
    require(!primary.routes.empty());
    input.modules.push_back(primary);
    // Local Parcelable round-trip. No service lookup or Binder transaction.
    android::Parcel parcel;
    Meta copy;
    require(input.writeToParcel(&parcel) == android::OK);
    parcel.setDataPosition(0);
    require(copy.readFromParcel(&parcel) == android::OK);
    require(copy == input && parcel.dataAvail() == 0);
    auto policy = Policy::loadFromApmAidlConfigWithFallback(copy);
    printf(
        "parcel=1 posted_ports=%zu posted_profiles=%zu posted_routes=%zu rejected=%zu used_aidl=%d",
        ids.size(), profiles, primary.routes.size(), rejected.size(),
        int(policy->getSource() == Policy::kAidlConfigSource));
    if (!rejected.empty()) {
        printf(" failures=");
        for (const auto& name : rejected) printf("%s,", name.c_str());
    }
    summary(*policy);
    std::puts("");
}

void paths(int settings);

int main(int argc, char** argv) {
    require(argc >= 3);
    std::string_view mode(argv[1]);
    if (mode == "paths") {
        int base = number(argv[2]);
        require(base >= 0 && base <= 3);
        // SKU & VA affect the cached directory search and stay fixed per process.
        for (int i = 0; i < 32; ++i) paths(base + (i << 2));
    } else if (mode == "xml")
        legacy(argv[2]);
    else if (mode == "aidl" && argc == 4)
        project(argv[2], argv[3]);
    else
        bad();
    return 0;
}
