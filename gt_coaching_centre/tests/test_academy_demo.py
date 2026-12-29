import logging
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase

from ..models.academy_demo import build_academy
from .test_progress import open_progress

_logger = logging.getLogger(__name__)


class TestAcademyDemo(TransactionCase):
    def test_deferred_demo(self):
        settings = self.env["gt.coaching.settings"].sudo()
        registry = self.env.registry
        with self.assertRaises(AccessError):
            settings.with_context(install_demo=False)._load_academy_demo()
        demo = settings.with_context(install_demo=True)
        self.assertFalse(hasattr(registry, "_gt_coaching_demo_pending"))
        self.addCleanup(vars(registry).pop, "_gt_coaching_demo_pending", None)
        with patch.object(type(settings), "_create_academy_once") as create:
            with patch.object(registry, "loaded", False):
                demo._load_academy_demo()
                demo._load_academy_demo()
                create.assert_not_called()
                self.assertTrue(registry._gt_coaching_demo_pending)
            settings._register_hook()
            settings._register_hook()
            create.assert_called_once_with()
            demo._load_academy_demo()
            self.assertEqual(create.call_count, 2)
            self.assertFalse(hasattr(registry, "_gt_coaching_demo_pending"))

    def test_golok_career_academy(self):
        # A demo-enabled database may already have the public academy name.
        record, counts, before, after, payment = build_academy(
            self.env, company_name=f"Golok Career Academy {uuid4().hex[:12]}",
        )
        staff = record.env
        self.assertEqual(counts, [(31, 28), (32, 28), (31, 29)])
        self.assertEqual(before, after)
        self.assertEqual(after[5], payment.id)
        self.assertEqual(record.handoff_id.demo_id.state, "attended")
        self.assertEqual(record.handoff_id.enquiry_id.stage, "converted")
        self.assertEqual(record.batch_id.name, "GPSC Evening B")
        self.assertEqual(len(record.membership_ids), 2)
        self.assertEqual(staff["gt.coaching.course"].search_count([]), 5)
        self.assertEqual(staff["coaching.student"].search_count([]), 60)
        self.assertEqual(staff["coaching.attendance"].search_count([]), 800)
        self.assertEqual(staff["coaching.result"].search_count([]), 96)
        plan = staff["coaching.fee.plan"].browse(after[2])
        self.assertEqual(plan.currency_id.name, "INR")
        self.assertEqual(plan.installment_ids.mapped("amount"), [10000] * 3)
        self.assertEqual((plan.received, plan.outstanding), (10000, 20000))
        self.assertEqual(payment.env["account.move"].browse(after[4]).amount_residual, 0)
        marks = staff["coaching.attendance"].browse(after[6])
        self.assertEqual(marks.mapped("mark"), ["present"] * 22 + ["late", "absent", "absent"])
        self.assertTrue(all(r.state == "confirmed" and r.start < fields.Datetime.now() for r in marks.register_id))
        scores = staff["coaching.result"].browse(after[7])
        self.assertEqual(scores.mapped("entry"), ["64", "36", "43"])
        self.assertEqual(scores.mapped("maximum"), [100, 50, 50])
        self.assertEqual(scores.exam_id.mapped("state"), ["published"] * 3)
        self.assertEqual(scores.batch_id, record.transfer_ids.source_batch_id)
        self.assertEqual(marks.batch_id, scores.batch_id)
        wizard = open_progress(record)
        html = staff["ir.actions.report"]._render_qweb_html("gt_coaching_centre.print_progress", wizard.ids)[0]
        for text in (b"Aryan Patel", b"92.00%", b"74.00%", b"GPSC Morning A"):
            self.assertIn(text, html)
        _logger.info("Academy seats %s, INR 10000 received 20000 outstanding, 92%% and 74%%. Stable IDs %s",
                     counts, after)
        dashboard = staff["coaching.dashboard"]
        dashboard.snapshot()
        samples = []
        for _ in range(10):
            begin = perf_counter()
            dashboard.snapshot()
            samples.append(round((perf_counter() - begin) * 1000, 2))
        _logger.info("Academy dashboard warm ms %s", samples)

