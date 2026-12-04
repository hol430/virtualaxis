import unittest
from calibration import Axis, LIMIT


class CalibrationTests(unittest.TestCase):
    def test_asymmetric_centre_and_endpoints(self):
        a = Axis(100, 1000, 400, deadzone=0, end_deadzone=0)
        self.assertEqual(a.output(400), 0)
        self.assertEqual(a.output(100), -LIMIT)
        self.assertEqual(a.output(1000), LIMIT)
        self.assertAlmostEqual(a.output(250), -LIMIT / 2, delta=1)
        self.assertAlmostEqual(a.output(700), LIMIT / 2, delta=1)

    def test_deadzone_and_clipping(self):
        a = Axis(-100, 100, 0, deadzone=.1, end_deadzone=.05)
        self.assertEqual(a.output(10), 0)
        self.assertEqual(a.output(-9), 0)
        self.assertEqual(a.output(96), LIMIT)
        self.assertEqual(a.output(-1000), -LIMIT)

    def test_slider(self):
        a = Axis(0, 100, None, deadzone=.02, end_deadzone=.02)
        self.assertEqual(a.output(0), -LIMIT)
        self.assertEqual(a.output(50), 0)
        self.assertEqual(a.output(100), LIMIT)
        b = Axis(0, 100, None, invert=True)
        self.assertEqual(b.output(0), LIMIT)
        self.assertEqual(b.output(100), -LIMIT)

    def test_curve(self):
        a = Axis(-100, 100, 0, deadzone=0, end_deadzone=0, exponent=2, invert=True)
        self.assertAlmostEqual(a.output(50), -LIMIT / 4, delta=1)
        self.assertAlmostEqual(a.output(-50), LIMIT / 4, delta=1)

    def test_monotone(self):
        for a in (Axis(-100, 200, 0), Axis(-100, 200, None)):
            vals = [a.output(i) for i in range(-150, 250)]
            self.assertEqual(vals, sorted(vals))

    def test_reject_invalid(self):
        for args in [(0,0,None), (0,100,101), (0,100,50,1), (0,100,50,.1,0)]:
            with self.assertRaises(ValueError):
                Axis(*args)


if __name__ == '__main__':
    unittest.main()
