# Change log

## 20.0.1.0.22 · Admission numbering

- New drafts receive a temporary reference. Confirmation assigns the official number and timestamp.
- Upgrading preserves all existing admission numbers, including numbers already issued to drafts.

## 20.0.1.0.21 · Release candidate

- Added indexes for company and counsellor enquiry lists.
- Reused dashboard filter data and grouped current membership counts to reduce database work.
- Added regression tests for queue order, assignment and seat counts.

## 20.0.1.0.20 · Release candidate

- Expanded regression coverage for intake, timetables, capacity, transfers, accounting, attendance and publication.

## 20.0.1.0.19 · Release candidate

- Added a book and sunrise icon to the Coaching Centre menu and an animated banner to the app description. Both assets are included in the manifest.

## 20.0.1.0.18 · Release candidate

- Documented the optional server package for Markdown attachment previews in Odoo Mail. The add-on dependencies and business logic are unchanged.

## 20.0.1.0.17 · Release candidate

- Deferred the fictional academy's accounting setup until Odoo finishes loading its registry. This keeps the generic chart and the academy's own invoice and payment together without loading additional accounting examples.
- Added coverage for initial demo loading, repeated requests and loading demos on an already running registry.


## 20.0.1.0.16 · Release candidate

- Added a regression check for menu actions and their configured views. The previous build's business workflows and data model are unchanged.
- This build includes 18 in-product views and report captures, the English staff guide and Gujarati setup instructions. See [installation and upgrades](README.md) before using it in a staging database.
- For an existing 20.0 installation, retain the technical folder name `gt_coaching_centre`. Check a transferred admission, the original membership dates, a posted receipt and its remaining balance after updating. The optional sample academy belongs in a disposable database.

## 20.0.1.0.15

- Added an English product page with a guided tour of the fictional academy.
- Added installation, upgrade and accounting instructions, an English staff guide and Gujarati setup instructions.

## 20.0.1.0.14

- Added the optional Golok Career Academy dataset, with full class rosters, published results, a reconciled payment and a completed transfer.

## 20.0.1.0.13

- Added a reason for new nonzero discount approvals, restricted financial fields, and extended access checks to company-specific wizards, exports and linked files. Earlier approvals retain their recorded details.

## 20.0.1.0.12

- Added a dashboard with role-based cards, company and academic filters, and links to the corresponding records.

## Earlier 20.0 builds

- Introduced enquiries, demos, student profiles, admissions and academic scheduling.
- Added installment billing, attendance, examinations, transfers, progress reports and business analysis.

See the [upgrade instructions](README.md) before replacing an installed version.
