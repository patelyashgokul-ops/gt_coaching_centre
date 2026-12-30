# Coaching Centre Management System

Golok Technology · Product 184 · Odoo 20.0 Community · `gt_coaching_centre`

Use one student profile across courses. Each admission holds its own batch history, fees and results. A transfer closes one membership and opens another while keeping the original records available for reporting.

## Install

For Markdown attachment previews in Odoo Mail, install `markdown2` in the Python environment used by the Odoo service before restarting it. The tested command is `python -m pip install markdown2==2.5.6`. Check the environment with `python -m pip check`. This package is optional for coaching workflows and is installed separately from the add-on.

1. Back up the database and filestore. Check a restore in a staging environment. Use a server where custom Python add-ons are supported.
2. Place the single `gt_coaching_centre` folder in a directory on the server's addons path. Keep one copy. Its manifest requires `base`, `mail`, `web` and `account`. Use a working Odoo PDF renderer for printable reports.
3. Restart Odoo. As a system administrator, enable developer mode, open Apps, update the apps list, find **Coaching Centre Management System** and install it. For a command-line installation, replace the example configuration and database names below. Stop any other server processes using that database first.

```sh
python odoo-bin -c odoo.conf -d staging_database -i gt_coaching_centre --stop-after-init
```

4. Restart normal service. Set the company, currency and time zone. Assign a Coaching Administrator in Users. Follow the [English user guide](doc/user-guide.md) for roles, accounting setup and a first admission. [ગુજરાતી સેટઅપ](doc/setup-gu.md) covers the same initial configuration.
5. Verify the dashboard opens for the intended role. Check the student and admission sequences under Configuration. Create a sample draft in staging and check that the seat count changes only after confirmation.

**Demo data** is for a disposable database with demo loading enabled. It creates Golok Career Academy, fictional staff and students, an INR chart, a posted invoice and a payment. No login passwords are included. An existing company with the same name causes the demo to be skipped. A normal installation without demos leaves these sample records out.

## Upgrade within Odoo 20.0

Read the [change log](CHANGELOG.md). Restore the current database and matching filestore to staging. Save the old add-on, replace its folder with the new version and run the following against staging with other Odoo workers stopped.

```sh
python odoo-bin -c odoo.conf -d staging_database -u gt_coaching_centre --stop-after-init
```

Restart the server. Check one current admission, a transfer history, a reconciled installment, role visibility and a progress PDF. Repeat the verified procedure in a maintenance window after a fresh backup. If it fails, restore the matching code, database and filestore together. Uninstalling the module is not an upgrade procedure.

## Scope and support

Staff use the Odoo backend. This release excludes student and parent portals, WhatsApp, biometrics, LMS, online exams, payroll and native mobile apps. It targets Odoo 20.0 Community. Check local accounting configuration with your accountant before posting.

For support, email [patelyash.gokul@gmail.com](mailto:patelyash.gokul@gmail.com) with the installed build, Odoo version, role, reproduction steps and a redacted screenshot. Omit passwords and identifiable student information. [Request a Demo](mailto:patelyash.gokul@gmail.com?subject=Coaching%20Centre%20Management%20System%20-%20Demo%20Request).
