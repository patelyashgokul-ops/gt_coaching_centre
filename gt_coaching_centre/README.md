# Coaching Centre

Internal operations for Odoo 20 Community. Copyright 2026 Golok Technology. See LICENSE.

## Installation and access

Back up the database and filestore. Extract the gt_coaching_centre folder into a configured custom addons directory. Restart Odoo, update the Apps list and install Coaching Centre. Update an existing installation with odoo-bin -d DATABASE -u gt_coaching_centre --stop-after-init. Test updates on a restored copy first. Uninstall removes coaching data. Restore both backups for recovery.

The module uses Community base, mail, product and account. Configure a chart of accounts, sales and payment journals, company currency and PDF renderer. Set the company contact timezone before scheduling. Blank means UTC. Staff should set their own display timezone. Keep the company timezone and currency stable while records exist.

Assign internal users to their companies and grant only their duties under Settings → Users.

* Manager configures courses and batches, schedules classes, decides transfers and handles corrections and progress.
* Counselor handles inquiries, guest bookings, admissions and transfer requests.
* Faculty sees assigned classes, registers and assessments.
* Finance also needs standard Invoicing rights. Configure additional native posting, payment or reconciliation rights as needed. Coaching groups confer no accounting rights. Independent accounting roles retain their normal access to contacts, attachments and invoices.

## Daily work

1. In Configuration → Courses create and start a course. Create Batches with a manager, teacher, dates and capacity. Start each batch. The assigned teacher applies to that batch’s classes. Schedule future Classes using Academics. Adjoining classes are permitted.
2. Record a prospect under Admissions → Inquiries. Check the duplicate warning, select a student contact explicitly and set the next callback. A shared telephone or payer does not merge siblings.
3. Book a Guest Demo for an existing future class. Cancel or record a no-show before rebooking. Once the teacher finalizes the class, record Attended and use Admit. Guests use no seats. Admission starts immediately.
4. In My Work open your classes. Once a class starts, load its register. In Academics → Attendance filter by the class, mark every row and save. Finalize after class end. Create an assessment, load students, enter Results and publish after completion. Choose Scored even for zero. Use Absent for a missed test. A manager can open a finalized row and use Correct with a reason. Open an enrollment to print combined progress.
5. Finance opens Fees → Unbilled Enrollments, selects an enrollment and clicks Billing. Choose the payer, a saleable service with an income account and correct taxes, the agreed unit fee in company currency, invoice date and ordinary positive payment terms without early discounts. For three equal installments on 12,000 dated 5 January 2027 use fixed 4,000 at 0 and 31 days and the remaining 100% at 59 days. Check the native tax-inclusive draft total and maturities. Correct the billing inputs and use Rebuild Draft before first posting. This replaces draft lines. Post the reviewed invoice in Accounting and register and reconcile payments against the correct receivable maturities.
6. Reopen Installments to refresh balances. Due today is separate from overdue. Received counts verified allocations, including payments pending bank reconciliation. Check native payment status. The Other column shows supported credit allocations. Review indicates an exception or uncertain split. Inspect journal items, payments and reconciliation details. Keep cancelled or reversed bills linked and consult Finance. Use native credit notes for posted corrections. Never create a replacement through another admission. The hourly reminder job scans 100 cases per run. Update Reminder checks a single case. If a finance owner leaves, assign a new authorized owner on the billing record. You can change the owner even after posting. Review server warnings for skipped billing IDs. A later scan retries those cases.
7. Request Transfer from the active enrollment. Give a reason and review the schedule. The preview shows up to five planned classes per batch. Managers approve in Pending Transfers or reject with a reason. Pending requests reserve no seat. Retry after an ongoing class ends, or after one second if just admitted. Reject an unsuitable request and choose a new target. Only immediate same-company and same-course changes on unchanged terms are supported. Original fees and history stay in place.
8. Complete the enrollment to release its seat. Resolve planned classes before closing batches. Close batches before closing their course.

No backdating, repricing, paid moves, automatic refunds, late fees, public portals, outbound campaigns, biometrics, online tests, payroll or separate cash ledger. For help send sanitized steps and the module version to patelyash.gokul@gmail.com. Never send credentials or private student records.
