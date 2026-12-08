# Synthetic plugin module for tests.
def load_config(config):
    config.get_printer().lookup_object('gcode').register_command(
        'FUN_THING', lambda g: None)
