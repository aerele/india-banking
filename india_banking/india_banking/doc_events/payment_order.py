import ast

import frappe
from erpnext.accounts.doctype.accounting_dimension.accounting_dimension import (
	get_accounting_dimensions,
)
from erpnext.accounts.doctype.payment_entry.payment_entry import get_split_invoice_rows
from frappe import _, parse_json
from frappe.query_builder import DocType
from frappe.query_builder.functions import Sum
from frappe.utils import flt, nowdate

from india_banking.utils import get_bank_payment_naming_series


@frappe.whitelist()
def cancel_pending_payments(data):
	if isinstance(data, str) or isinstance(data, dict):
		data = parse_json(data)

	success_count = 0
	frappe.flags.cancelling_from_payment_order = True
	try:
		for d in data:
			d = parse_json(d)
			if d.row_name:
				if d.status == "Failed":
					frappe.db.set_value(
						"Payment Order Summary",
						d.row_name,
						{"payment_status": "Failed", "payment_initiated": 1},
					)

					if d.payment_entry:
						payment_entry_doc = frappe.get_doc("Payment Entry", d.payment_entry)
						if payment_entry_doc.docstatus == 1:
							payment_entry_doc.cancel()

						po_name, summary_message = frappe.db.get_value(
							"Payment Order Summary", d.row_name, ["parent", "message"]
						) or (None, None)
						po_name = d.get("payment_order") or po_name
						reason = (summary_message or "").strip()
						remark = f"Cancelled from Payment Order {po_name}" + (
							f" - {reason}" if reason else ""
						)
						frappe.db.set_value(
							"Payment Entry",
							payment_entry_doc.name,
							{"custom_remarks": 1, "remarks": remark},
						)

						payment_demand = (
							payment_entry_doc.get("custom_payment_demand_reference")
							or payment_entry_doc.get("custom_reference_payment_demand")
							or payment_entry_doc.get("reference_payment_demand")
						)
						if payment_demand and frappe.db.exists("Payment Demand", payment_demand):
							pd_doc = frappe.get_doc("Payment Demand", payment_demand)
							if pd_doc.docstatus == 1:
								pd_doc.flags.ignore_permissions = True
								pd_doc.flags.ignore_links = True
								pd_doc.cancel()
								pd_updates = {"remarks": remark}
								if pd_doc.meta.has_field("workflow_state"):
									pd_updates["workflow_state"] = "Cancelled"
								frappe.db.set_value(
									"Payment Demand",
									payment_demand,
									pd_updates,
									update_modified=True,
								)

					process_payment_requests(d.row_name)

					success_count += 1
	finally:
		frappe.flags.cancelling_from_payment_order = False
	if success_count:
		frappe.msgprint(_(f"{success_count} payment(s) updated"))


def process_payment_requests(payment_order_summary):
	pos = frappe.get_doc("Payment Order Summary", payment_order_summary)

	summary_references = ast.literal_eval(pos.summary_references)
	for reference in summary_references:
		payment_request = frappe.get_value(
			"Payment Order Reference", reference, "payment_request"
		)
		if payment_request:
			pr_doc = frappe.get_doc("Payment Request", payment_request)
			pr_doc.check_if_payment_entry_exists()
			pr_doc.set_as_cancelled()
			pr_doc.db_set("docstatus", 2)


