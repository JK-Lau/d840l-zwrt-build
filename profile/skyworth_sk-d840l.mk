# SPDX-License-Identifier: GPL-2.0-only
#
# Skyworth SK-D840L (China Mobile non-Wi-Fi 10G PON ONU, HW V2.0, vid=4 / TDY0A)
#
# DRAFT - derived from skyworth_sk-d840n.mk, adjusted to live SK-D840L readings:
# - ZX279133 (dual Cortex-A53), ~410 MiB usable DDR, 256 MiB SPI-NAND
#   (Winbond W25N02KV, 128 KiB eraseblock).
# - Stock zxboot (U-Boot 2021.01-svn289318) boots pure-FIT `kernel1`
#   (32 MiB @ 0x02200000) with `#conf@133`; kernel0 is reclaimed as ubiconcat0.
# - 4x GE RJ45 (BoardInfo GEPort=4, 2.5GE=0, WifiDevNum=0, UsbDevNum=2).
#   Same silicon layout as SK-D840N: RTL8226 on MDIO1 addr5 -> NPPT = lan1,
#   3x internal GE PHYs on MDIO0 -> direct_ge_ports port@1/2/3 = lan2/3/4
#   (confirmed from OEM dmesg mdio_8226_id=1 + first initramfs boot test).
# - Same SPI-NAND partition map as SK-D840N; BOSA calibration lives in the
#   preserved read-only `wlan` / `usercfg` / `parameter tags` partitions.
#
# NOTE: flash layout / boot chain were verified read-only on the live device;
# the DTS itself has NOT been compiled or boot-tested yet.

define Device/skyworth_sk-d840l
	$(Device/zte-xgpon-onu-zxboot-ubi)
	DEVICE_VENDOR := Skyworth
	DEVICE_MODEL := SK-D840L
	DEVICE_DTS := zx279133-skyworth-sk-d840l
	DEVICE_DTS_CONFIG := conf@133
	SUPPORTED_DEVICES := skyworth,sk-d840l
endef
TARGET_DEVICES += skyworth_sk-d840l
