from urllib.parse import parse_qs, urlsplit

from lxml import html

from odoo.tests.common import TransactionCase
from odoo.tools import file_open


class TestStore(TransactionCase):
    def test_local_description(self):
        module = self.env.ref("base.module_gt_coaching_centre")
        page = html.fromstring(module.description_html)
        self.assertIn("Coaching Centre Management System", page.text_content())
        images = page.xpath("//img")
        self.assertEqual(len(images), 18)
        self.assertEqual(len(set(page.xpath("//img/@src"))), 18)
        for image in images:
            path = image.get("src")
            self.assertTrue(path.startswith("/gt_coaching_centre/static/description/"))
            self.assertTrue(image.get("alt"))
            with file_open(path.lstrip("/"), "rb") as stream:
                self.assertEqual(stream.read(8), b"\x89PNG\r\n\x1a\n")
        links = page.xpath("//a")
        self.assertEqual(len(links), 3)
        for link in links:
            target = urlsplit(link.get("href"))
            self.assertEqual(target.scheme, "mailto")
            self.assertEqual(target.path, "patelyash.gokul@gmail.com")
            if link.text_content().strip() == "Request a Demo":
                self.assertEqual(parse_qs(target.query), {
                    "subject": ["Coaching Centre Management System - Demo Request"],
                })
        self.assertEqual(len(page.xpath("//a[normalize-space(.)='Request a Demo']")), 2)
