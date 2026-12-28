"""Marking of heads by people, on artificial recordings."""
import json
import os
from io import BytesIO
from unittest.mock import patch

import numpy as np
from django.test import SimpleTestCase, TestCase
from PIL import Image

from rtbolidozor_backend import head_marks, reports
from rtbolidozor_backend.gmn_doppler import RATE
from rtbolidozor_backend.models import BolidozorUser, HeadMark
from rtbolidozor_backend.tests.test_reports import Storage


def falling(slope, begin, end, crossing=1.5, level=.6, trail=0.0, seed=1):
    """Noise with an echo that falls by slope between two times and passes the carrier at crossing."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(RATE * 3)) / RATE
    signal = rng.normal(size=len(t)) + 1j * rng.normal(size=len(t))
    head = (t >= begin) & (t < end)
    return (signal + head * level * np.exp(-1j * np.pi * slope * (t - crossing) ** 2) + (t >= crossing) * trail).astype('c8')


def points(slope, begin, end, crossing=1.5, late=0.0, higher=0.0):
    return [[head_marks.to_sample(t + late), slope * (crossing - t) + higher] for t in (begin, end)]


class RefineTest(SimpleTestCase):
    def check(self, slope, begin, end, delta, late=.01, higher=40, **signal):
        result = head_marks.refine(falling(slope, begin, end, **signal), points(slope, begin, end, late=late, higher=higher))
        self.assertEqual(result['status'], 'measured', result)
        self.assertAlmostEqual(result['slope'] / slope, 1, delta=delta)
        self.assertAlmostEqual(head_marks.to_seconds(result['crossing']), 1.5, delta=.006)
        self.assertTrue(all(result['heard'][1:-1]))      # the line begins and ends a little beside the echo
        self.assertEqual(len(result['line']), 2)
        json.dumps(result)
        return result

    def test_a_careless_line_leads_to_the_real_one(self):
        self.assertFalse(self.check(8800, 1.2, 1.46, .03, trail=2)['near_carrier'])

    def test_slow_head_near_the_carrier_and_a_head_below_it(self):
        self.assertTrue(self.check(1300, 1.4, 1.55, .15, level=1.5, higher=15)['near_carrier'])
        self.check(6000, 1.52, 1.62, .06, level=1.5)

    def test_part_where_nothing_is_heard(self):
        signal = falling(6000, 1.35, 1.46, level=.9)
        heard = head_marks.refine(signal, points(6000, 1.2, 1.46))['heard']
        self.assertFalse(any(heard[:3]))
        self.assertTrue(all(heard[-3:]))

    def test_noise_and_trail_give_no_number(self):
        for seed in range(6):
            result = head_marks.refine(falling(6000, 0, 0, seed=seed), points(6000, 1.2, 1.45))
            self.assertNotEqual(result['status'], 'measured')
            self.assertNotIn('slope', result)
        trail = falling(6000, 0, 0, crossing=1.2, trail=3)
        self.assertEqual(head_marks.refine(trail, points(1300, 1.4, 1.55))['status'], 'trail')

    def test_line_at_the_edge_of_the_recording(self):
        signal = falling(6000, 1.2, 1.45)
        for begin in (0, 2.95, 5):
            self.assertEqual(head_marks.refine(signal, points(6000, begin, begin + .1, crossing=begin))['status'], 'noise')


class PagesTest(Storage, TestCase):
    def setUp(self):
        super().setUp()
        self.user = BolidozorUser.objects.create_user('roman', is_staff=True)
        self.client.force_login(self.user)

    def answer(self, event, kind='head', line=None, **more):
        line = points(8800, 1.15, 1.35, self.CROSSINGS[event.station_id]) if line is None else line
        return self.client.post(f'/portal/marks/{event.pk}/', {
            'kind': kind, 'sure': '1', 'view': 'near', 'points': json.dumps(line), **more})

    def test_only_for_staff(self):
        event = self.multibolid().events.first()
        self.client.force_login(BolidozorUser.objects.create_user('kdokoli'))
        for page in ('', f'{event.pk}/', f'{event.pk}/picture/?view=near&begin=1', 'result/1/', 'result/1/judge/'):
            self.assertEqual(self.client.get(f'/portal/marks/{page}').status_code, 403, page)
        self.assertEqual(self.answer(event).status_code, 403)
        self.assertNotContains(self.client.get('/portal/data/multibolids/'), 'Mark heads')

    def test_pictures_one_after_another(self):
        multibolid = self.multibolid()
        reports.make(multibolid)
        seen = set()
        for _ in range(3):
            page = self.client.get('/portal/marks/', follow=True)
            self.assertEqual(page.status_code, 200)
            self.assertNotContains(page, 'etector')     # the answer must stay blind
            event = page.context['event']
            seen.add(event.station_id)
            answer = self.answer(event, 'nothing')
            self.assertRedirects(answer, f'/portal/marks/result/{HeadMark.objects.latest("pk").pk}/')
        self.assertEqual(seen, set(self.CROSSINGS))
        self.assertFalse(HeadMark.objects.exclude(origin__in=['random', 'disputed'], points=[], result=None).exists())
        self.assertContains(self.client.get('/portal/marks/', follow=True), 'Nothing left to mark')

    def test_why_a_picture_was_picked(self):
        multibolid = self.multibolid()
        reports.make(multibolid)        # CCC-R1 has no head
        with patch.object(head_marks.random, 'random', return_value=.9):
            self.assertEqual(head_marks.next_event(self.user)[1], 'disputed')
        with patch.object(head_marks.random, 'random', return_value=.1):
            self.assertEqual(head_marks.next_event(self.user)[1], 'random')
        self.assertEqual(head_marks.next_event(self.user, str(multibolid.pk))[1], 'chosen')
        self.assertEqual(self.client.get('/portal/marks/?multibolid=x').status_code, 404)
        for event in multibolid.events.all():
            os.truncate(str(event.raw_file.file_path), 0)
        self.assertEqual(head_marks.next_event(self.user), (None, None))

    def test_head_is_measured_and_judged(self):
        multibolid = self.multibolid()
        reports.make(multibolid)
        event = multibolid.events.get(station='AAA-R1')
        page = self.client.get(self.answer(event).url)
        mark = HeadMark.objects.get()
        self.assertEqual((mark.author, mark.origin, mark.sure), (self.user, 'chosen', True))
        self.assertAlmostEqual(mark.result['slope'] / 8800, 1, delta=.04)
        self.assertContains(page, 'The detector found a head here too')
        self.client.post(f'/portal/marks/result/{mark.pk}/judge/', {'fits': 'no'})
        mark.refresh_from_db()
        self.assertIs(mark.fits, False)

        self.assertContains(self.client.get(f'/portal/marks/{event.pk}/'), 'already marked')
        self.answer(event, sure='0')
        self.assertEqual(HeadMark.objects.latest('pk').origin, 'corrected')
        self.assertIs(HeadMark.objects.latest('pk').sure, False)

        other = BolidozorUser.objects.create_user('jiny', is_staff=True)
        self.client.force_login(other)
        self.assertEqual(self.client.get(f'/portal/marks/result/{mark.pk}/').status_code, 404)

    def test_wrong_lines_are_refused(self):
        event = self.multibolid().events.first()
        good = points(8800, 1.15, 1.35)
        lines = [[], good[:1], [good[0]] * 2, [[0, 0], [good[1][0], 0]], [good[0], [good[1][0], 3300]], 'x', [[1, 2, 3]] * 2,
                 [[1e9, 900], [1e9 + 9600, 0]], [[float('nan'), 1], [2, 3]], good * 2]
        for line in lines:
            response = self.answer(event, line=line)
            self.assertEqual(response.status_code, 400, line)
            self.assertTrue(response.context['form'].errors['points'], line)
        self.assertEqual(self.answer(event, kind='').status_code, 400)
        self.assertFalse(HeadMark.objects.exists())

    def test_picture(self):
        event = self.multibolid(silent=()).events.get(station='AAA-R1')
        address = f'/portal/marks/{event.pk}/picture/'
        image = Image.open(BytesIO(self.client.get(address, {'view': 'whole', 'begin': '.6'}).content)).convert('L')
        self.assertEqual(image.width, head_marks.PICTURE_WIDTH)
        # The echo crosses 1 kHz where it should, in seconds and in Hz
        seconds, low, high, _ = head_marks.VIEWS['whole']
        column = round((1.40 - 1000 / 8800 - .6) / seconds * image.width)
        around = np.asarray(image, float)[:, column - 4:column + 5].mean(axis=1)
        self.assertAlmostEqual(high - (np.argmax(around) + .5) / image.height * (high - low), 1000, delta=60)
        for query in ({}, {'view': 'x', 'begin': 1}, {'view': 'near', 'begin': 'nan'}, {'view': 'near', 'begin': 7}):
            self.assertEqual(self.client.get(address, query).status_code, 404, query)

    def test_missing_recording(self):
        event = self.multibolid().events.first()
        os.remove(str(event.raw_file.file_path))
        self.assertEqual(self.client.get(f'/portal/marks/{event.pk}/').status_code, 404)

    def test_export(self):
        event = self.multibolid().events.first()
        self.answer(event)
        self.client.force_login(BolidozorUser.objects.create_superuser('sprava', password='x'))
        address = '/portal/admin/rtbolidozor_backend/headmark/'
        self.assertContains(self.client.get(address), 'measured')
        response = self.client.get(f'{address}export/', follow=True)
        self.assertEqual(response.status_code, 200)
        from rtbolidozor_backend.admin import HeadMarkResource
        row = HeadMarkResource().export(HeadMark.objects.all()).dict[0]
        self.assertEqual((row['author'], row['station']), ('roman', event.station_id))
        self.assertTrue(row['file'].endswith('_raws.fits'))
