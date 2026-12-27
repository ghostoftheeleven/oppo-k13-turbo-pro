# OPPO K13 Turbo Pro 5G (PLE110), recovery bring-up only.
$(call inherit-product, $(SRC_TARGET_DIR)/product/core_64_bit_only.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/base.mk)
$(call inherit-product, vendor/twrp/config/common.mk)
$(call inherit-product, device/oppo/OP5E03L1/device.mk)

PRODUCT_NAME := twrp_OP5E03L1
PRODUCT_DEVICE := OP5E03L1
PRODUCT_BRAND := OPPO
PRODUCT_MANUFACTURER := OPPO
PRODUCT_MODEL := PLE110
