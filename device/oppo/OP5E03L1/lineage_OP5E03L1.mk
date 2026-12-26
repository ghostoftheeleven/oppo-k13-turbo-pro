# Unofficial Android 16 (Lineage 23.2) framework development build.
# The display dimensions are for the boot animation only.
TARGET_SCREEN_WIDTH := 1280
TARGET_SCREEN_HEIGHT := 2800
TARGET_UNOFFICIAL_BUILD_ID := PLE110Lab
$(call inherit-product, device/oppo/OP5E03L1/device.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/core_64_bit_only.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/generic_system.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/handheld_system_ext.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/telephony_system_ext.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/aosp_product.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/window_extensions.mk)
$(call inherit-product, vendor/lineage/config/common_full_phone.mk)

MODULE_BUILD_FROM_SOURCE := true
PRODUCT_NO_BIONIC_PAGE_SIZE_MACRO := true
PRODUCT_LOCALES := ru_RU $(PRODUCT_LOCALES)
PRODUCT_NAME := lineage_OP5E03L1
PRODUCT_DEVICE := OP5E03L1
PRODUCT_BRAND := K13Lab
PRODUCT_MANUFACTURER := OPPO
PRODUCT_MODEL := PLE110
