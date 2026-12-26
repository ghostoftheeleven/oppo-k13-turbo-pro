# Optional, for a vendor build with its own audited, local SKU manifests.
# Android 16 build/target/board/android-info.mk consumes the uppercase variables.
ifeq ($(strip $(PLE110_VENDOR_MANIFEST_DIR)),)
$(error Define PLE110_VENDOR_MANIFEST_DIR with the three reviewed vendor manifests)
endif
ifneq ($(strip $(DEVICE_MANIFEST_FILE) $(DEVICE_MANIFEST_SKUS) $(DEVICE_MANIFEST_KERA_FILES) $(DEVICE_MANIFEST_SUN_FILES) $(DEVICE_MANIFEST_TUNA_FILES)),)
$(error Review existing vendor manifest settings before adding the PLE110 SKU profile)
endif

DEVICE_MANIFEST_SKUS := tuna sun kera
DEVICE_MANIFEST_TUNA_FILES := $(PLE110_VENDOR_MANIFEST_DIR)/manifest_tuna.xml
DEVICE_MANIFEST_SUN_FILES := $(PLE110_VENDOR_MANIFEST_DIR)/manifest_sun.xml
DEVICE_MANIFEST_KERA_FILES := $(PLE110_VENDOR_MANIFEST_DIR)/manifest_kera.xml

ifneq (3,$(words $(wildcard $(DEVICE_MANIFEST_TUNA_FILES) $(DEVICE_MANIFEST_SUN_FILES) $(DEVICE_MANIFEST_KERA_FILES))))
$(error Missing vendor SKU manifests in PLE110_VENDOR_MANIFEST_DIR)
endif
