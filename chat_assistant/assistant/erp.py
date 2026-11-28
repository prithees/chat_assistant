import re

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, getdate, nowdate

from chat_assistant.assistant import catalog, guard, sql

SHOWN = 5
PARTY = {"Customer": ("customer_name", "Sales Invoice", "customer", "Sales Order"), "Supplier": ("supplier_name", "Purchase Invoice", "supplier", "Purchase Order")}


def available():
	return "erpnext" in frappe.get_installed_apps()


def _words(text):
	return [word for word in re.findall(r"[a-z0-9]+", cstr(text).lower()) if len(word) > 1][:6]


def _like(column, words):
	return " AND ".join(f"{column} LIKE {frappe.db.escape('%' + word + '%')}" for word in words)


def _company(value):
	if cstr(value).strip().lower() == "all":
		return None
	return cstr(value).strip() or frappe.db.get_default("company")


def stock_level(args):
	user = frappe.session.user
	allowed = sql.tables(user)
	if "Stock Ledger Entry" not in allowed or "Item" not in allowed:
		return {"error": _("Stock is not visible to you.")}
	day = guard.date(args.get("as_of"), _("Date")) or nowdate()
	company = _company(args.get("company"))
	# Ledger conditions go inside the "latest entry" step; item conditions apply after it.
	where = ["sle.`is_cancelled` = 0", "sle.`docstatus` < 2", f"sle.`posting_date` <= {frappe.db.escape(day)}"]
	pick = []
	if company:
		where.append(f"sle.`company` = {frappe.db.escape(company)}")
	item = cstr(args.get("item")).strip()
	if item:
		if frappe.db.exists("Item", item):
			pick.append(f"i.`name` = {frappe.db.escape(item)}")
		else:
			words = _words(item)
			if words:
				pick.append("(" + " OR ".join(f"({_like(column, words)})" for column in ("i.`item_code`", "i.`item_name`", "i.`item_group`")) + ")")
	place = cstr(args.get("warehouse")).strip()
	if place:
		if frappe.db.exists("Warehouse", place):
			where.append(f"sle.`warehouse` = {frappe.db.escape(place)}")
		else:
			words = _words(place)
			if words and not frappe.db.sql(f"SELECT `name` FROM `tabWarehouse` w WHERE {_like('w.`name`', words)} LIMIT 1"):
				return {"error": _("No warehouse called {0}. Leave warehouse empty unless the user named one.").format(place), "warehouses": frappe.get_list("Warehouse", filters={"is_group": 0}, pluck="name", limit_page_length=15)}
			if words:
				where.append(f"({_like('sle.`warehouse`', words)})")
	group = args.get("group_by") or "item_warehouse"
	keys = {"item": ["i.`name` AS item_code", "i.`item_name`", "i.`stock_uom`"], "warehouse": ["l.`warehouse`"], "item_group": ["i.`item_group`"],
		"item_warehouse": ["i.`name` AS item_code", "i.`item_name`", "i.`stock_uom`", "l.`warehouse`"]}.get(group)
	if not keys:
		return {"error": _("group_by must be item, warehouse, item_group or item_warehouse.")}
	grouped = ", ".join(key.split(" AS ")[0] for key in keys)
	# The balance of an item in a warehouse is qty_after_transaction / stock_value of its latest ledger entry, as in ERPNext's
	# Stock Balance and Bin. Adding up actual_qty misses Stock Reconciliation entries, which set the balance with actual_qty 0.
	latest = ("WITH latest AS (SELECT sle.`item_code`, sle.`warehouse`, sle.`qty_after_transaction` AS qty, sle.`stock_value` AS value, "
		"ROW_NUMBER() OVER (PARTITION BY sle.`item_code`, sle.`warehouse` ORDER BY sle.`posting_date` DESC, sle.`posting_time` DESC, sle.`creation` DESC) AS place "
		f"FROM `Stock Ledger Entry` sle WHERE {' AND '.join(where)}) ")
	body = f"FROM latest l JOIN `Item` i ON i.`name` = l.`item_code` WHERE {' AND '.join(['l.`place` = 1'] + pick)}"
	query = (f"{latest}SELECT {', '.join(keys)}, SUM(l.`qty`) AS qty, SUM(l.`value`) AS value {body} GROUP BY {grouped} "
		"HAVING ABS(SUM(l.`qty`)) > 0.0001 OR ABS(SUM(l.`value`)) > 0.01 ORDER BY value DESC")
	totals_query = f"{latest}SELECT i.`stock_uom`, SUM(l.`qty`) AS qty, SUM(l.`value`) AS value {body} GROUP BY i.`stock_uom` ORDER BY value DESC"
	rows, _used = sql.run(query, user)
	cut = bool(getattr(frappe.local, "chat_assistant_sql_truncated", False))
	totals, _used = sql.run(totals_query, user)
	result = {"as_of": day, "company": company or _("all companies"), "row_count": len(rows), "more_exist": cut,
		"qty_by_unit": [{"unit": row["stock_uom"], "qty": flt(row["qty"], 3)} for row in totals if abs(flt(row["qty"])) > 0.0001],
		"total_value": flt(sum(flt(row["value"]) for row in totals), 2), "rows": rows[:60],
		"note": "Quantities in different units must never be added together."}
	if cstr(args.get("unit")).strip():
		_in_unit(result, rows, cstr(args.get("unit")).strip())
	from chat_assistant.assistant import tools
	frappe.local.chat_assistant_queries = (getattr(frappe.local, "chat_assistant_queries", None) or []) + [query]
	result.update(tools._present(rows, {"type": "sql", "sql": query}, args.get("show") or "auto"))
	if result.get("shown_as_table"):
		result["rows"] = result["rows"][:tools.TABLE_PREVIEW]
	return result


