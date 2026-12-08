"""What upstream Klipper knows: section types and G-code commands.

Taken from an upstream Klipper checkout (klippy/extras/ file names and the
commands klippy registers). A section whose type (the first word of its
name) is not here and not a Kiln module needs a module of that name
(klippy/extras/<type>.py) that upstream Klipper doesn't have.
"""

import os
import re

# Section types handled by klippy itself, not by an extras module.
CORE_SECTION_PREFIXES = ("stepper_", "extruder")
CORE_SECTIONS = {
    "printer", "mcu", "dual_carriage", "include",
    # read by the display module, not modules of their own
    "display_data", "display_template", "display_glyph", "menu",
}

EXTRAS_MODULES = set("""
ad5206 adc_scaled adc_temperature ads1220 ads131m0x ads1x1x adxl345 aht10
aio_executor angle axis_twist_compensation bed_mesh bed_screws bed_tilt
bltouch bme280 bmi160 board_pins bulk_sensor bus buttons canbus_ids
canbus_stats controller_fan cs1237 dac084S085 delayed_gcode delta_calibrate
display display_status dotstar ds18b20 duplicate_pin_override endstop_phase
error_mcu exclude_object extruder_stepper fan fan_generic
filament_motion_sensor filament_switch_sensor firmware_retraction
force_move garbage_collection gcode_arcs gcode_button gcode_macro
gcode_move hall_filament_width_sensor heater_bed heater_fan heater_generic
heaters homing homing_heaters homing_override htu21d hx71x icm20948
idle_timeout input_shaper ldc1612 led lis2dw lis3dh lm75 load_cell
load_cell_probe manual_probe manual_stepper mcp4018 mcp4451 mcp4728
motion_queuing motion_report mpu9250 multi_pin neopixel output_pin palette2
pause_resume pca9533 pca9632 pid_calibrate print_stats probe
probe_eddy_current pulse_counter pwm_cycle_time pwm_tool quad_gantry_level
query_adc query_endstops replicape resonance_tester respond safe_z_home
samd_sercom save_variables screws_tilt_adjust sdcard_loop servo
shaper_calibrate shaper_defs sht3x skew_correction smart_effector
spi_temperature static_digital_output static_pwm_clock statistics
stepper_enable sx1509 temperature_combined temperature_fan temperature_host
temperature_mcu temperature_probe temperature_sensor thermistor tmc tmc2130
tmc2208 tmc2209 tmc2240 tmc2660 tmc5160 tmc5262 tmc_uart trigger_analog
tsl1401cl_filament_width_sensor tuning_tower verify_heater virtual_sdcard
z_thermal_adjust z_tilt
""".split())

