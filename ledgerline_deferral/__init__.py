# Part of Ledgerline. See LICENSE file for full copyright and licensing details.
from . import models  # isort: skip
from . import services  # isort: skip
from . import handlers  # isort: skip - after ledgerline_reports registers the handler base
from . import wizard  # isort: skip


def _ledgerline_deferral_post_init(env):
    companies = env["res.company"].search([("chart_template", "!=", False)])
    for company in companies:
        company._ledgerline_deferral_set_defaults(company.chart_template)
