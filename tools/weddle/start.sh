# Sourced only in the opt-in Biscuit initramfs and its temporary slot overlay.
# BB is upstream's /bin/busybox.static. No Android tools or vendor launchers.
biscuit_board() {
	local sys=$1 dev product dt="$1/firmware/devicetree/base"
	[ "$($BB uname -r)" = 6.18.68-techo5-biscuit ] || return 1
	[ "$($BB tr '\000' '\n' < "$dt/compatible" | $BB head -1)" = amazon,biscuit-puffin ] || return 1
	# Check the bootloader's product against Dot's board table too. The
	# appended DT alone says which kernel this is, not which unit booted it.
	product=$($BB tr -d '\000\n' < "$dt/idme/device_type_id/value" | $BB sha256sum | $BB cut -d' ' -f1)
	[ -n "$product" ] && [ "$product" = "$($BB cat "$BISCUIT/product.sha256")" ] || return 1
	for dev in 7 8 12 13 14 15 16; do
		[ "$($BB cat "$sys/class/block/mmcblk0p$dev/dev")" = "179:$dev" ] || return 1
	done
}

biscuit_slot() {
	local rel
	# Never run mismatched startup or voice binaries. A mismatch returns
	# to rescue after slotctl next has consumed its try.
	[ /newroot/usr/local/bin/echod -ef /newroot/usr/local/bin/btbridge ] || return 1
	for rel in etc/techo5/boot.sh usr/local/sbin/techo5-bt usr/local/sbin/techo5-run \
		usr/local/sbin/slotctl usr/local/sbin/techo5-vendor-wake-adopt \
		usr/local/bin/echod usr/local/bin/btbridge usr/sbin/hostapd; do
		[ "$($BB readlink -f "/newroot/$rel")" = "/newroot/$rel" ] || return 1
	done
	(cd /newroot && $BB sha256sum -c "$BISCUIT/slot.sha256" >/dev/null) || return 1
	[ -d /newroot/run ] && [ ! -L /newroot/run ] || return 1
	$BB mount -t tmpfs -o mode=0755 tmpfs /newroot/run || return 1
	$BB cp -R "$BISCUIT" /newroot/run/biscuit || return 1
	for rel in etc/techo5/boot.sh usr/local/sbin/techo5-bt; do
		$BB mount --bind "/newroot/run/biscuit/${rel##*/}" "/newroot/$rel" || return 1
	done
}

biscuit_acm() {
	local g=/sys/kernel/config/usb_gadget/biscuit i=0 udc
	$BB mount -t configfs configfs /sys/kernel/config || return 1
	while [ "$i" -lt 15 ]; do
		for udc in /sys/class/udc/*; do [ ! -d "$udc" ] || break 2; done
		$BB sleep 1
		i=$((i+1))
	done
	[ -d "$udc" ] || return 1
	$BB mkdir "$g" || return 1
	echo 0x18d1 > "$g/idVendor" && echo 0x4ee7 > "$g/idProduct" &&
	echo 2 > "$g/bDeviceClass" &&
	$BB mkdir "$g/strings/0x409" "$g/configs/c.1" "$g/functions/acm.GS0" &&
	echo TECHO5 > "$g/strings/0x409/manufacturer" &&
	echo "Echo Dot 2 Linux" > "$g/strings/0x409/product" &&
	$BB ln -s "$g/functions/acm.GS0" "$g/configs/c.1/" &&
	echo "${udc##*/}" > "$g/UDC" || return 1
	biscuit_wait /dev/ttyGS0 10
}

biscuit_wait() {
	local i=0
	while [ ! -e "$1" ]; do
		[ "$i" -lt "$2" ] || return 1
		$BB sleep 1
		i=$((i+1))
	done
}

# One deadline per group. Never reinsert a module or start a second dispatcher.
biscuit_until() {
	local remaining=$1
	shift
	until "$@"; do
		[ "$remaining" -gt 0 ] || return 1
		$BB sleep 1
		remaining=$((remaining - 1))
	done
}

biscuit_load() {
	local mod
	while read -r mod; do
		$BB insmod "$BISCUIT/$mod.ko" || return 1
	done < "$BISCUIT/$1.load"
}

biscuit_firmware() {
	local dir=$1 file
	for file in WMT_SOC.cfg ROMv2_lm_patch_1_0_hdr.bin ROMv2_lm_patch_1_1_hdr.bin WIFI_RAM_CODE_8163; do
		[ -s "$dir/$file" ] || return 1
	done
}

biscuit_slot_firmware() {
	biscuit_firmware "$1" && [ -s "$1/i2s_to_spi_v34.bin" ]
}

biscuit_transport() {
	[ -e /tmp/wmt.ready ] && kill -0 "$BISCUIT_WMT" &&
		[ -c /dev/stpwmt ] && [ -c /dev/wmtWifi ]
}

biscuit_radio() {
	# Caller has already exposed the unit's own store in /lib/firmware.
	biscuit_firmware /lib/firmware || return 1
	biscuit_load radio || return 1
	biscuit_wait /dev/wmtdetect 5 || return 1
	# Force SoC detection. No external-combo GPIO probe on this board.
	"$BISCUIT/wmt_bringup" -c 0x8163 -m btif -p /lib/firmware >/dev/null 2>&1 &
	BISCUIT_WMT=$!
	biscuit_until 35 biscuit_transport || return 1
	printf 1 > /dev/wmtWifi && biscuit_wait /sys/class/net/wlan0 45 &&
		biscuit_transport
}

biscuit_audio_ready() {
	[ -s /lib/firmware/i2s_to_spi_v34.bin ] &&
		[ -c /dev/snd/pcmC0D24c ] && [ -c /dev/snd/pcmC0D23p ] &&
		[ -r /sys/class/switch/h2w/state ] &&
		[ -r /sys/bus/platform/devices/amz_privacy/privacy_state ] &&
		[ -w /sys/bus/platform/devices/amz_privacy/mute_lamp ]
}

biscuit_ready() {
	biscuit_transport && [ -e /sys/class/net/wlan0 ] && biscuit_audio_ready
}

biscuit_audio() {
	[ -s /lib/firmware/i2s_to_spi_v34.bin ] || return 1
	biscuit_load audio && biscuit_until 10 biscuit_ready
}