# Commands upstream klippy registers (some only with their module loaded).
COMMANDS = set("""
ABORT ACCELEROMETER_DEBUG_READ ACCELEROMETER_DEBUG_WRITE
ACCELEROMETER_MEASURE ACCELEROMETER_QUERY ACCEPT ACTIVATE_EXTRUDER ADJUSTED
ANGLE_CALIBRATE ANGLE_CHIP_CALIBRATE ANGLE_DEBUG_READ ANGLE_DEBUG_WRITE
AXIS_TWIST_COMPENSATION_CALIBRATE BED_MESH_CALIBRATE BED_MESH_CLEAR
BED_MESH_MAP BED_MESH_OFFSET BED_MESH_OUTPUT BED_MESH_PROFILE
BED_SCREWS_ADJUST BED_TILT_CALIBRATE BLTOUCH_DEBUG BLTOUCH_STORE
CALC_MEASURED_SKEW CALIBRATE CANCEL_PRINT CLEAR_PAUSE DELTA_ANALYZE
DELTA_CALIBRATE DISABLE_FILAMENT_WIDTH_LOG DISABLE_FILAMENT_WIDTH_SENSOR
DUMP_TMC ECHO EDDY_CALIBRATE ENABLE_FILAMENT_WIDTH_LOG
ENABLE_FILAMENT_WIDTH_SENSOR ENDSTOP_PHASE_CALIBRATE EXCLUDE_OBJECT
EXCLUDE_OBJECT_DEFINE EXCLUDE_OBJECT_END EXCLUDE_OBJECT_START
FIRMWARE_RESTART FORCE_MOVE G0 G1 G10 G11 G17 G18 G19 G2 G20 G21 G28 G3 G4
G90 G91 G92 GET_CURRENT_SKEW GET_POSITION GET_RETRACTION HELP INIT_TMC
LDC_CALIBRATE LDC_CALIBRATE_DRIVE_CURRENT LOAD_CELL_CALIBRATE
LOAD_CELL_DIAGNOSTIC LOAD_CELL_READ LOAD_CELL_TARE LOAD_CELL_TEST_TAP M104
M105 M106 M107 M109 M110 M112 M114 M115 M117 M118 M119 M140 M18 M190 M20
M204 M21 M220 M221 M23 M24 M25 M26 M27 M400 M405 M406 M407 M73 M82 M83 M84
MANUAL_PROBE MANUAL_STEPPER MEASURE_AXES_NOISE NEXT PAUSE PID_CALIBRATE
PROBE PROBE_ACCURACY PROBE_CALIBRATE PROBE_EDDY_CURRENT_CALIBRATE
PROBE_EDDY_CURRENT_TAP_CALIBRATE QUAD_GANTRY_LEVEL QUERY_ADC QUERY_BUTTON
QUERY_ENDSTOPS QUERY_FILAMENT_SENSOR QUERY_FILAMENT_WIDTH QUERY_PROBE
QUERY_RAW_FILAMENT_WIDTH RESET_FILAMENT_WIDTH_SENSOR RESET_SMART_EFFECTOR
RESPOND RESTART RESTORE_DUAL_CARRIAGE_STATE RESTORE_GCODE_STATE RESUME
SAVE_CONFIG SAVE_DUAL_CARRIAGE_STATE SAVE_GCODE_STATE SAVE_VARIABLE
SCREWS_TILT_CALCULATE SDCARD_LOOP_BEGIN SDCARD_LOOP_DESIST SDCARD_LOOP_END
SDCARD_PRINT_FILE SDCARD_RESET_FILE SET_DIGIPOT SET_DISPLAY_GROUP
SET_DISPLAY_TEXT SET_DUAL_CARRIAGE SET_EXTRUDER_ROTATION_DISTANCE
SET_E_ROTATION_DISTANCE SET_FAN_SPEED SET_FILAMENT_SENSOR SET_GCODE_OFFSET
SET_GCODE_VARIABLE SET_HEATER_TEMPERATURE SET_IDLE_TIMEOUT SET_INPUT_SHAPER
SET_KINEMATIC_POSITION SET_LED SET_LED_TEMPLATE SET_PIN
SET_PRESSURE_ADVANCE SET_PRINT_STATS_INFO SET_RETRACTION SET_SERVO SET_SKEW
SET_SMART_EFFECTOR SET_STEPPER_CARRIAGES SET_STEPPER_ENABLE
SET_TEMPERATURE_FAN_TARGET SET_TMC_CURRENT SET_TMC_FIELD SET_VELOCITY_LIMIT
SET_Z_THERMAL_ADJUST SHAPER_CALIBRATE SKEW_PROFILE STATUS STEPPER_BUZZ
SYNC_EXTRUDER_MOTION TAP_CALIBRATE TARE TEMPERATURE_PROBE_ABORT
TEMPERATURE_PROBE_CALIBRATE TEMPERATURE_PROBE_COMPLETE
TEMPERATURE_PROBE_ENABLE TEMPERATURE_PROBE_NEXT TEMPERATURE_WAIT TESTZ
TEST_RESONANCES TUNING_TOWER TURN_OFF_HEATERS UPDATE_DELAYED_GCODE
Z_ENDSTOP_CALIBRATE Z_OFFSET_APPLY_DELTA_ENDSTOPS Z_OFFSET_APPLY_ENDSTOP
Z_OFFSET_APPLY_PROBE Z_TILT_ADJUST
""".split())