UNIT_WORDS = {"kg": "kg", "kgs": "kg", "kilo": "kg", "kilos": "kg", "kilogram": "kg", "kilograms": "kg", "g": "gram", "gm": "gram", "gms": "gram", "grams": "gram", "ton": "tonne", "tons": "tonne", "tonnes": "tonne",
	"mtr": "meter", "mtrs": "meter", "metre": "meter", "metres": "meter", "meters": "meter", "nos": "nos", "no": "nos", "pcs": "nos", "pieces": "nos", "piece": "nos", "ltr": "litre", "liter": "litre", "liters": "litre", "litres": "litre",
	"bags": "bag", "boxes": "box"}


def _unit_key(text):
	low = re.sub(r"[^a-z]", "", cstr(text).lower())
	return UNIT_WORDS.get(low, low)


def _in_unit(result, rows, unit):
	wanted = _unit_key(unit)
	items = list({row.get("item_code") for row in rows if row.get("item_code")})[:200]
	if not items:
		result["unit_note"] = _("Group by item to convert to {0}.").format(unit)
		return
	factors = {}
	for row in frappe.get_all("UOM Conversion Detail", filters={"parenttype": "Item", "parent": ("in", items)}, fields=["parent", "uom", "conversion_factor"]):
		if _unit_key(row.uom) == wanted and flt(row.conversion_factor):
			factors[row.parent] = (row.uom, flt(row.conversion_factor))
	weights = {row.name: row for row in frappe.get_all("Item", filters={"name": ("in", items)}, fields=["name", "weight_per_unit", "weight_uom"])}
	missing = []
	for row in rows:
		code = row.get("item_code")
		if not code:
			continue
		if _unit_key(row.get("stock_uom")) == wanted:
			row[f"qty_in_{wanted}"] = flt(row["qty"], 3)
		elif code in factors:
			uom, factor = factors[code]
			row[f"qty_in_{wanted}"] = flt(flt(row["qty"]) / factor, 3)
			row["conversion"] = _("1 {0} = {1} {2}, as set on the item").format(uom, factor, row.get("stock_uom"))
		elif weights.get(code) and flt(weights[code].weight_per_unit) and _unit_key(weights[code].weight_uom) == wanted:
			row[f"qty_in_{wanted}"] = flt(flt(row["qty"]) * flt(weights[code].weight_per_unit), 3)
			row["conversion"] = _("1 {0} weighs {1} {2}, as set on the item").format(row.get("stock_uom"), weights[code].weight_per_unit, weights[code].weight_uom)
		else:
			missing.append(code)
	if missing:
		result["no_conversion"] = missing[:20]
	result["unit_note"] = ("Give the quantity in the unit asked and say the conversion used, as written. If a conversion looks backwards (for example 1 Kg = 34 Bag), say the item's unit setting may be the wrong way round. "
		"For items in no_conversion, give the stock unit quantity and say the item has no conversion to that unit.")


