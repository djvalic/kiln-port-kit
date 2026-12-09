"""klippy with every G-code response also in klippy.log, and a stand-in for
the toolhead filament sensor.

In batch mode (-i FILE) Klipper sends the responses to its G-code ("// ...",
"!! ...") nowhere; the emulator wants them in the report. This starts
/usr/lib/klipper/klippy/klippy.py with GCodeDispatch.respond_raw wrapped to
log each response line as "kiln-dev response: ...". Klipper's files are not
changed.

KILN_SIM_HEAD_ADC=NAME and KILN_SIM_IFS_STATE=FILE: the analog input NAME
(the IFS's head_sensor, e.g. "temperature_sensor filamentValue") reads
"filament there" while Kiln's fake IFS (tools/fake_ifs.py --physics FILE)
says a strand reached the sensor, else "empty". In file output nothing
reports from the MCUs, so without this the sensor would read 0 for ever
(which the AD5X's sensor means as "filament there").

usage: python3 klippy_run.py KLIPPY_DIR [klippy.py arguments]
"""
import logging
import os
import sys

kdir = sys.argv[1]
sys.path.insert(0, kdir)
import gcode  # noqa: E402 (Klipper's)

_orig = gcode.GCodeDispatch.respond_raw


def respond_raw(self, msg):
    for line in str(msg).split("\n"):
        logging.info("kiln-dev response: %s", line)
    _orig(self, msg)


gcode.GCodeDispatch.respond_raw = respond_raw

HEAD = os.environ.get("KILN_SIM_HEAD_ADC")
STATE = os.environ.get("KILN_SIM_IFS_STATE")
if HEAD and STATE:
    import json
    from extras import query_adc  # noqa: E402 (Klipper's)

    class HeadSensor:
        """The analog input as the fake IFS's strand tips put it"""
        def __init__(self, real):
            self._real = real

        def get_last_value(self):
            t, _ = self._real.get_last_value()
            try:
                with open(STATE) as f:
                    there = json.load(f).get("sensor")
            except (OSError, ValueError):
                there = False
            return (t or 1., 0.1 if there else 0.5)

        def __getattr__(self, name):
            return getattr(self._real, name)

    _reg = query_adc.QueryADC.register_adc

    def register_adc(self, name, mcu_adc):
        if name == HEAD:
            mcu_adc = HeadSensor(mcu_adc)
        return _reg(self, name, mcu_adc)
    query_adc.QueryADC.register_adc = register_adc

import klippy  # noqa: E402 (Klipper's)

sys.argv = [os.path.join(kdir, "klippy.py")] + sys.argv[2:]
klippy.main()
