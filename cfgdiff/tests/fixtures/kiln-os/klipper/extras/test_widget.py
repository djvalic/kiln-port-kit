# Synthetic Kiln module for tests.
class TestWidget:
    def __init__(self, config):
        gcode = config.get_printer().lookup_object('gcode')
        gcode.register_command('TEST_WIDGET_ON', self.cmd_TEST_WIDGET_ON)
    def cmd_TEST_WIDGET_ON(self, gcmd):
        pass
    def cmd_TEST_WIDGET_OFF(self, gcmd):
        pass
def load_config(config):
    return TestWidget(config)
