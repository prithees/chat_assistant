import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, nowdate

GROUPS = {"User": "q.`user`", "Day": "DATE(q.`asked_on`)", "Model": "IFNULL(NULLIF(q.`model`, ''), 'none')", "Source": "q.`source`"}


def execute(filters=None):
	filters = frappe._dict(filters or {})
	start = getdate(filters.get("from_date") or add_days(nowdate(), -30))
	end = getdate(filters.get("to_date") or nowdate())
	group = filters.get("group_by") if filters.get("group_by") in GROUPS else "User"
	where = ["q.`asked_on` >= %(start)s", "q.`asked_on` < %(end)s + INTERVAL 1 DAY"]
	values = {"start": start, "end": end}
	if filters.get("user"):
		where.append("q.`user` = %(user)s")
		values["user"] = filters.user
	if filters.get("only_ai"):
		where.append("q.`source` IN ('AI', 'SQL')")
	rows = frappe.db.sql(f"""
		SELECT {GROUPS[group]} AS grp,
			COUNT(*) AS questions,
			SUM(q.`source` IN ('AI', 'SQL')) AS ai_questions,
			SUM(q.`outcome` = 'answered') AS answered,
			SUM(q.`outcome` = 'failed') AS failed,
			SUM(IFNULL(q.`tokens_in`, 0)) AS tokens_in,
			SUM(IFNULL(q.`tokens_out`, 0)) AS tokens_out,
			SUM(IFNULL(q.`cost`, 0)) AS cost,
			AVG(NULLIF(q.`duration_ms`, 0)) / 1000 AS seconds,
			SUM(q.`rating` = 'Up') AS liked,
			SUM(q.`rating` = 'Down') AS disliked
		FROM `tabAI Question` q
		WHERE {" AND ".join(where)}
		GROUP BY grp
		ORDER BY {"grp" if group == "Day" else "tokens_in DESC, questions DESC"}
	""", values, as_dict=True)
	data = []
	for row in rows:
		questions = cint(row.questions)
		data.append({"grp": row.grp, "questions": questions, "ai_questions": cint(row.ai_questions), "answered": cint(row.answered), "failed": cint(row.failed),
			"failure_rate": flt(100 * cint(row.failed) / questions, 1) if questions else 0, "tokens_in": cint(row.tokens_in), "tokens_out": cint(row.tokens_out),
			"tokens_per_question": cint((cint(row.tokens_in) + cint(row.tokens_out)) / cint(row.ai_questions)) if cint(row.ai_questions) else 0,
			"cost": flt(row.cost, 4), "seconds": flt(row.seconds, 1), "liked": cint(row.liked), "disliked": cint(row.disliked)})
	return _columns(group), data, None, _chart(group, data), _summary(data)


def _columns(group):
	first = {"User": ("Link", "User", 200), "Day": ("Date", None, 110), "Model": ("Data", None, 200), "Source": ("Data", None, 100)}[group]
	return [
		{"fieldname": "grp", "label": _(group), "fieldtype": first[0], "options": first[1], "width": first[2]},
		{"fieldname": "questions", "label": _("Questions"), "fieldtype": "Int", "width": 100},
		{"fieldname": "ai_questions", "label": _("Sent to AI"), "fieldtype": "Int", "width": 100},
		{"fieldname": "answered", "label": _("Answered"), "fieldtype": "Int", "width": 95},
		{"fieldname": "failed", "label": _("Failed"), "fieldtype": "Int", "width": 80},
		{"fieldname": "failure_rate", "label": _("Failed %"), "fieldtype": "Percent", "width": 90},
		{"fieldname": "tokens_in", "label": _("Tokens In"), "fieldtype": "Int", "width": 110},
		{"fieldname": "tokens_out", "label": _("Tokens Out"), "fieldtype": "Int", "width": 110},
		{"fieldname": "tokens_per_question", "label": _("Tokens / AI Question"), "fieldtype": "Int", "width": 150},
		{"fieldname": "cost", "label": _("Cost"), "fieldtype": "Float", "precision": 4, "width": 100},
		{"fieldname": "seconds", "label": _("Avg Seconds"), "fieldtype": "Float", "precision": 1, "width": 105},
		{"fieldname": "liked", "label": _("Helpful"), "fieldtype": "Int", "width": 85},
		{"fieldname": "disliked", "label": _("Not Helpful"), "fieldtype": "Int", "width": 100},
	]


def _chart(group, data):
	if not data:
		return None
	shown = data if group == "Day" else data[:12]
	return {"data": {"labels": [str(row["grp"]) for row in shown], "datasets": [{"name": _("Tokens In"), "values": [row["tokens_in"] for row in shown]},
		{"name": _("Tokens Out"), "values": [row["tokens_out"] for row in shown]}]}, "type": "line" if group == "Day" else "bar", "colors": ["#4f46e5", "#a78bfa"]}


def _summary(data):
	questions = sum(row["questions"] for row in data)
	failed = sum(row["failed"] for row in data)
	return [
		{"label": _("Questions"), "value": questions, "datatype": "Int", "indicator": "Blue"},
		{"label": _("Sent to AI"), "value": sum(row["ai_questions"] for row in data), "datatype": "Int", "indicator": "Blue"},
		{"label": _("Tokens"), "value": sum(row["tokens_in"] + row["tokens_out"] for row in data), "datatype": "Int", "indicator": "Purple"},
		{"label": _("Cost"), "value": flt(sum(row["cost"] for row in data), 4), "datatype": "Float", "indicator": "Purple"},
		{"label": _("Failed"), "value": f"{flt(100 * failed / questions, 1) if questions else 0}%", "datatype": "Data", "indicator": "Red" if questions and failed / questions > 0.1 else "Green"},
	]
