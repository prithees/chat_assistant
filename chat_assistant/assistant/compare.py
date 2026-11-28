"""Compare the lines of a bill or document (usually read from an attached file) with the items of a record, exactly.

The model reads the lines from the file; this works out which items match, and every difference in quantity, rate
and amount, so no figure depends on the model's own arithmetic."""

import difflib

import frappe
from frappe import _
from frappe.utils import cstr, flt

CLOSE = 0.8
MAX_LINES = 200


def _items_field(meta):
	"""The child table that holds item rows (items, or the first table with an item_code column)."""
	tables = [df for df in meta.fields if df.fieldtype == "Table"]
	for df in sorted(tables, key=lambda df: df.fieldname != "items"):
		if frappe.get_meta(df.options).get_field("item_code"):
			return df
	return None


def _record_lines(doc, field):
	"""The record's item rows, one per item: quantities added up, the rate weighted by quantity."""
	out = {}
	for row in doc.get(field) or []:
		code = cstr(row.get("item_code"))
		if not code:
			continue
		line = out.setdefault(code, {"item_code": code, "item_name": cstr(row.get("item_name")) or code, "qty": 0.0, "amount": 0.0, "uom": cstr(row.get("uom"))})
		line["qty"] += flt(row.get("qty"))
		line["amount"] += flt(row.get("amount")) or flt(row.get("qty")) * flt(row.get("rate"))
	for line in out.values():
		line["rate"] = round(line["amount"] / line["qty"], 4) if line["qty"] else 0.0
	return out


def _match(text, lines, taken):
	"""Which record item a file line means: same code, same name, or one clearly closest by spelling."""
	text = cstr(text).strip()
	low = text.lower()
	free = {code: line for code, line in lines.items() if code not in taken}
	for code, line in free.items():
		if low in (code.lower(), line["item_name"].lower()):
			return code, "exact"
	scored = sorted(((max(difflib.SequenceMatcher(None, low, code.lower()).ratio(), difflib.SequenceMatcher(None, low, line["item_name"].lower()).ratio()), code)
		for code, line in free.items()), reverse=True)
	if scored and scored[0][0] >= CLOSE and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 0.05):
		return scored[0][1], "similar"
	return None, None


def compare_lines(args):
	doctype, name = cstr(args.get("doctype")).strip(), cstr(args.get("name")).strip()
	if not doctype or not frappe.db.exists("DocType", doctype) or not name or not frappe.db.exists(doctype, name):
		return {"error": _("No {0} called {1}.").format(doctype or _("record"), name)}
	if not frappe.has_permission(doctype, "read", doc=name):
		return {"error": _("{0} {1} is not visible to you.").format(doctype, name)}
	doc = frappe.get_doc(doctype, name)
	field = _items_field(doc.meta)
	if not field:
		return {"error": _("{0} has no item rows to compare.").format(doctype)}
	given = [row for row in (args.get("lines") or []) if isinstance(row, dict)][:MAX_LINES]
	if not given:
		return {"error": _("Give the lines to compare, each with item, qty and rate as the file shows them.")}
	tolerance = abs(flt(args.get("tolerance"))) if args.get("tolerance") is not None else 0.01
	record = _record_lines(doc, field.fieldname)
	rows, taken = [], set()
	for line in given:
		label = cstr(line.get("item") or line.get("item_code") or line.get("item_name")).strip()
		qty = flt(line.get("qty"))
		rate = flt(line.get("rate")) if line.get("rate") not in (None, "") else (flt(line.get("amount")) / qty if qty and line.get("amount") not in (None, "") else None)
		amount = flt(line.get("amount")) if line.get("amount") not in (None, "") else (qty * rate if rate is not None else None)
		code, how = _match(label, record, taken)
		if not code:
			rows.append({"item": label, "on_record": "", "file_qty": qty, "record_qty": None, "file_rate": rate, "record_rate": None, "difference": amount, "status": _("Not on {0}").format(name)})
			continue
		taken.add(code)
		mine = record[code]
		problems = []
		if abs(qty - mine["qty"]) > tolerance:
			problems.append(_("qty {0} vs {1}").format(qty, mine["qty"]))
		if rate is not None and abs(rate - mine["rate"]) > tolerance:
			problems.append(_("rate {0} vs {1}").format(rate, mine["rate"]))
		rows.append({"item": label, "on_record": code + (" (" + _("similar name") + ")" if how == "similar" else ""), "file_qty": qty, "record_qty": mine["qty"],
			"file_rate": rate, "record_rate": mine["rate"], "difference": round((amount or 0) - mine["amount"], 2), "status": ", ".join(problems) or _("Matches")})
	for code, mine in record.items():
		if code not in taken:
			rows.append({"item": mine["item_name"], "on_record": code, "file_qty": None, "record_qty": mine["qty"], "file_rate": None, "record_rate": mine["rate"],
				"difference": round(-mine["amount"], 2), "status": _("Only on {0}").format(name)})
	file_total = round(sum(flt(row["file_qty"]) * flt(row["file_rate"]) for row in rows if row["file_qty"] is not None and row["file_rate"] is not None), 2)
	record_total = round(sum(line["amount"] for line in record.values()), 2)
	differ = [row for row in rows if row["status"] != _("Matches")]
	from chat_assistant.assistant import tools
	shown = tools._present(rows, {"type": "compare"}, "table", labels=["item", "on_record", "file_qty", "record_qty", "file_rate", "record_rate", "difference", "status"])
	return {**shown, "record": f"[[{doctype}/{name}|{name}]]", "lines_compared": len(rows), "matching": len(rows) - len(differ), "differences": differ[:20],
		"file_total_before_tax": file_total, "record_total_before_tax": record_total, "total_difference": round(file_total - record_total, 2),
		"note": "Report the differences exactly as given. Items marked similar name were matched by spelling: say so."}


SCHEMA = {"name": "compare_lines", "description": "Compare item lines read from a file (a bill, delivery note or quote) with the items of a record such as a Purchase Order, Purchase Receipt or Sales Order. "
	"Gives each line's match, every qty and rate difference, items missing on either side, and both totals. Use it whenever the user asks if a file matches a record.",
	"input_schema": {"type": "object", "properties": {"doctype": {"type": "string"}, "name": {"type": "string"},
		"lines": {"type": "array", "items": {"type": "object", "properties": {"item": {"type": "string", "description": "item code or name as the file writes it"}, "qty": {"type": "number"}, "rate": {"type": "number"}, "amount": {"type": "number"}}, "required": ["item", "qty"]}},
		"tolerance": {"type": "number", "description": "allowed difference, default 0.01"}}, "required": ["doctype", "name", "lines"]}}