def _find_party(party_type, text):
	title = PARTY[party_type][0]
	if frappe.db.exists(party_type, text):
		return [text]
	words = _words(text)
	if not words:
		return []
	filters = [[party_type, title, "like", f"%{word}%"] for word in words]
	return frappe.get_list(party_type, filters=filters, pluck="name", limit_page_length=6)


def party_summary(args):
	from chat_assistant.assistant import tools
	text = cstr(args.get("party")).strip()
	if not text:
		return {"error": _("Give the customer or supplier.")}
	kinds = [args["party_type"]] if args.get("party_type") in PARTY else list(PARTY)
	found = []
	for kind in kinds:
		if frappe.has_permission(kind, "read"):
			found.extend((kind, name) for name in _find_party(kind, text))
	if not found:
		return {"error": _("No customer or supplier called {0}.").format(text), "hint": "Try match_name."}
	if len(found) > 1:
		return {"error": _("Several match. Ask which one."), "matches": [{"party_type": kind, "name": name} for kind, name in found]}
	kind, party = found[0]
	if not tools._within_scope(kind, party) or not frappe.has_permission(kind, "read", doc=party):
		return {"error": _("{0} is not visible to you.").format(party)}
	title, invoice, field, order = PARTY[kind]
	company = cstr(args.get("company")).strip() or None
	today = getdate(nowdate())
	label = frappe.db.get_value(kind, party, title) or party
	out = {"party_type": kind, "party": party, "name": label, "company": company or _("all companies"), "currency": frappe.db.get_default("currency")}
	if frappe.has_permission("GL Entry", "read"):
		from erpnext.accounts.utils import get_balance_on
		companies = [company] if company else frappe.get_all("GL Entry", filters={"party_type": kind, "party": party, "is_cancelled": 0}, pluck="company", distinct=True)
		balances = []
		for name in companies:
			try:
				value = flt(get_balance_on(party_type=kind, party=party, company=name, date=str(today)), 2)
			except Exception:
				frappe.local.message_log = []
				continue
			meaning = _("{0} owes us {1}").format(label, abs(value)) if value > 0 else _("we owe {0} {1}").format(label, abs(value)) if value < 0 else _("nothing is due either way")
			balances.append({"company": name, "balance": value, "meaning": meaning})
		out["ledger"] = balances
	if frappe.has_permission(invoice, "read"):
		base = {field: party, "docstatus": 1}
		if company:
			base["company"] = company
		unpaid = frappe.get_list(invoice, filters=tools._scope(invoice, {**base, "outstanding_amount": ("!=", 0)}), fields=["name", "company", "posting_date", "due_date", "grand_total", "outstanding_amount"],
			order_by="due_date asc", limit_page_length=500)
		overdue = [row for row in unpaid if row.due_date and getdate(row.due_date) < today and flt(row.outstanding_amount) > 0]
		out["unpaid_invoices"] = {"count": len(unpaid), "outstanding": flt(sum(flt(row.outstanding_amount) for row in unpaid), 2), "overdue_count": len(overdue),
			"overdue_amount": flt(sum(flt(row.outstanding_amount) for row in overdue), 2), "oldest_due": str(unpaid[0].due_date) if unpaid else None,
			"invoices": [dict(row) for row in unpaid[:SHOWN]]}
		out["last_invoices"] = [dict(row) for row in frappe.get_list(invoice, filters=tools._scope(invoice, base), fields=["name", "posting_date", "grand_total", "status"], order_by="posting_date desc", limit_page_length=SHOWN)]
	if frappe.has_permission(order, "read"):
		base = {field: party, "docstatus": 1, "status": ("not in", ["Closed", "Completed", "On Hold"])}
		if company:
			base["company"] = company
		open_orders = frappe.get_list(order, filters=tools._scope(order, base), fields=["name", "transaction_date", "grand_total", "status", "per_billed"], order_by="transaction_date desc", limit_page_length=100)
		out["open_orders"] = {"count": len(open_orders), "value": flt(sum(flt(row.grand_total) for row in open_orders), 2), "orders": [dict(row) for row in open_orders[:SHOWN]]}
	if frappe.has_permission("Payment Entry", "read"):
		base = {"party_type": kind, "party": party, "docstatus": 1}
		if company:
			base["company"] = company
		payments = frappe.get_list("Payment Entry", filters=tools._scope("Payment Entry", base), fields=["name", "company", "posting_date", "paid_amount", "payment_type", "mode_of_payment", "unallocated_amount"],
			order_by="posting_date desc", limit_page_length=200)
		received = [row for row in payments if row.payment_type == "Receive"]
		paid = [row for row in payments if row.payment_type == "Pay"]
		out["payments"] = {"received_from_them": flt(sum(flt(row.paid_amount) for row in received), 2), "paid_to_them": flt(sum(flt(row.paid_amount) for row in paid), 2),
			"received_not_yet_matched_to_invoices": flt(sum(flt(row.unallocated_amount) for row in received), 2), "paid_not_yet_matched_to_invoices": flt(sum(flt(row.unallocated_amount) for row in paid), 2),
			"latest": [{**dict(row), "direction": _("received from them") if row.payment_type == "Receive" else _("paid to them") if row.payment_type == "Pay" else row.payment_type} for row in payments[:SHOWN]]}
	out["note"] = "Use the ledger meaning as written; it already says who owes whom. Name the company when there is more than one."
	return out


