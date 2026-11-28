import ast
import operator

import frappe
from frappe import _
from frappe.utils import add_days, add_months, add_years, flt, getdate, nowdate

MAX_EXPRESSION = 500
MAX_NODES = 200
MAX_VALUE = 1e15
GROUPS = 15
BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
UNARY = {ast.USub: operator.neg, ast.UAdd: operator.pos}
CALLS = {"round": round, "abs": abs, "min": min, "max": max, "sum": sum}


def _number(value):
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise ValueError(_("Only numbers can be used."))
	if abs(value) > MAX_VALUE:
		raise ValueError(_("The number is too large."))
	return value


def _eval(node):
	if isinstance(node, ast.Expression):
		return _eval(node.body)
	if isinstance(node, ast.Constant):
		return _number(node.value)
	if isinstance(node, ast.BinOp) and type(node.op) in BINARY:
		left, right = _eval(node.left), _eval(node.right)
		if isinstance(node.op, ast.Pow) and (abs(right) > 10 or abs(left) > 1e6):
			raise ValueError(_("The power is too large."))
		return _number(BINARY[type(node.op)](left, right))
	if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY:
		return UNARY[type(node.op)](_eval(node.operand))
	if isinstance(node, (ast.List, ast.Tuple)):
		return [_eval(item) for item in node.elts]
	if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in CALLS and not node.keywords:
		values = [_eval(arg) for arg in node.args]
		return CALLS[node.func.id](*values)
	raise ValueError(_("Use only numbers, + - * / % **, brackets and round, abs, min, max, sum."))


def calculate(args):
	text = str(args.get("expression") or "").strip().replace(",", "")
	if not text or len(text) > MAX_EXPRESSION:
		return {"error": _("Give a short arithmetic expression.")}
	try:
		tree = ast.parse(text, mode="eval")
		if sum(1 for _node in ast.walk(tree)) > MAX_NODES:
			return {"error": _("The expression is too long.")}
		value = _eval(tree)
	except ZeroDivisionError:
		return {"error": _("Division by zero.")}
	except (SyntaxError, ValueError, TypeError) as error:
		return {"error": str(error) or _("The expression is not valid.")}
	if isinstance(value, list):
		return {"error": _("The result must be one number.")}
	return {"expression": text, "value": round(value, 6)}


def _ranges(period, today):
	if period == "day":
		return (today, today), (add_days(today, -1), add_days(today, -1)), None
	if period == "week":
		start = add_days(today, -today.weekday())
		before = add_days(start, -7)
	elif period == "quarter":
		start = today.replace(month=(today.month - 1) // 3 * 3 + 1, day=1)
		before = add_months(start, -3)
	elif period == "year":
		start = today.replace(month=1, day=1)
		before = add_years(start, -1)
	else:
		start = today.replace(day=1)
		before = add_months(start, -1)
	same_end = min(add_days(before, (today - start).days), add_days(start, -1))
	return (start, today), (before, same_end), (before, add_days(start, -1))


def _run(args, frm, to):
	from chat_assistant.assistant import tools
	return tools.tool_aggregate({**args, "period": None, "from_date": str(frm), "to_date": str(to)})


def _change(now, then):
	return {"change": round(now - then, 2), "change_pct": round((now - then) / abs(then) * 100, 1) if then else None}


def _side(result):
	if "rows" in result:
		return {row[result["group_by"]]: flt(row["value"]) for row in result["rows"]}
	return flt(result.get("value"))


def _span(frm, to, result):
	return {"from": str(frm), "to": str(to), "value": _side(result) if "rows" not in result else None}


def compare_periods(args):
	base = {key: args.get(key) for key in ("doctype", "measure", "field", "group_by", "filters", "date_field") if args.get(key) is not None}
	explicit = all(args.get(key) for key in ("from_date", "to_date", "compare_from", "compare_to"))
	if explicit:
		current = (getdate(args["from_date"]), getdate(args["to_date"]))
		previous = (getdate(args["compare_from"]), getdate(args["compare_to"]))
		full = None
	else:
		current, previous, full = _ranges(args.get("period") or "month", getdate(nowdate()))
	now = _run(base, *current)
	if "error" in now:
		return now
	then = _run(base, *previous)
	out = {"doctype": now["doctype"], "measure": now["measure"], "field": now.get("field"), "current": _span(*current, now), "previous_same_days" if full else "previous": _span(*previous, then)}
	if full:
		whole = _run(base, *full)
		out["previous_full_period"] = _span(*full, whole)
	if "rows" not in now:
		out.update(_change(_side(now), _side(then)))
		if full:
			out["change_vs_full_period"] = _change(_side(now), _side(whole))
		return out
	now_groups, then_groups = _side(now), _side(then)
	rows = []
	for key in set(now_groups) | set(then_groups):
		rows.append({"group": key, "current": now_groups.get(key, 0), "previous": then_groups.get(key, 0), **_change(now_groups.get(key, 0), then_groups.get(key, 0))})
	rows.sort(key=lambda row: -abs(row["change"]))
	out["groups"] = rows[:GROUPS]
	out["more_groups"] = len(rows) > GROUPS
	out.update(_change(sum(now_groups.values()), sum(then_groups.values())))
	return out