# Section types grouped by what a port has to do with them.
# hardware: pins and parts of this printer; values come from its stock config.
HARDWARE_TYPES = set("""
mcu stepper extruder extruder_stepper manual_stepper dual_carriage
tmc2130 tmc2208 tmc2209 tmc2240 tmc2660 tmc5160 tmc5262
heater_bed heater_generic temperature_sensor temperature_fan temperature_probe
temperature_combined fan fan_generic heater_fan controller_fan multi_pin
output_pin pwm_tool pwm_cycle_time static_digital_output static_pwm_clock
servo probe bltouch smart_effector probe_eddy_current load_cell
load_cell_probe hx71x ads1220 ads131m0x ads1x1x cs1237 adxl345 lis2dw lis3dh
mpu9250 icm20948 bmi160 angle ldc1612 filament_switch_sensor
filament_motion_sensor hall_filament_width_sensor
tsl1401cl_filament_width_sensor led neopixel dotstar pca9533 pca9632 display
gcode_button board_pins ad5206 mcp4451 mcp4018 mcp4728 dac084S085 sx1509
samd_sercom replicape thermistor adc_temperature duplicate_pin_override
aht10 bme280 htu21d lm75 sht3x ds18b20 palette2 pulse_counter
z_thermal_adjust endstop_phase
""".split())

# machine: no pins, but values that belong to this machine's frame and bed.
MACHINE_TYPES = set("""
printer bed_mesh bed_screws screws_tilt_adjust safe_z_home homing_override
z_tilt quad_gantry_level bed_tilt delta_calibrate skew_correction
axis_twist_compensation input_shaper resonance_tester verify_heater
homing_heaters
""".split())

ACCELEROMETERS = {"adxl345", "lis2dw", "lis3dh", "mpu9250", "icm20948",
                  "bmi160"}
PROBES = {"probe", "bltouch", "smart_effector", "probe_eddy_current",
          "load_cell_probe"}
FILAMENT_SENSORS = {"filament_switch_sensor", "filament_motion_sensor",
                    "hall_filament_width_sensor",
                    "tsl1401cl_filament_width_sensor"}
FAN_TYPES = {"fan", "fan_generic", "heater_fan", "controller_fan",
             "temperature_fan"}
HEATER_TYPES = {"extruder", "heater_bed", "heater_generic"}
TMC_TYPES = {"tmc2130", "tmc2208", "tmc2209", "tmc2240", "tmc2660",
             "tmc5160", "tmc5262"}

# Macro names that slicer start/end G-code usually calls.
SLICER_ENTRY_NAMES = {
    "START_PRINT", "PRINT_START", "END_PRINT", "PRINT_END", "CANCEL_PRINT",
    "PAUSE", "RESUME", "M600", "FILAMENT_CHANGE", "CHANGE_FILAMENT",
    "M486", "M141", "M191", "M204", "M205", "M900", "M290", "M300",
    "LINE_PURGE", "PURGE_LINE", "PRIME_LINE", "CLEAN_NOZZLE", "NOZZLE_WIPE",
    "WIPE_NOZZLE", "BED_MESH_CALIBRATE", "KAMP", "SET_PRINT_STATS_INFO",
    "T0", "T1", "T2", "T3", "T4", "T5", "T6", "T7",
}


def section_type(name):
    """First word of a section name: what Klipper loads it with."""
    first = name.split()[0] if name.split() else name
    if first.startswith("stepper_"):
        return "stepper"
    if re.match(r"^extruder\d*$", first):
        return "extruder"
    return first


def is_upstream_type(stype, extra_modules=None):
    if stype in CORE_SECTIONS or stype in ("stepper", "extruder"):
        return True
    if stype in EXTRAS_MODULES:
        return True
    return bool(extra_modules and stype in extra_modules)


def modules_from_klipper_checkout(path):
    """Extras module names of a Klipper checkout (dir with klippy/)."""
    extras = os.path.join(path, "klippy", "extras")
    out = set()
    if not os.path.isdir(extras):
        return out
    for name in os.listdir(extras):
        if name.startswith("__"):
            continue
        if name.endswith(".py"):
            out.add(name[:-3])
        elif os.path.isfile(os.path.join(extras, name, "__init__.py")):
            out.add(name)
    return out
