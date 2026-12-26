// SPDX-License-Identifier: Apache-2.0
// Validate unchanged XML after resolving stock includes, using Android libxml2
// from the local SDK. Only aggregate categories of errors leave the namespace.
#include <libxml/parser.h>
#include <libxml/xinclude.h>
#include <libxml/xmlschemas.h>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <set>
#include <string>
#include <string_view>

static void check(bool result) {
    if (!result) std::exit(2);
}

static void issue(void* output, const xmlError* error) {
    if (!error || error->level < XML_ERR_ERROR) return;
    auto& errors = *static_cast<std::set<std::string>*>(output);
    const std::string_view text = error->message ? error->message : "";
    if (text.find("Element 'profile', attribute 'name'") != text.npos)
        errors.insert("profile_name");
    else if (text.find("Element 'volume', attribute 'deviceCategory'") != text.npos)
        errors.insert("category");
    else if (text.find("Element 'mixPort', attribute 'flags'") != text.npos)
        errors.insert("mix_flags");
    else
        errors.insert("other");
}

void validateSchemas(const char* config) {
    std::unique_ptr<xmlDoc, decltype(&xmlFreeDoc)> doc(
        xmlReadFile(config, nullptr, XML_PARSE_NONET), xmlFreeDoc);
    check(doc && xmlXIncludeProcessFlags(
                     doc.get(), XML_PARSE_NONET | XML_PARSE_NOXINCNODE | XML_PARSE_NOBASEFIX) >= 0);
    for (const char* name : {"seven", "seven_one", "aidl"}) {
        const auto path = "/schema/" + std::string(name) + ".xsd";
        auto* p = xmlSchemaNewParserCtxt(path.c_str());
        check(p);
        auto* schema = xmlSchemaParse(p);
        check(schema);
        auto* ctx = xmlSchemaNewValidCtxt(schema);
        check(ctx);
        std::set<std::string> errors;
        xmlSchemaSetValidStructuredErrors(ctx, issue, &errors);
        int status = xmlSchemaValidateDoc(ctx, doc.get());
        check(status >= 0 && ((status == 0) == errors.empty()));
        std::string issues;
        for (const auto& value : errors) {
            if (!issues.empty()) issues += ",";
            issues += value;
        }
        printf(" xsd_%s=%s", name, issues.empty() ? "ok" : issues.c_str());
        xmlSchemaFreeValidCtxt(ctx);
        xmlSchemaFree(schema);
        xmlSchemaFreeParserCtxt(p);
    }
}
