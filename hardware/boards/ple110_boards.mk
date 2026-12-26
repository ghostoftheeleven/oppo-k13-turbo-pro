# SPDX-License-Identifier: GPL-2.0-only
# An opt-in inventory for an AOSP/LineageOS product, not a partition rule.
# PLE110_BOARD_DIR must point to a private export verified by check-export.
# Keep it separate from files copied to a product image or source release.
ifeq ($(strip $(PLE110_BOARD_DIR)),)
$(error Set PLE110_BOARD_DIR to the verified private PLE110 DT directory)
endif
ifneq ($(words $(PLE110_BOARD_DIR)),1)
$(error Use a workspace path without whitespace for Android make)
endif
PLE110_DTB_655 := $(PLE110_BOARD_DIR)/tuna.dtb
PLE110_DTB_681 := $(PLE110_BOARD_DIR)/tuna7.dtb
PLE110_DTB_694 := $(PLE110_BOARD_DIR)/tunap.dtb
PLE110_BASE_DTBS := $(PLE110_DTB_655) $(PLE110_DTB_681) $(PLE110_DTB_694)
PLE110_BOARD_DTBO := $(PLE110_BOARD_DIR)/knighth-24067-sun-overlay.dtbo
ifneq ($(words $(wildcard $(PLE110_BASE_DTBS) $(PLE110_BOARD_DTBO))),4)
$(error A required PLE110 board file is missing)
endif
