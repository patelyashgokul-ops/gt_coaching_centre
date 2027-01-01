# Coaching Centre staff guide

[Installation and upgrades](../README.md) · [ગુજરાતી સેટઅપ](setup-gu.md)

## 1. Set up a centre

Choose the correct company in Odoo before creating records. Set the company currency and time zone, then check the time zone on each user's preferences. Dashboard date boundaries follow the company time zone.

A system administrator assigns **Coaching Administrator** in Users. That administrator opens **Coaching Centre → Configuration → Assign Coaching Roles** to grant or revoke a role for another internal staff member. Enable all of the target user's companies first. Role membership applies across that user's companies. Check the active company selection before printing or exporting.

| Role | Main responsibility |
| --- | --- |
| Coaching Administrator | Manager duties, settings, sequences and staff role assignment |
| Centre Manager | Academic setup, admission and discount approval, transfers and corrections |
| Counsellor | Assigned enquiries, follow-ups, demos and handoffs |
| Receptionist | Student records, documents, handoffs and admission drafts |
| Faculty | Assigned sessions, attendance, assigned test marks and progress remarks |
| Accountant | Fee configuration, installments and invoicing with the appropriate native rights |
| Exam Coordinator | Test types, scheduling, review and publication |

Under **Configuration**, open **Academic Sessions**, **Course Categories** and **Subjects** to create the records. In **Courses**, create the course with the subjects, duration in months and standard fee. Set the default academic session in **Settings**. Check **Sequences** before issuing the first student and admission numbers. Reuse the same student for another course and create a separate admission.

Under **Academics**, create each faculty profile with an active Faculty user and subjects. Add **Faculty Availability**, then create **Classrooms** and **Batches** with dates, course, assigned teachers and capacity. In **Timetable**, create a class within the batch dates and the teacher's availability. Choose a room large enough for the full batch. If a booking conflicts, check the room, teacher and batch for overlapping classes or demo reservations.

## 2. Connect Odoo Accounting

1. Configure the company's chart, sales journal, bank or cash journal and inbound payment method in Odoo. For posted receipt entries, configure the method's outstanding receipts account. Test the posting and reconciliation sequence in staging with your accountant.
2. Give the billing user the coaching **Accountant** role and separately grant Odoo **Invoicing** access. Coaching Administrator alone does not grant billing rights.
3. Create a service product and an active income account for the company. Under **Fees → Fee Structures**, select them and choose either no tax or a single price-included sales tax. Use a new structure when changing terms already linked to a plan.
4. Verify one test invoice uses the intended income account, currency, payer and tax. Check that registering a payment creates the expected accounting entry and reconciles the receivable. Complete bank reconciliation separately as required by your journal setup.

## 3. From enquiry to admission

1. In **Enquiries → All Enquiries**, record the prospect's name, phone, course, source and counsellor. Set the next follow-up time. Use **Follow-ups** and **Complete follow-up** to record a call. Schedule the next call if needed.
2. Choose **Schedule demo** and enter subject, faculty, room and times. Check the calendar in **Demo Classes**. Once the demo ends, record the outcome and feedback. Rescheduling or cancelling requires a reason.
3. Set the enquiry stage to Interested. Resolve outstanding demos. For an attended demo, choose **Send to reception** from that demo to retain its link. For a direct enquiry use **Review conversion** and **Send to reception**. Conversion finishes when the admission is confirmed.
4. In **Students → All Students**, search for an existing profile, including archived records. Check duplicate warnings before adding the student, guardian, emergency details and documents. A shared family phone can match several students.
5. In **Admissions → Admission Handoffs**, choose **Open admission**. Select the student and batch, enter the agreed fee and save. For a walk-in, start in **All Admissions**. The manager checks dates and available seats, then selects **Confirm admission**. A draft does not reserve a seat. New drafts display a temporary DRAFT/ reference. Confirmation assigns the admission number and time. Drafts numbered before the upgrade keep their original number.

## 4. Collect fees

The manager creates one plan under **Fees → Fee Plans** for the active admission. Select payer, structure, first due date and installment count. Course fee plus admission fee must equal the agreed fee. Enter a reason for a discount. Check the net amount and select **Approve plan and discount**. Approval locks the terms.

The accountant selects **Generate installments**, then opens **Fees → Installments**. Choose **Create invoice**, check the draft and post it in Odoo. Use the invoice payment action and select the configured journal and method. Reopen the installment to check receipts and the balance. **Open invoice** returns to the existing invoice. Use native credit notes to correct posted invoices. Credits, refunds and cash receipts are separate figures.

For a ₹30,000 plan split into three equal monthly installments, reconciling the first ₹10,000 leaves ₹20,000 outstanding. Unbilled installments can be outstanding. Only balances past their due date are overdue.

## 5. Record attendance and results

- Faculty open **Attendance → Mark Attendance → Open register** once a class has started. The roster reflects membership at class start. Fill blank marks with Present, Late, Absent or Excused, adjust exceptions and select **Confirm**. A manager uses **Attendance History → Correct** with a reason for a confirmed mark.
- The coordinator creates **Examinations → Test Types**, then a test in **Tests** with the batch, subject, faculty, test time, maximum and pass marks. Select **Conduct test** when it starts. The assigned teacher selects **Enter marks**. Enter 0 for a zero score, A for absence and leave missing work blank.
- The coordinator selects **Review and lock**, then **Publish**, or **Return for marking** if revision is needed. Complete missing entries before review. A manager can correct a published mark with a reason from **Published Results**. Publication makes results available to authorised staff.

## 6. Transfer and verify

Open an active record in **Admissions → All Admissions**. Record the admission number, balance and original class results. Choose **Transfer Batch**, select an available batch for the same course and company, and enter a reason. Leave effective time empty to transfer now. An explicit time must fall between opening and confirming the wizard. If the seat was taken, reopen the wizard and choose another available batch.

Check **Batch history** for the end of the first membership and the start of the second. Review **Admissions → Transfer History**. Verify both batches' seat counts and reopen the original admission. Its number and fee plan stay the same. Existing attendance and results stay with the original batch. Use **Complete or cancel** with a reason to close an admission. Review unpaid invoices separately.

## 7. Read the demo and print a report

In the fictional academy, open **Dashboard**, choose GPSC Foundation and the Foundation term. Select a card to inspect the underlying records. The period controls apply to period analysis. Current activity and fee balances are snapshots. The financial section is restricted to managers and finance staff.

Open Aryan Patel's admission and select **Student Progress**. Apply date or subject filters as needed. Clear them for the full history and select **Print progress**. His 22 present and one late class count as 23 attended out of 25, or 92%. Excused sessions are excluded. The three numeric test percentages are 64%, 72% and 86%, averaging 74%. Check that GPSC Morning A is shown for the earlier work although Aryan now attends GPSC Evening B.

Use the Print menu on eligible records for admission confirmation, student information, batch list, timetable, fee statement, outstanding fees, attendance, published results and transfer history. The progress wizard provides the tenth report. If an action is missing, check the record state, assigned teacher, active companies and role before changing permissions.

For help, contact [Golok Technology](mailto:patelyash.gokul@gmail.com) with the role, version and redacted steps.
