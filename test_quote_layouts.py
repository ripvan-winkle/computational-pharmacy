"""Synthetic fixtures for quote-location regression; not visual acceptance."""
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import fitz
import app


class QuoteLayoutTests(unittest.TestCase):
    def test_ten_preannotated_quotes_across_three_layouts(self):
        layouts = [
            (0, ['Alpha results show twenty participants.', 'Beta results show thirty participants.',
                 'Gamma results show forty participants.', 'Delta results show fifty participants.']),
            (0, ['Methods included a baseline visit.', 'Treatment lasted for seven days.',
                 'Followup continued for eight weeks.']),
            (90, ['Outcome improved after treatment.', 'Control group remained stable.',
                  'Adverse events were uncommon.']),
        ]
        count = 0
        for rotation, quotes in layouts:
            doc = fitz.open()
            page = doc.new_page(width=500, height=700)
            for index, quote in enumerate(quotes):
                page.insert_text((45, 70 + index * 90), quote, fontsize=12)
            page.set_rotation(rotation)
            raw = doc.tobytes()
            doc.close()
            with fitz.open(stream=raw, filetype='pdf') as source:
                page = source[0]
                blocks = page.get_text('blocks')
                for index, quote in enumerate(quotes):
                    block = next(b for b in blocks if quote in b[4])
                    expected = page.search_for(quote)
                    actual = app.locate_quote(page, fitz.Rect(block[:4]), quote)
                    self.assertEqual(len(actual), 1, quote)
                    self.assertEqual(len(expected), 1, quote)
                    overlap = actual[0] & expected[0]
                    self.assertGreater(overlap.width * overlap.height, 0)
                    self.assertLess(abs(actual[0].x0 - 45), 1)
                    self.assertLess(actual[0].y0, 70 + index * 90)
                    self.assertGreater(actual[0].y1, 70 + index * 90)
                    count += 1
        self.assertEqual(count, 10)

    def test_repeated_quote_in_same_block_is_ambiguous(self):
        doc = fitz.open()
        page = doc.new_page()
        quote = 'The same sentence appears twice.'
        page.insert_textbox(fitz.Rect(40, 40, 450, 160), quote + ' ' + quote, fontsize=12)
        block = next(b for b in page.get_text('blocks') if quote in b[4])
        self.assertEqual(app.locate_quote(page, fitz.Rect(block[:4]), quote), [])
        doc.close()

    def test_rotated_cropped_report_rect_matches_transformed_quote(self):
        quote = 'The rotated cropped page contains evidence.'
        doc = fitz.open()
        page = doc.new_page(width=500, height=700)
        page.insert_text((100, 150), quote, fontsize=12)
        page.set_cropbox(fitz.Rect(50, 50, 450, 650))
        page.set_rotation(90)
        raw = doc.tobytes()
        doc.close()
        with fitz.open(stream=raw, filetype='pdf') as source:
            p = source[0]
            expected = p.search_for(quote)[0] * p.rotation_matrix
        pages = app.extract_pages(raw)
        block = next(b for b in pages[0]['blocks'] if quote in b['text'])
        finding = {'claim': 'Evidence is reported.', 'quote': quote, 'page': 1,
                   'rect': block['rect'], 'width': pages[0]['width'],
                   'height': pages[0]['height'], 'origin': 'text'}
        old_db, old_data = app.DB, app.DATA
        with tempfile.TemporaryDirectory() as temp:
            app.DB, app.DATA = Path(temp) / 'test.db', Path(temp) / 'data'
            try:
                with patch('app.analyze_pages', return_value=([finding], False)):
                    report = app.read_pdf(raw, 'rotated.pdf')
            finally:
                app.DB, app.DATA = old_db, old_data
        result = report['findings'][0]
        self.assertEqual(result['location_precision'], 'quote')
        actual = fitz.Rect(result['rects'][0])
        for got, want in zip(actual, expected):
            self.assertAlmostEqual(got, want, delta=1)
        self.assertTrue(0 <= actual.x0 < actual.x1 <= result['width'])
        self.assertTrue(0 <= actual.y0 < actual.y1 <= result['height'])

    def test_two_column_text_locations(self):
        doc = fitz.open()
        page = doc.new_page(width=600, height=800)
        quotes = [('Left column first evidence.', (45, 100)),
                  ('Left column second evidence.', (45, 180)),
                  ('Right column first evidence.', (320, 100)),
                  ('Right column second evidence.', (320, 180))]
        for quote, position in quotes:
            page.insert_text(position, quote, fontsize=11)
        for quote, (x, y) in quotes:
            block = next(b for b in page.get_text('blocks') if quote in b[4])
            rects = app.locate_quote(page, fitz.Rect(block[:4]), quote)
            self.assertEqual(len(rects), 1)
            self.assertAlmostEqual(rects[0].x0, x, delta=1)
            self.assertLess(rects[0].y0, y)
            self.assertGreater(rects[0].y1, y)
        doc.close()


if __name__ == '__main__':
    unittest.main()
