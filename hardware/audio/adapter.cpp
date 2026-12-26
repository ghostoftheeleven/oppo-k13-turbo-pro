// SPDX-License-Identifier: Apache-2.0
// Local methods and in-memory NDK parcels only. No registerInterface(), Binder
// transactions, HAL, service manager, app data, or vendor libraries.
#include <aidl/qti/audio/core/VString.h>
#include <android/binder_parcel.h>
#include <qti-audio-core/HalAdapterVendorExtension.h>
#include "ParameterParser.h"

#include <array>
#include <cstdio>
#include <string>
#include <vector>

using Adapter = aidl::android::media::audio::IHalAdapterVendorExtension;
using Scope = Adapter::ParameterScope;
using Parameter = aidl::android::hardware::audio::core::VendorParameter;
using Value = aidl::qti::audio::core::VString;
using Qti = qti::audio::core::HalAdapterVendorExtension;
using Example = vendor::audio::parserservice::ParameterParser;

namespace {
bool trial(const std::shared_ptr<Adapter>& parser, bool isQti) {
    const std::string keys = "ple_a;ple_b;ple_c;ple_d";
    const std::string args = "ple_a=alpha;ple_b=17;ple_c=;ple_d=z=1";
    const std::vector<std::string> ids{"ple_a", "ple_b", "ple_c", "ple_d"};
    const std::array<std::string, 4> expected{"alpha", "17", "", "z=1"};
    int parcels = 0, matched = 0;
    for (Scope scope : {Scope::MODULE, Scope::STREAM}) {
        std::vector<std::string> names;
        std::vector<Parameter> sync, async, decoded;
        if (!parser->parseVendorParameterIds(scope, keys, &names).isOk() ||
            !parser->parseVendorParameters(scope, args, &sync, &async).isOk() || !async.empty())
            return false;
        if (isQti) {
            if (names != ids || sync.size() != names.size()) return false;
        } else if (!names.empty() || !sync.empty()) {
            return false;
        }
        for (size_t i = 0; i < sync.size(); ++i) {
            ndk::ScopedAParcel p(AParcel_create());
            if (!p.get() || sync[i].writeToParcel(p.get()) != STATUS_OK ||
                AParcel_setDataPosition(p.get(), 0) != STATUS_OK)
                return false;
            auto& out = decoded.emplace_back();
            if (out.readFromParcel(p.get()) != STATUS_OK || out.id != ids[i]) return false;
            std::optional<Value> value;
            if (out.ext.getParcelable(&value) != STATUS_OK || !value || value->value != expected[i])
                return false;
            ++parcels;
        }
        std::string serialized;
        if (!parser->processVendorParameters(scope, decoded, &serialized).isOk() ||
            serialized != (isQti ? args : ""))
            return false;
        if (serialized == args) ++matched;
    }
    std::vector<Parameter> a2dp, le;
    if (!parser->parseBluetoothA2dpReconfigureOffload("test", &a2dp).isOk() ||
        !parser->parseBluetoothLeReconfigureOffload("test", &le).isOk())
        return false;
    std::printf("adapter=%s scopes=2 pairs=8 returned=%d roundtrips=%d a2dp=%zu le=%zu\n",
                isQti ? "qti" : "example", parcels, matched, a2dp.size(), le.size());
    return true;
}
}  // namespace

int main() {
    return trial(ndk::SharedRefBase::make<Qti>(), true) &&
                   trial(ndk::SharedRefBase::make<Example>(), false)
               ? 0
               : 1;
}
