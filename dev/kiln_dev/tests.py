"""The tests run after a local build.

tools/test_printer.sh PRINTER when the checkout has it (the per-printer
test list of the device-layout work); otherwise the fixed list below, taken
from tools/autobuild.sh's test_all (same names, same commands, same order).
dev/tests/test_autobuild_steps.py compares this list with the checkout's
autobuild.sh, so a new or renamed step there shows up as a failing kit test.

Commands are shell lines run in the checkout copy, with $k the host copy of
the built Klipper (klippy, without the MIPS C helper) and $LOGD the run's log
folder, as autobuild.sh has them.
"""

# (name, shell command). Same order as autobuild.sh's test_all.
STEPS = [
    ("plugins", "python3 tools/test_ad5x_plugins.py $k"),
    ("plugin-catalog", "python3 tools/test_plugin_catalog.py"),
    ("plugin-api-doc", "python3 tools/test_plugin_api_doc.py"),
    ("plugin-tooling", "python3 tools/test_plugin_tooling.py $k"),
    ("plugin-module-dirs", "python3 tools/test_plugin_module_dirs.py"),
    ("plugin-submodules", "python3 tools/test_plugin_submodules.py"),
    ("setup", "python3 tools/test_ad5x_setup.py $k"),
    ("weight", "python3 tools/test_ad5x_weight.py $k"),
    ("nozzle-guard", "python3 tools/test_nozzle_guard.py"),
    ("kiln-host-native", "python3 tools/test_kiln_host_native.py"),
    ("zestimate", "python3 tools/test_ad5x_zestimate.py"),
    ("ifs", "python3 tools/test_ifs.py $k"),
    ("ifs-templates", "python3 tools/test_ifs_templates.py $k"),
    ("zmod-m600", "python3 tools/test_zmod_m600.py $k"),
    ("zmod-end-print", "python3 tools/test_zmod_end_print.py $k"),
    ("resume", "python3 tools/test_ad5x_resume.py $k"),
    ("envelope", "python3 tools/test_ad5x_envelope.py $k"),
    ("soak", "python3 tools/test_ad5x_soak.py && python3 tools/test_ad5x_soak_cancel.py"),
    ("sound", "python3 tools/test_ad5x_sound.py"),
    ("nozzle", "python3 tools/test_ad5x_nozzle.py"),
    ("boot-eboard", "python3 tools/test_boot_eboard.py"),
    ("kiln-lanes", "python3 tools/test_kiln_lanes.py"),
    ("uboot-tools", "python3 -I u-boot/tools/test_ad5x_spl_image.py && "
     "python3 -I u-boot/tools/test_check_first_mib.py && "
     "python3 -I u-boot/tools/test_bootlogic.py && "
     "python3 -I u-boot/tools/test_ad5x_start.py && "
     "python3 -I u-boot/tools/test_spl_stack.py && "
     "python3 -I u-boot/tools/test_ad5x_usbboot.py && "
     "python3 -I u-boot/tools/test_usbboot_bench.py && "
     "python3 -I u-boot/tools/test_spl_uimage.py"),
    ("emmc-repair", "python3 -I tools/test_ad5x_emmc_repair.py && "
     "python3 -I tools/test_ad5x_rescue.py"),
    ("bench-tools", "tools/test_bench_uboot_chainload.sh && "
     "tools/test_bench_spl_flash.sh && tools/test_bench_uboot_flash.sh"),
    ("config-templates", "tools/test_config_templates.sh"),
    ("print-temps", "python3 tools/test_print_temps.py"),
    ("quick-actions", "python3 tools/test_quick_actions.py"),
    ("print-start", "python3 tools/test_print_start.py"),
    ("print-blocks", "python3 tools/test_print_blocks.py"),
    ("heater-idle", "python3 tools/test_heater_idle.py"),
    ("pcb-fan-watch", "python3 tools/test_pcb_fan_watch.py"),
    ("camera-conf", "tools/test_camera_conf.sh"),
    ("restore-stock", "tools/test_restore_stock.sh"),
    ("return-stock", "FF_DECRYPT_OUT=$LOGD/ad5x-ff-decrypt tools/test_ff_decrypt.sh && "
     "FF_DECRYPT_BIN=$LOGD/ad5x-ff-decrypt tools/test_return_stock.sh"),
    ("bootloader-install", "tools/test_bootloader_install.sh"),
    ("bootloader-notice", "tools/test_bootloader_notice.sh"),
    ("kernel-fallback", "tools/test_kernel_fallback.sh"),
    ("watchdog", "tools/test_watchdog.sh"),
    ("memory", "tools/test_memory.sh"),
    ("memory-cli", "tools/test_ad5x_memory_cli.sh"),
    ("memtest", "tools/test_ad5x_memtest.sh"),
    ("recovery-memrecord", "tools/test_recovery_memrecord.sh"),
    ("agent-links", "tools/test_update_agent_links.sh"),
    ("plugin-root", "tools/test_plugin_root.sh"),
    ("plugin-root-klipper", "python3 tools/test_plugin_root_klipper.py"),
    ("agent-service", "tools/test_update_agent_service.sh"),
    ("agent-memory", "tools/test_update_agent_memory.sh"),
    ("agent-ifs", "tools/test_update_agent_ifs.sh"),
    ("agent-kiln-host", "tools/test_update_agent_kiln_host.sh"),
    ("touch-cal", "tools/test_touch_cal.sh"),
    ("recovery-lang", "tools/test_recovery_lang.sh"),
    ("recovery-shots", "tools/make_recovery_shots.sh $LOGD/recovery-shots"),
    ("wifi", "tools/test_wifi.sh"),
    ("network-nm", "python3 -I tools/test_network_nm.py && tools/test_network_nm.sh"),
    ("umask", "tools/test_ad5x_umask.sh"),
    ("root-password", "tools/test_root_password.sh"),
    ("root-password-images", "for t in buildroot/output/target buildroot/output-recovery/target; do "
     "[ -f \"$t/usr/lib/ad5x/rootpw.sh\" ] || { echo \"$t: no usr/lib/ad5x/rootpw.sh\"; exit 1; }; "
     "tools/test_root_password.sh --busybox \"$t\" || exit 1; done"),
    ("web", "tools/test_ad5x_web.sh"),
    ("webui", "tools/test_ad5x_webui.sh"),
    ("web-trim", "python3 tools/test_web_trim.py"),
    ("webui-nginx", "tools/test_webui_nginx.sh"),
    ("moonraker-migrate", "tools/test_moonraker_migrate.sh"),
    ("screen-tile", "tools/test_screen_tile.sh"),
    ("log", "python3 tools/test_ad5x_log.py $k"),
    ("mlock", "python3 -I tools/test_ad5x_mlock.py"),
    ("log-retention", "tools/test_log_retention.sh"),
    ("reactor", "python3 tools/test_klipper_reactor.py $k"),
    ("mcu-restart", "python3 tools/test_klipper_mcu_restart.py $k"),
    ("send-late", "python3 tools/test_klipper_send_late.py $k"),
    ("serial-tdd", "python3 tools/test_serial_tdd.py $k"),
    ("pyserial-mips", "python3 -I tools/test_pyserial_mips.py"),
    ("moonraker-3mf", "python3 -I tools/test_moonraker_3mf.py"),
    ("kiln-os", "python3 -I tools/test_kiln_os.py"),
    ("release-process", "python3 -I tools/test_release_process.py"),
    ("stage-publish", "python3 -I tools/test_stage_publish.py"),
    ("builder-tools", "tools/test_builder_tools.sh"),
    ("service-provider", "python3 -I tools/test_service_provider.py"),
    ("moonraker-dbus", "python3 -I tools/test_moonraker_dbus.py"),
    ("moonraker-readonly", "python3 -I tools/test_moonraker_readonly.py"),
    ("moonraker-metadata", "python3 -I tools/test_moonraker_metadata.py"),
    ("helixscreen", "tools/test_helixscreen.sh --log $LOGD/helixscreen"),
    ("image", "tools/test_image.sh && tools/test_fb_show.sh && tools/test_boot_logo.sh && "
     "tools/test_progress.sh && tools/test_recovery_pins.sh"),
    ("moonraker", "tools/test_moonraker.sh"),
    ("wizard", "tools/test_wizard.sh"),
    ("plugin-repos", "tools/test_plugin_repos.sh"),
    ("mcu", "tools/test_mcu.sh && bash tools/test_ifs_flash.sh && python3 tools/test_flash_tools.py"),
    ("make_swu", None),     # the build step's update file (build.py), not a test command
    ("recovery", "tools/test_recovery.sh $LOGD/swu/test.swu"),
    ("install", "tools/test_install.sh"),
]

