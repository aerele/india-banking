import os

import frappe
from frappe.query_builder import DocType

from india_banking.default import BANK_CARD_COLORS

ICON_DIR = frappe.get_app_path(
	"india_banking", "public", "assets", "bank-logos", "icons"
)


def get_bank_icon(bank_name):
	basename = bank_name.replace(" ", "_")
	for ext in ("svg", "png"):
		filename = f"{basename}.{ext}"
		if os.path.exists(os.path.join(ICON_DIR, filename)):
			return f"/assets/india_banking/assets/bank-logos/icons/{filename}"
	return None


@frappe.whitelist()
def get_standard_bank():
	bank_details = []
	available_banks = frappe.db.get_list("Bank", {"is_standard": 1}, pluck="name")
	connected_banks = set(
		frappe.db.get_list(
			"Bank Account",
			{"is_company_account": 1, "disabled": 0},
			pluck="bank",
		)
	)
	for bank in available_banks:
		bank_details.append(
			{
				"name": bank,
				"logo": get_bank_icon(bank),
				"status": "Connected" if bank in connected_banks else "Available",
			}
		)

	return bank_details


@frappe.whitelist()
def get_connected_bank_accounts():
	frappe.has_permission("Bank Account", "read", throw=True)

	connector = DocType("India Banking Connector")
	bank_account = DocType("Bank Account")
	connected_accounts = frappe.qb.from_(connector).select(connector.bank_account)
	connected_banks = (
		frappe.qb.get_query(
			"Bank Account",
			fields=["name", "account_name", "bank", "branch_code"],
			ignore_permissions=False,
		)
		.where(bank_account.name.isin(connected_accounts))
		.run(as_dict=True)
	)

	for row in connected_banks:
		bank_name = row.pop("bank", None)
		colors = BANK_CARD_COLORS.get(bank_name, ["#1a1a2e", "#ffffff"])
		row.update(
			{
				"bank_name": bank_name,
				"primary_color": colors[0],
				"secondary_color": colors[1],
			}
		)
		if bank_name:
			row.logo = f"/assets/india_banking/assets/bank-logos/{bank_name.replace(' ', '_')}.png"

	return connected_banks
