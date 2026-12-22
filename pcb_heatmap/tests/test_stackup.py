"""Stackup matching tolerates renamed copper layers (KiCad aliases)."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from pcb_heatmap import stackup as stackup_parser
from pcb_heatmap.model import AnalysisError


class FakeLayers:
    def __init__(self, ids):
        self._ids = ids

    def CuStack(self):
        return list(self._ids)


class FakeBoard:
    def __init__(self, ids, display, standard, thickness_mm=1.6):
        self._ids = ids
        self._display = dict(zip(ids, display))
        self._standard = dict(zip(ids, standard))
        self._thickness = thickness_mm

    def GetEnabledLayers(self):
        return FakeLayers(self._ids)

    def GetLayerName(self, layer_id):
        return self._display[layer_id]

    def GetStandardLayerName(self, layer_id):
        return self._standard[layer_id]

    def GetDesignSettings(self):
        class Settings:
            thickness = self._thickness

            def GetBoardThickness(self):
                return int(self.thickness * 1_000_000)

        return Settings()


def stackup(entries):
    body = '\n'.join(entries)
    return f'(kicad_pcb\n  (setup\n    (stackup\n{body}\n    )\n  )\n)\n'


class StackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'board.kicad_pcb'

    def tearDown(self):
        self.temp.cleanup()

    def test_renamed_inner_copper_layers_match_by_standard_name(self):
        board = FakeBoard([0, 4, 6, 2],
                          ['F.Cu', 'PWR.Cu', 'GND.Cu', 'B.Cu'],
                          ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'], thickness_mm=1.04)
        text = stackup([
            '      (layer "F.Cu" (type "copper") (thickness 0.035))',
            '      (layer "dielectric 1" (type "prepreg") (thickness 0.2))',
            '      (layer "In1.Cu" (type "copper") (thickness 0.035))',
            '      (layer "dielectric 2" (type "core") (thickness 0.5))',
            '      (layer "In2.Cu" (type "copper") (thickness 0.035))',
            '      (layer "dielectric 3" (type "prepreg") (thickness 0.2))',
            '      (layer "B.Cu" (type "copper") (thickness 0.035))',
        ])
        self.path.write_text(text, encoding='utf-8')
        ids, layers, thickness, warnings = stackup_parser._read_stackup(self.path, board)
        self.assertEqual(ids, [0, 4, 6, 2])
        self.assertEqual([layer.name for layer in layers],
                         ['F.Cu', 'PWR.Cu', 'GND.Cu', 'B.Cu'])
        self.assertAlmostEqual(thickness, 4 * 0.035 + 0.2 + 0.5 + 0.2)
        self.assertAlmostEqual(layers[1].z_mm, 0.035 + 0.2 + 0.035 / 2)
        self.assertEqual(warnings, [])

    def test_wrong_stackup_order_is_still_rejected(self):
        board = FakeBoard([0, 4, 6, 2],
                          ['F.Cu', 'PWR.Cu', 'GND.Cu', 'B.Cu'],
                          ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'])
        text = stackup([
            '      (layer "F.Cu" (type "copper") (thickness 0.035))',
            '      (layer "In2.Cu" (type "copper") (thickness 0.035))',
            '      (layer "In1.Cu" (type "copper") (thickness 0.035))',
            '      (layer "B.Cu" (type "copper") (thickness 0.035))',
        ])
        self.path.write_text(text, encoding='utf-8')
        with self.assertRaisesRegex(AnalysisError, 'does not match'):
            stackup_parser._read_stackup(self.path, board)

    def test_missing_copper_layer_is_rejected(self):
        board = FakeBoard([0, 4, 2],
                          ['F.Cu', 'In1.Cu', 'B.Cu'],
                          ['F.Cu', 'In1.Cu', 'B.Cu'])
        text = stackup([
            '      (layer "F.Cu" (type "copper") (thickness 0.035))',
            '      (layer "B.Cu" (type "copper") (thickness 0.035))',
        ])
        self.path.write_text(text, encoding='utf-8')
        with self.assertRaisesRegex(AnalysisError, 'does not match'):
            stackup_parser._read_stackup(self.path, board)


if __name__ == '__main__':
    unittest.main()
