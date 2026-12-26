# Build with the bp2a release configuration of AOSP android16-release.
PRODUCT_MAKEFILES := $(LOCAL_DIR)/k13_ple110.mk

COMMON_LUNCH_CHOICES := \
    k13_ple110-bp2a-user \
    k13_ple110-bp2a-userdebug
