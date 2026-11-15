"""Composition with real host builder; no DB/provider requests."""
import unittest
from test_operator_supervisor_wsgi import Tests as CompositionFixture

class TenMinuteComposition(CompositionFixture):
    def test_ten_minute_duration_reaches_real_builder_without_io(self):
        self.env['NEXUS_OPERATOR_RUN_PROFILE']='ten-minute-v1'
        self.assertEqual(self.call()[0]['status'],'404 Not Found')
        self.assertEqual(self.app._control._builder.duration_seconds,600)
        self.connect.assert_not_called()
        self.page.assert_not_called()
        self.transport.assert_not_called()

if __name__=='__main__':unittest.main()
