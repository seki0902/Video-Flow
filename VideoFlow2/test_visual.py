import unittest
import numpy as np
from PIL import Image
from review_visual import text_cues, transient_cues


class VisualTests(unittest.TestCase):
    def test_contrast_and_size(self):
        a = np.full((1000, 500), 120, dtype=np.uint8)
        a[10:24, 10:130:2] = 140
        low, small = text_cues(Image.fromarray(a), [(10, 10, 120, 14, '示例文字内容')])
        self.assertEqual(low, ['示例文字内容'])
        self.assertEqual(small, ['示例文字内容'])
        a[10:24, 10:130:2] = 240
        low, _ = text_cues(Image.fromarray(a), [(10, 10, 120, 14, '示例文字内容')])
        self.assertFalse(low)

    def test_transient_vs_cut(self):
        a = np.zeros((5, 20, 20), dtype=np.uint8)
        a[2] = 255
        self.assertEqual(transient_cues(a), [.5])
        a[2:] = 255
        self.assertEqual(transient_cues(a), [])

    def test_empty(self):
        self.assertEqual(transient_cues([]), [])
        self.assertEqual(text_cues(Image.new('L', (10, 10)), []), ([], []))

    def test_local_overlay(self):
        a = np.zeros((5, 40, 40), dtype=np.uint8)
        a[2, :10, :20] = 255
        self.assertEqual(transient_cues(a), [.5])


if __name__ == '__main__':
    unittest.main()
