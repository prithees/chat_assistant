"""What-if: try a price, cost or volume change on the company's real sales without touching any record.

The baseline is read from submitted sales invoices through the same permission-filtered queries as every other lookup.
The model is plain arithmetic in Python: the AI only sets up the scenario and words the result, it never makes up a
figure. Assumptions are returned apart from the data, and the card in the chat re-runs the same arithmetic in the
browser when the sliders move, with no new AI call.

Cost of goods sold, per invoice line, is the first of:
  1. the line's own cost at sale (incoming_rate, set when stock moved with the invoice),
  2. the item's current stock valuation (Bin),
  3. the item's average purchase rate over the last year.
Revenue with none of them is counted in revenue but left out of the margin, and the answer says how much that is."""

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, cstr, flt, formatdate, getdate, nowdate

from chat_assistant.assistant import guard, sql

LIMIT = 0.9          # a change of more than -90% makes no sense for a price, cost or quantity
CEILING = 5.0        # nor one above +500%
TOP_ITEMS = 8
ROW_LIMIT = 500
PRICE_STEPS = (0, 2.5, 5, 7.5, 10)
COST_STEPS = (0, 5, 10, 15)


def _percent(value, label):
	if value in (None, ""):
		return 0.0
	try:
		number = flt(cstr(value).replace("%", "").strip())
	except Exception:
		frappe.throw(_("{0} must be a percentage.").format(label))
	if number / 100 < -LIMIT or number / 100 > CEILING:
		frappe.throw(_("{0} must be between -90% and +500%.").format(label))
	return number


def _period(args):
	start, end = guard.date(args.get("from_date"), _("From")), guard.date(args.get("to_date"), _("To"))
	if start and end:
		return getdate(start), getdate(end)
	months = min(max(cint(args.get("months")) or 3, 1), 24)
	end = getdate(nowdate())
	return getdate(add_days(add_months(end, -months), 1)), end


def _words(text):
	from chat_assistant.assistant.erp import _words as words
	return words(text)


def _like(column, words):
	from chat_assistant.assistant.erp import _like as like
	return like(column, words)


def _scope(args):
	"""Filters on the invoice lines: an item, an item group or a customer, by id or by words in their names."""
	where = []
	item = cstr(args.get("item")).strip()
	if item:
		if frappe.db.exists("Item", item):
			where.append(f"sii.`item_code` = {frappe.db.escape(item)}")
		elif _words(item):
			where.append("(" + " OR ".join(f"({_like(column, _words(item))})" for column in ("sii.`item_code`", "sii.`item_name`")) + ")")
	group = cstr(args.get("item_group")).strip()
	if group:
		where.append(f"sii.`item_group` = {frappe.db.escape(group)}" if frappe.db.exists("Item Group", group) else f"({_like('sii.`item_group`', _words(group))})")
	customer = cstr(args.get("customer")).strip()
	if customer:
		where.append(f"si.`customer` = {frappe.db.escape(customer)}" if frappe.db.exists("Customer", customer) else f"({_like('si.`customer_name`', _words(customer))})")
	return where


def _queries(company, start, end, where, allowed):
	lines = ("SELECT sii.`item_code`, sii.`item_name`, sii.`stock_qty` AS qty, sii.`base_net_amount` AS revenue, "
		"CASE WHEN sii.`incoming_rate` > 0 THEN sii.`incoming_rate` ELSE NULL END AS sale_cost "
		"FROM `Sales Invoice Item` sii JOIN `Sales Invoice` si ON si.`name` = sii.`parent` "
		f"WHERE si.`docstatus` = 1 AND si.`company` = {frappe.db.escape(company)} AND si.`posting_date` BETWEEN {frappe.db.escape(str(start))} AND {frappe.db.escape(str(end))}"
		+ "".join(f" AND {condition}" for condition in where))
	parts, joins, rates = [f"sold AS ({lines})"], [], []
	if "Bin" in allowed:
		parts.append("valued AS (SELECT b.`item_code`, SUM(b.`stock_value`) / NULLIF(SUM(b.`actual_qty`), 0) AS rate FROM `Bin` b WHERE b.`actual_qty` > 0 GROUP BY b.`item_code`)")
		joins.append("LEFT JOIN valued v ON v.`item_code` = l.`item_code`")
		rates.append("v.`rate`")
	if "Purchase Invoice Item" in allowed and "Purchase Invoice" in allowed:
		parts.append("bought AS (SELECT pii.`item_code`, SUM(pii.`base_net_amount`) / NULLIF(SUM(pii.`stock_qty`), 0) AS rate "
			"FROM `Purchase Invoice Item` pii JOIN `Purchase Invoice` pi ON pi.`name` = pii.`parent` "
			f"WHERE pi.`docstatus` = 1 AND pi.`company` = {frappe.db.escape(company)} AND pi.`posting_date` >= {frappe.db.escape(str(add_days(end, -365)))} GROUP BY pii.`item_code`)")
		joins.append("LEFT JOIN bought p ON p.`item_code` = l.`item_code`")
		rates.append("p.`rate`")
	cost = f"COALESCE({', '.join(['l.`sale_cost`'] + rates)})"
	basis = ["SUM(CASE WHEN l.`sale_cost` IS NOT NULL THEN l.`revenue` ELSE 0 END) AS r_sale"]
	if "v.`rate`" in rates:
		basis.append("SUM(CASE WHEN l.`sale_cost` IS NULL AND v.`rate` IS NOT NULL THEN l.`revenue` ELSE 0 END) AS r_valuation")
	if "p.`rate`" in rates:
		earlier = " AND v.`rate` IS NULL" if "v.`rate`" in rates else ""
		basis.append(f"SUM(CASE WHEN l.`sale_cost` IS NULL{earlier} AND p.`rate` IS NOT NULL THEN l.`revenue` ELSE 0 END) AS r_purchase")
	measures = (f"SUM(l.`qty`) AS qty, SUM(l.`revenue`) AS revenue, SUM(l.`qty` * {cost}) AS cost, "
		f"SUM(CASE WHEN {cost} IS NOT NULL THEN l.`revenue` ELSE 0 END) AS costed, " + ", ".join(basis))
	head = "WITH " + ", ".join(parts) + " "
	body = "FROM sold l " + " ".join(joins)
	items = f"{head}SELECT l.`item_code`, MAX(l.`item_name`) AS item_name, {measures} {body} GROUP BY l.`item_code` ORDER BY revenue DESC"
	total = f"{head}SELECT {measures} {body}"
	return items, total