def _accounts(text, company):
	if frappe.db.exists("Account", text):
		return [text]
	words = _words(text)
	if not words:
		return []
	filters = [["Account", "account_name", "like", f"%{word}%"] for word in words]
	if company:
		filters.append(["Account", "company", "=", company])
	found = frappe.get_list("Account", filters=filters + [["Account", "disabled", "=", 0]], pluck="name", order_by="lft asc", limit_page_length=9)
	if not found:
		found = frappe.get_list("Account", filters=[["Account", "account_type", "like", f"%{words[0]}%"], ["Account", "disabled", "=", 0]] + ([["Account", "company", "=", company]] if company else []),
			pluck="name", order_by="lft asc", limit_page_length=9)
	return found


def account_balance(args):
	if not frappe.has_permission("GL Entry", "read") or not frappe.has_permission("Account", "read"):
		return {"error": _("Account balances are not visible to you.")}
	from erpnext.accounts.utils import get_balance_on
	day = guard.date(args.get("as_of"), _("Date")) or nowdate()
	company = cstr(args.get("company")).strip() or None
	found = _accounts(cstr(args.get("account")).strip(), company)
	if not found:
		return {"error": _("No account called {0}.").format(args.get("account") or ""), "hint": "Try match_name with doctypes ['Account']."}
	rows = []
	for name in found[:8]:
		if not frappe.has_permission("Account", "read", doc=name):
			continue
		account = frappe.db.get_value("Account", name, ["company", "root_type", "account_type", "is_group", "account_currency"], as_dict=True)
		try:
			value = flt(get_balance_on(account=name, date=day, company=account.company), 2)
		except Exception:
			frappe.local.message_log = []
			continue
		side = _("debit") if value > 0 else _("credit") if value < 0 else ""
		rows.append({"account": name, "company": account.company, "type": account.account_type or account.root_type, "group": bool(account.is_group), "currency": account.account_currency,
			"balance": value, "meaning": _("{0} balance of {1}").format(side, abs(value)) if side else _("no balance")})
	if not rows:
		return {"error": _("Those accounts are not visible to you.")}
	return {"as_of": day, "accounts": rows, "more": len(found) > 8,
		"note": "balance is debit minus credit. For bank, cash and other assets a debit balance is money held; for loans, payables and other liabilities a credit balance is money owed. A group account includes all accounts under it."}
