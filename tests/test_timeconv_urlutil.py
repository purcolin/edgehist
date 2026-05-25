import unittest
from datetime import datetime, timezone

from edgehist.timeconv import chromium_us_to_datetime_utc, datetime_to_chromium_us
from edgehist.urlutil import domain_from_url, domain_matches, normalize_url


class TimeAndUrlTests(unittest.TestCase):
    def test_chromium_time_roundtrip(self):
        dt = datetime(2026, 5, 25, 2, 0, 0, tzinfo=timezone.utc)
        raw = datetime_to_chromium_us(dt)
        self.assertEqual(chromium_us_to_datetime_utc(raw), dt)

    def test_url_normalization_and_domain(self):
        url = "HTTPS://Example.COM/A Path?q=1#frag"
        self.assertEqual(normalize_url(url), "https://example.com/A%20Path?q=1")
        self.assertEqual(domain_from_url(url), "example.com")
        self.assertTrue(domain_matches("docs.example.com", "example.com"))
        self.assertFalse(domain_matches("notexample.com", "example.com"))


if __name__ == "__main__":
    unittest.main()