def outcome(base, price, cost, volume):
	"""The scenario's figures from the baseline totals; the card in the browser runs this same arithmetic."""
	p, c, v = price / 100, cost / 100, volume / 100
	revenue = flt(base["revenue"]) * (1 + p) * (1 + v)
	costed = flt(base["costed"]) * (1 + p) * (1 + v)
	spent = flt(base["cost"]) * (1 + c) * (1 + v)
	margin = costed - spent
	return {"revenue": flt(revenue, 2), "cost": flt(spent, 2), "margin": flt(margin, 2), "margin_pct": flt(margin / costed * 100, 2) if costed else None}


def break_even(base, cost, volume):
	"""The price change that keeps the margin amount where it is, after the cost and volume changes."""
	costed, spent = flt(base["costed"]), flt(base["cost"])
	if not costed:
		return None
	c, v = cost / 100, volume / 100
	return flt((((costed - spent) / (1 + v)) + spent * (1 + c)) / costed * 100 - 100, 2)


def simulate(args):
	from chat_assistant.assistant import erp
	if not erp.available():
		return {"error": _("What-if needs ERPNext's sales invoices, which this site does not have.")}
	user = frappe.session.user
	allowed = sql.tables(user)
	if not {"Sales Invoice", "Sales Invoice Item"} <= set(allowed):
		return {"error": _("Sales invoices are not visible to you, so there is no baseline to work from.")}
	price, cost, volume = _percent(args.get("price_change"), _("Price change")), _percent(args.get("cost_change"), _("Cost change")), _percent(args.get("volume_change"), _("Volume change"))
	start, end = _period(args)
	if start > end:
		return {"error": _("The period starts after it ends.")}
	company = erp._company(args.get("company"))
	if not company:
		return {"error": _("Give the company.")}
	where = _scope(args)
	items_query, total_query = _queries(company, start, end, where, allowed)
	try:
		rows, _used = sql.run(items_query, user, allowed, limit=ROW_LIMIT)
		cut = bool(getattr(frappe.local, "chat_assistant_sql_truncated", False))
		totals, _used = sql.run(total_query, user, allowed)
	except Exception as error:
		frappe.local.message_log = []
		return {"error": _("The baseline could not be read: {0}").format(cstr(error)[:300])}
	frappe.local.chat_assistant_queries = (getattr(frappe.local, "chat_assistant_queries", None) or []) + [total_query]
	base = {key: flt((totals[0] if totals else {}).get(key), 2) for key in ("qty", "revenue", "cost", "costed", "r_sale", "r_valuation", "r_purchase")}
	if not base["revenue"]:
		return {"error": _("No submitted sales invoices of {0} between {1} and {2} match, so there is nothing to work from.").format(company, formatdate(start), formatdate(end)),
			"hint": "Say so. A longer period (months) or a wider scope may help."}
	currency = frappe.get_cached_value("Company", company, "default_currency") or sql.currency()
	now = outcome(base, 0, 0, 0)
	then = outcome(base, price, cost, volume)
	uncosted = flt(base["revenue"] - base["costed"], 2)

	def share(part):
		return flt(part / base["revenue"] * 100, 1)

	assumptions = [
		_("Selling prices change by {0}% on every item in scope.").format(price) if price else _("Selling prices stay the same."),
		_("Cost of each item sold changes by {0}%.").format(cost) if cost else _("Costs stay the same."),
		_("Quantities sold change by {0}%.").format(volume) if volume else _("Quantities sold stay the same: no customer reaction to the new price is assumed."),
		_("Taxes, discounts already given, overheads and stock levels are not part of this model."),
	]
	# Returns are negative revenue, so a basis used mostly for returns can come out below zero; only positive shares are named.
	basis = [label.format(share(base.get(key) or 0)) for key, label in (("r_sale", _("cost at sale for {0}% of revenue")), ("r_valuation", _("current stock valuation for {0}%")),
		("r_purchase", _("last year's purchase rate for {0}%"))) if share(base.get(key) or 0) > 0] or [_("none known")]
	data_notes = [_("Baseline: submitted sales invoices of {0} from {1} to {2}, returns included, amounts before tax in {3}.").format(company, formatdate(start), formatdate(end), currency),
		_("Cost basis: {0}.").format(", ".join(basis))]
	if uncosted > 0.01:
		data_notes.append(_("{0}% of revenue ({1}) has no known cost and is left out of the margin.").format(share(uncosted), frappe.format(uncosted, {"fieldtype": "Currency", "options": currency})))
	if cut:
		data_notes.append(_("More than {0} items sold; the item list shows the largest, the totals cover all.").format(ROW_LIMIT))
	top = []
	for row in rows:
		item = {"revenue": flt(row.get("revenue")), "costed": flt(row.get("costed")), "cost": flt(row.get("cost"))}
		before, after = outcome(item, 0, 0, 0), outcome(item, price, cost, volume)
		top.append({"item_code": row.get("item_code"), "item_name": row.get("item_name"), "qty": flt(row.get("qty"), 3), **{key: flt(value, 2) for key, value in item.items()},
			"margin_now": before["margin"], "margin_change": flt(after["margin"] - before["margin"], 2)})
	top.sort(key=lambda row: abs(row["margin_change"]) if (price or cost or volume) else row["revenue"], reverse=True)
	prices = sorted(set(PRICE_STEPS) | {price})
	costs = sorted(set(COST_STEPS) | {cost})
	grid = {"price_changes": prices, "cost_changes": costs,
		"margin_change": [[flt(outcome(base, step_price, step_cost, volume)["margin"] - now["margin"], 2) for step_price in prices] for step_cost in costs]}
	scope = {key: cstr(args.get(key)).strip() for key in ("item", "item_group", "customer") if cstr(args.get(key)).strip()}
	result = {"company": company, "currency": currency, "from": str(start), "to": str(end), "scope": scope or _("all items and customers"),
		"changes": {"price": price, "cost": cost, "volume": volume}, "baseline": {**now, "qty": base["qty"]}, "scenario": then,
		"change": {"revenue": flt(then["revenue"] - now["revenue"], 2), "cost": flt(then["cost"] - now["cost"], 2), "margin": flt(then["margin"] - now["margin"], 2),
			"margin_points": flt(then["margin_pct"] - now["margin_pct"], 2) if now["margin_pct"] is not None and then["margin_pct"] is not None else None},
		"break_even_price_change": break_even(base, cost, volume), "sensitivity": grid, "top_items": top[:TOP_ITEMS], "assumptions": assumptions, "data_notes": data_notes,
		"how_to_answer": ("Give the change in revenue, cost and margin, and the margin in points, in bold. Say the break-even price change (break_even_price_change) when costs change. "
			"Keep the assumptions apart from the figures and say them plainly; this is a model on past sales, not a forecast. The user sees a card where they can move the changes themselves.")}
	frappe.local.chat_assistant_scenario = {"company": company, "currency": currency, "from": str(start), "to": str(end), "scope": result["scope"], "base": base,
		"changes": result["changes"], "items": [{key: row[key] for key in ("item_code", "item_name", "revenue", "costed", "cost")} for row in top[:TOP_ITEMS]],
		"assumptions": assumptions[3:], "notes": data_notes}
	return result


SCHEMA = {"name": "simulate", "description": ("What-if on the company's real sales: the effect of a selling price, cost or volume change (in %) on revenue, cost of goods and margin, "
	"from submitted sales invoices of a past period. Nothing is changed. Use it for 'what if prices/costs rise', 'if we pass on', 'impact on margin'."),
	"input_schema": {"type": "object", "properties": {
		"price_change": {"type": "number", "description": "Selling price change in %, e.g. 5 for +5%"},
		"cost_change": {"type": "number", "description": "Change in what items cost us (supplier prices) in %"},
		"volume_change": {"type": "number", "description": "Change in quantity sold in %. Leave empty unless the user gives it."},
		"months": {"type": "integer", "description": "Baseline: the last N months of sales (default 3)"},
		"from_date": {"type": "string"}, "to_date": {"type": "string"},
		"item": {"type": "string"}, "item_group": {"type": "string"}, "customer": {"type": "string"}, "company": {"type": "string"}}}}