@frappe.whitelist()
def make_payment_entries(docname):
	def _append_reference(
		pe, reference, reference_amount, allocated_amount=None, payment_term=None
	):
		pe.append(
			"references",
			{
				"reference_doctype": reference.reference_doctype,
				"reference_name": reference.reference_name,
				"total_amount": flt(reference_amount),
				"allocated_amount": flt(allocated_amount) or flt(reference_amount),
				"payment_term": payment_term,
				"payment_request": reference.payment_request,
			},
		)

	payment_order_doc = frappe.get_doc("Payment Order", docname)
	"""create entry"""
	frappe.flags.ignore_account_permission = True
	try:
		for row in payment_order_doc.summary:
			if not row.summary_references:
				# Restricting 'NOT EXISTS' summary references.
				frappe.throw(_("Summary reference mismatch"))

			pe = frappe.new_doc("Payment Entry")
			# update bank payment naming series
			series = get_bank_payment_naming_series(
				payment_order_doc.company, "Payment Entry"
			)
			if series and series != pe.naming_series:
				pe.naming_series = series

			pe.payment_type = "Pay"
			pe.payment_entry_type = "Pay"
			pe.company = payment_order_doc.company
			pe.cost_center = row.cost_center
			pe.project = row.project
			pe.posting_date = nowdate()

			if frappe.get_single(
				"India Banking Settings"
			).use_payment_order_date_as_payment_entry_date:
				pe.posting_date = payment_order_doc.posting_date

			pe.mode_of_payment = "Wire Transfer"
			pe.party_type = row.party_type
			pe.party = row.party
			pe.bank_account = payment_order_doc.company_bank_account
			pe.party_bank_account = row.bank_account

			if pe.party_type == "Supplier":
				pe.ensure_supplier_is_not_blocked()

			pe.payment_order = payment_order_doc.name
			pe.paid_from = payment_order_doc.account

			if row.account:
				pe.paid_to = row.account

			pe.paid_from_account_currency = "INR"
			pe.paid_to_account_currency = "INR"
			pe.paid_amount = row.amount
			pe.received_amount = row.amount
			pe.letter_head = frappe.db.get_value(
				"Letter Head", {"is_default": 1}, "name"
			)
			pe.source_doctype = payment_order_doc.payment_order_type

			for dimension in get_accounting_dimensions():
				pe.update({dimension: row.get(dimension, "")})

			summary_references = ast.literal_eval(row.summary_references)
			in_progress_term_alloc = {}

			for sr_name in summary_references:
				reference = frappe.get_doc("Payment Order Reference", sr_name)
				reference_amount = (
					flt(reference.amount)
					if reference.amount is not None
					else flt(
						frappe.db.get_value(
							"Payment Request",
							reference.payment_request,
							"net_total",
						)
					)
				)
				payment_term = frappe.db.get_value(
					"Payment Request",
					reference.payment_request,
					"payment_term",
				)

				if not payment_term:
					template = frappe.db.get_value(
						reference.reference_doctype,
						reference.reference_name,
						"payment_terms_template",
					)
					if template:
						splited_invoice_rows = get_split_invoice_rows(
							frappe._dict({"voucher_no": reference.reference_name}),
							template,
							exc_rates={
								reference.reference_name: frappe.get_doc(
									reference.reference_doctype,
									reference.reference_name,
								)
							},
						)
						is_term_applied = frappe.db.get_value(
							"Payment Terms Template",
							template,
							"allocate_payment_based_on_payment_terms",
						)
						if splited_invoice_rows and is_term_applied:
							per_qb = DocType("Payment Entry Reference")
							for term_row in splited_invoice_rows:
								if reference_amount <= 0:
									break

								term_key = (
									reference.reference_name,
									term_row.get("payment_term"),
								)

								db_term_paid = flt(
									(
										frappe.qb.from_(per_qb)
										.select(Sum(per_qb.allocated_amount))
										.where(
											(
												per_qb.reference_doctype
												== reference.reference_doctype
											)
											& (
												per_qb.reference_name
												== reference.reference_name
											)
											& (
												per_qb.payment_term
												== term_row.get("payment_term")
											)
											& (per_qb.docstatus == 1)
										)
									).run()[0][0]
								)
								term_paid = db_term_paid + flt(
									in_progress_term_alloc.get(term_key, 0)
								)

								per = (
									flt(
										frappe.db.get_value(
											"Payment Term",
											term_row.get("payment_term"),
											"invoice_portion",
										)
									)
									/ 100
								)
								invoice_amount = flt(
									frappe.db.get_value(
										reference.reference_doctype,
										reference.reference_name,
										"grand_total",
									)
								)
								to_be_pay = per * invoice_amount
								paid_amount = min(
									reference_amount, to_be_pay - term_paid
								)
								if paid_amount > 0:
									_append_reference(
										pe,
										reference,
										to_be_pay,
										allocated_amount=paid_amount,
										payment_term=term_row.get("payment_term"),
									)
									reference_amount -= paid_amount
									in_progress_term_alloc[term_key] = (
										in_progress_term_alloc.get(term_key, 0)
										+ paid_amount
									)
						else:
							_append_reference(pe, reference, reference_amount)
					else:
						_append_reference(pe, reference, reference_amount)
				else:
					_append_reference(
						pe, reference, reference_amount, payment_term=payment_term
					)
			pe.update(
				{
					"reference_no": payment_order_doc.name,
					"reference_date": nowdate(),
					"remarks": "Payment Entry from Payment Order - {0}".format(
						payment_order_doc.name
					),
				}
			)
			pe.setup_party_account_field()
			pe.set_missing_values()
			pe.validate()

			group_by_invoices(pe)

			pe.insert(ignore_permissions=True, ignore_mandatory=True)
			submit_on_utr = frappe.db.get_value(
				"India Banking Connector",
				{"bank_account": payment_order_doc.company_bank_account},
				"submit_payment_entry_on_utr",
			) or frappe.db.get_single_value(
				"India Banking Settings", "submit_payment_entry_on_utr"
			)
			if not submit_on_utr:
				pe.submit()

			# add payment entry reference in summary row
			frappe.db.set_value(
				"Payment Order Summary", row.name, "payment_entry", pe.name
			)
	finally:
		frappe.flags.ignore_account_permission = False


def group_by_invoices(self):
	grouped_references = {}
	if self.references:
		for ref in self.references:
			key = (
				ref.reference_name,
				ref.reference_doctype,
				ref.payment_term,
				ref.payment_request,
			)
			if key not in grouped_references:
				grouped_references[key] = ref
			else:
				grouped_references[key].allocated_amount += ref.allocated_amount
		self.references = list(grouped_references.values())