# Tests that need Flashforge's stock files (git-ignored firmware/ in a
# private checkout). Skipped, and named in the summary, when they're missing.
STOCK_FILES = {
    "install": ("firmware/ff-repo/stock5x", "firmware/stock-3.1.0/unpacked"),
}
# Tests that run without the stock files but skip a part of themselves
STOCK_PARTS = {
    "return-stock": "the real 3.1.0 package (firmware/stock-3.1.0)",
    "image": "stock's BusyBox in test_progress.sh (firmware/ff-repo/stock5x)",
}


# Steps that stay root when the others run as the build user
# (build.BuildUser): bwrap sandboxes, qemu-mipsel in a chroot of the
# built image, and steps that write into Buildroot's outputs. Kiln's own
# builder runs every step as root.
ROOT_STEPS = {
    "plugins", "memtest", "bench-tools", "boot-eboard", "builder-tools", "camera-conf",
    "config-templates", "kernel-fallback", "watchdog", "wifi", "network-nm", "helixscreen",
    "image", "moonraker", "wizard", "mcu", "recovery", "install", "recovery-shots",
    "root-password-images", "plugin-repos",
}


def files_of(cmd):
    """The checkout's scripts a step runs (tools/..., u-boot/tools/...):
    a step whose files are missing (the public export has few of Kiln's
    tests yet) is skipped and named, not failed"""
    import re
    return sorted(set(re.findall(r"(?<![\w/$.-])((?:u-boot/)?tools/[\w./-]+\.(?:py|sh))", cmd)))


def step_names():
    return [n for n, _ in STEPS]
