"""Prepnuti GRAVES, ztracene vzorky a znacky GPS na umelych zaznamech."""
import numpy as np
from django.test import SimpleTestCase

from rtbolidozor_backend import signal_marks
from rtbolidozor_backend.gmn_doppler import DECIMATION, GRAVES_OFFSET, _low_pass
from rtbolidozor_backend.signal_marks import Switch

START = 1786496080.3        # za 1,3 s je nasobek 1,6 s, za 9,7 s nasobek 10 s
DIRECT = .00265


def recording(seconds=5.0, switches=(), lost=(), gps=None, pulse=None, start=START, seed=1):
    """Stopa u nosne od 0,5 s jako z cut_out; switches jsou (cas od zacatku, nasobek amplitudy a faze)."""
    taps = _low_pass()
    half = len(taps) // 2
    count = int(seconds * 96000)
    t = (np.arange(count + 2 * half) - half) / 96000
    signal = 1.5 * np.exp(2j * np.pi * 8 * t) * (t > .5)
    for when, change in switches:
        signal[t >= when] *= change
    for when in lost:
        first = int(np.searchsorted(t, when))
        signal[first:first + 32] *= signal_marks.LOST_GAIN
        signal[first + 32:] *= np.exp(2j * np.pi * GRAVES_OFFSET / 96000)
    if gps is not None:
        signal[(t >= gps) & (t < gps + .002)] = 0
    rng = np.random.default_rng(seed)
    signal += (rng.normal(size=len(t)) + 1j * rng.normal(size=len(t))) * .6
    if pulse is not None:
        signal[np.searchsorted(t, pulse)] += 150
    return np.lib.stride_tricks.sliding_window_view(signal, len(taps))[::DECIMATION] @ taps


def find(signal, start=START, precise=True):
    return signal_marks.find_marks(signal.astype('c8'), start, 96000, DIRECT, precise)


class SignalMarksTest(SimpleTestCase):
    def test_everything_in_one_recording(self):
        marks = find(recording(switches=[(1.3032, .7 * np.exp(-1j)), (2.9031, 2j)], lost=[1.9, 3.7], pulse=4.4))
        self.assertEqual([round(s.grid - START, 3) for s in marks.switches], [1.3, 2.9])
        for switch, delay in zip(marks.switches, (.0032, .0031)):
            self.assertTrue(switch.trusted)
            self.assertAlmostEqual(switch.delay, delay, delta=2e-5)
            self.assertLess(switch.error, 2e-5)
        np.testing.assert_allclose(marks.lost - START, [1.9, 3.7], atol=5e-5)
        np.testing.assert_allclose(marks.pulses - START, [4.4], atol=.002)
        self.assertEqual(len(marks.gps), 0)

    def test_gps_mark_is_neither_a_switch_nor_a_pulse(self):
        start = START + 7.7     # znacka za 2 s
        marks = find(recording(gps=2.0, start=start), start)
        np.testing.assert_allclose(marks.gps - start, [2], atol=.0025)
        self.assertEqual((len(marks.switches), len(marks.lost), len(marks.pulses)), (0, 0, 0))

    def test_steady_echo_noise_and_a_step_elsewhere_are_not_switches(self):
        noise = recording(seed=3) - recording(seed=4)
        for signal in (recording(), recording(switches=[(1.6, 1j)]), noise):
            marks = find(signal)
            self.assertEqual((len(marks.switches), len(marks.lost), len(marks.gps)), (0, 0, 0))

    def test_clock_without_gps_needs_two_equal_steps(self):
        one, two = [(1.3164, 1j)], [(1.3164, 1j), (2.9164, .3)]
        self.assertEqual(find(recording(switches=one), precise=False).switches, [])
        found = find(recording(switches=two), precise=False).switches
        self.assertEqual(len(found), 2)
        for switch in found:
            self.assertAlmostEqual(switch.delay, .0164, delta=3e-5)
        self.assertEqual(find(recording(switches=[two[0], (2.95, .5)]), precise=False).switches, [])

    def test_difference_between_stations_fits_their_distance(self):
        here, there = np.zeros(3), np.array([60.0, 0, 0])       # 0,2 ms

        def settle(*pairs):
            return [[s.trusted for s in found] for found in signal_marks.without_contradictions([
                ([Switch(1.6, delay, error, trusted)], place)
                for (delay, error, trusted), place in zip(pairs, (here, there))])]
        good, near, far = (.0030, 3e-6, True), (.0031, 9e-6, True), (.0035, 9e-6, True)
        self.assertEqual(settle(good, near), [[True], [True]])
        self.assertEqual(settle(good, far), [[True], [False]])
        self.assertEqual(settle(good, far[:2] + (False,)), [[True], []])
        self.assertEqual(settle(good[:2] + (False,), far[:2] + (False,)), [[], []])
