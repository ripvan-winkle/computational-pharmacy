import json
import unittest
from unittest.mock import patch
from open_access import fetch_open_pdf, OpenAccessUnavailable


class OpenAccessTests(unittest.TestCase):
    def setUp(self):
        self.ids = {'records': [{'pmid': 123, 'versions': [{'pmcid': 'PMC456.1', 'current': True}]}]}
        self.meta = {'pmid': 123, 'pmcid': 'PMC456', 'version': 1, 'is_pmc_openaccess': True,
                     'pdf_url': 's3://pmc-oa-opendata/PMC456.1/PMC456.1.pdf?md5=abc'}

    def fetch(self, ids=None, meta=None, pdf=b'%PDF-test'):
        with patch('open_access._fetch', side_effect=[json.dumps(ids or self.ids).encode(), json.dumps(meta or self.meta).encode(), pdf]) as fetch:
            result = fetch_open_pdf('123')
            return result, fetch

    def test_verified_pdf(self):
        (raw, version), fetch = self.fetch()
        self.assertEqual((raw, version), (b'%PDF-test', 'PMC456.1'))
        self.assertTrue(fetch.call_args_list[-1].args[0].startswith('https://pmc-oa-opendata.s3.amazonaws.com/'))

    def test_mismatch_closed_missing_or_invalid_never_returns_pdf(self):
        for changes in ({'pmid': 456}, {'is_pmc_openaccess': False}, {'pdf_url':'s3://evil/PMC456.1/PMC456.1.pdf'}, {'pdf_url':None}):
            with self.subTest(changes=changes), self.assertRaises(OpenAccessUnavailable):
                self.fetch(meta={**self.meta, **changes})
        with self.assertRaises(OpenAccessUnavailable): self.fetch(pdf=b'html')
        with self.assertRaises(OpenAccessUnavailable): self.fetch(ids={'records': []})

    def test_failure_is_sanitized(self):
        with patch('open_access._fetch', side_effect=RuntimeError('private error')):
            with self.assertRaises(OpenAccessUnavailable) as error: fetch_open_pdf('123')
        self.assertNotIn('private error', str(error.exception))
