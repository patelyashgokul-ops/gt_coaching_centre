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
        self.assertEqual(len(images), 20)
        names = [image.get("src").rsplit("/", 1)[-1] for image in images]
        self.assertEqual(names[:2], ["banner.gif", "icon.png"])
        self.assertEqual([name[:3] for name in names[2:]], [f"{n:02}-" for n in range(1, 19)])
        self.assertEqual(len(set(page.xpath("//img/@src"))), 20)
        for image in images:
            path = image.get("src")
            self.assertTrue(path.startswith("/gt_coaching_centre/static/description/"))
            self.assertTrue(image.get("alt"))
            with file_open(path.lstrip("/"), "rb") as stream:
                if path.endswith("/banner.gif"):
                    self.assertEqual(stream.read(6), b"GIF89a")
                    continue
                self.assertTrue(path.endswith(".png"))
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

    def test_menu_action_views(self):
        data = self.env["ir.model.data"].search([
            ("module", "=", "gt_coaching_centre"), ("model", "=", "ir.ui.menu"),
        ])
        menus = self.env["ir.ui.menu"].browse(data.mapped("res_id"))
        windows = set()
        for menu in menus.filtered("action"):
            with self.subTest(menu=menu.name):
                action = menu.action
                if action._name == "ir.actions.client":
                    self.assertEqual(action.tag, "gt_coaching_centre.dashboard")
                    continue
                self.assertEqual(action._name, "ir.actions.act_window")
                windows.add(action.id)
                model = self.env[action.res_model]
                self.assertTrue(action.views)
                for view_id, kind in action.views:
                    self.assertTrue(model.get_view(view_id=view_id, view_type=kind)["arch"])
                if action.search_view_id:
                    self.assertTrue(model.get_view(view_id=action.search_view_id.id, view_type="search")["arch"])
        declared = self.env["ir.model.data"].search([
            ("module", "=", "gt_coaching_centre"), ("model", "=", "ir.actions.act_window"),
        ])
        self.assertTrue(windows)
        self.assertEqual(windows, set(declared.mapped("res_id")))
