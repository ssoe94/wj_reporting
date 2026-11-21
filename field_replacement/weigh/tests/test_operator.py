"""Operator start boundaries and keyboard-lane provenance."""

import unittest
from unittest.mock import patch

from field_replacement.weigh.tests import test_compact


class OperatorTests(unittest.TestCase):
    def fixture(self, model):
        fixture = test_compact.CompactRuntimeTests()
        self.addCleanup(fixture.doCleanups)
        config = test_compact.config(model=model)
        if model == '65':
            config['products'][0]['scanner'] = 'A'
        with patch.object(test_compact, 'config', return_value=config):
            fixture.setUp()
        return fixture

    def test_start_requires_new_empty_weight_before_reservation(self):
        fixture = self.fixture('OLED 55 - C7/97')
        app = fixture.app
        app.set_operator_active(False)
        fixture.feed(0)
        fixture.feed(20)
        self.assertFalse(app.snapshot()['weigh_armed'])
        self.assertEqual(fixture.js(), [])
        app.set_operator_active(True)
        fixture.feed(20)
        self.assertEqual(fixture.js(), [])
        fixture.feed(0)
        fixture.feed(20)
        self.assertEqual(len(fixture.js()), 1)

    def test_legacy_keyboard_lane_choice_keeps_physical_device_identity(self):
        fixture = self.fixture('65')
        fixture.feed(0)
        fixture.feed(40)
        self.assertEqual(fixture.app.dispatch_once(), 'submitted')
        barcode = fixture.js()[0]['barcode']
        rejected = fixture.app.action('reread', {'barcode': barcode, 'source': 'keyboard',
                                                'request_id': 'wrong-slot', 'keyboard_slot': 'B'})
        self.assertEqual((rejected['status'], rejected['device']), ('wrong_scanner_A', 'KEYBOARD'))
        accepted = fixture.app.action('reread', {'barcode': barcode, 'source': 'keyboard',
                                                'request_id': 'right-slot', 'keyboard_slot': 'A'})
        self.assertEqual((accepted['status'], accepted['device']), ('ok', 'KEYBOARD'))
        with self.assertRaises(ValueError):
            fixture.app.reread(barcode, 'W', keyboard_slot='A')
