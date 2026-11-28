import json

import frappe
from frappe import _
from frappe.utils import cstr

from chat_assistant.assistant import guard, reports, sql

DOCTYPE = "AI Pin"
WORKSPACE = "AI Pins"
SHOWN_ROWS = 50
KINDS = ("Table", "Chart", "Number")

# The script each pinned block runs on the workspace: fetch the pin's live rows as the viewer and draw them.
SCRIPT = r"""
const box = root_element.querySelector(".ai-pin");
const esc = value => frappe.utils.escape_html(value == null ? "" : String(value));
const fmt = value => typeof value === "number" ? value.toLocaleString(undefined, { maximumFractionDigits: 2 }) : esc(value);
const head = text => esc(String(text).replace(/_/g, " ").replace(/^./, c => c.toUpperCase()));
frappe.call({ method: "chat_assistant.api.pin.data", args: { name: box.dataset.pin }, callback: r => {
	const out = r.message || {};
	let body = "";
	if (out.error) {
		body = `<p class="muted">${esc(out.error)}</p>`;
	} else if (out.show_as === "Number") {
		body = `<div class="num">${fmt(out.value)}</div><div class="muted">${head(out.label || "")}</div>`;
	} else if (out.show_as === "Chart" && out.chart) {
		const top = Math.max(...out.rows.map(row => Math.abs(Number(row[out.chart.value])) || 0), 0) || 1;
		body = out.rows.map(row => `<div class="bar"><span title="${esc(row[out.chart.label])}">${esc(row[out.chart.label])}</span><i><b style="width:${Math.max(2, Math.abs(Number(row[out.chart.value]) || 0) / top * 100)}%"></b></i><em>${fmt(row[out.chart.value])}</em></div>`).join("");
	} else {
		const cols = out.columns || [];
		body = `<div class="tbl"><table><thead><tr>${cols.map(c => `<th>${head(c)}</th>`).join("")}</tr></thead><tbody>${(out.rows || []).map(row => `<tr>${cols.map(c => `<td class="${typeof row[c] === "number" ? "n" : ""}">${fmt(row[c])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
		if (out.total > (out.rows || []).length) body += `<p class="muted">${__("First {0} of {1} rows", [out.rows.length, out.total])}</p>`;
	}
	box.innerHTML = `<div class="top"><b>${esc(out.title || "")}</b><span class="muted">${__("Live")}</span></div>${body}`;
} });
"""
STYLE = """
.ai-pin{font-family:inherit;padding:14px 16px;border:1px solid var(--border-color,#e5e9f0);border-radius:12px;background:var(--card-bg,#fff);color:var(--text-color,#0f172a)}
.top{display:flex;justify-content:space-between;align-items:baseline;margin-bottom:10px}.top b{font-size:14px}.muted{color:var(--text-muted,#64748b);font-size:12px;margin:6px 0 0}
.num{font-size:34px;font-weight:700;line-height:1.1}.tbl{max-height:360px;overflow:auto}table{width:100%;border-collapse:collapse;font-size:12px}
th{position:sticky;top:0;background:var(--subtle-fg,#f4f6fa);text-align:left;padding:6px 8px;color:var(--text-muted,#64748b);font-weight:600;white-space:nowrap}
td{padding:6px 8px;border-top:1px solid var(--border-color,#e5e9f0);white-space:nowrap}td.n{text-align:right;font-variant-numeric:tabular-nums}
.bar{display:grid;grid-template-columns:34% 1fr auto;gap:8px;align-items:center;font-size:12px;margin:4px 0}.bar span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bar i{display:block;height:10px;border-radius:6px;background:var(--subtle-fg,#eef1f7);overflow:hidden}.bar b{display:block;height:100%;border-radius:6px;background:linear-gradient(135deg,#4f46e5,#7c3aed)}.bar em{font-style:normal;font-weight:600}
"""


def _source(log):
	row = frappe.db.get_value("AI Question", log, ["user", "result_query", "question"], as_dict=True)
	if not row or row.user != frappe.session.user:
		frappe.throw(_("You can only pin your own answers."), frappe.PermissionError)
	if not row.result_query:
		frappe.throw(_("This answer has no lookup behind it, so it cannot be pinned."))
	return row


def _rows(query, limit=sql.ROW_LIMIT):
	if query.get("type") == "report":
		return reports.table(query["report"], query.get("filters") or {})[0][:limit]
	return sql.run(query["sql"], frappe.session.user, limit=limit)[0]


def _workspace(user):
	name = frappe.db.get_value("Workspace", {"for_user": user, "title": WORKSPACE, "public": 0}, "name")
	if name:
		return frappe.get_doc("Workspace", name)
	doc = frappe.new_doc("Workspace")
	doc.update({"title": WORKSPACE, "label": f"{WORKSPACE}-{user}", "for_user": user, "public": 0, "icon": "star",
		"content": json.dumps([{"id": frappe.generate_hash(length=10), "type": "header", "data": {"text": f'<span class="h4"><b>{_(WORKSPACE)}</b></span>', "col": 12}}])})
	doc.insert(ignore_permissions=True)
	return doc


@frappe.whitelist(methods=["POST"])
def create(log, title, show_as="Table", chart=None):
	"""Pin one of your answers to your private AI Pins workspace."""
	source = _source(guard.text(log, _("Answer"), 40, required=True))
	title = guard.text(title, _("Title"), 80, required=True)
	show_as = show_as if show_as in KINDS else "Table"
	query = frappe.parse_json(source.result_query)
	rows = _rows(query)
	if show_as == "Number" and not (len(rows) == 1 and any(isinstance(value, (int, float)) for value in rows[0].values())):
		frappe.throw(_("Only an answer with a single figure can be pinned as a number. Pin it as a table or chart."))
	spec = frappe.parse_json(chart) if isinstance(chart, str) and chart else (chart or None)
	if show_as == "Chart":
		columns = list(rows[0].keys()) if rows else []
		if not (isinstance(spec, dict) and spec.get("label") in columns and spec.get("value") in columns):
			numbers = [key for key in columns if rows and isinstance(rows[0][key], (int, float))]
			labels = [key for key in columns if key not in numbers]
			if not numbers or not labels:
				frappe.throw(_("This answer has nothing to draw as a chart. Pin it as a table."))
			spec = {"label": labels[0], "value": numbers[0]}
	pin = frappe.get_doc({"doctype": DOCTYPE, "title": title, "show_as": show_as, "user": frappe.session.user, "source_question": log,
		"query": json.dumps(query), "chart": json.dumps(spec) if show_as == "Chart" else None, "enabled": 1}).insert(ignore_permissions=True)
	block = frappe.get_doc({"doctype": "Custom HTML Block", "__newname": f"{title[:50]} · {pin.name[:6]}", "private": 1,
		"html": f'<div class="ai-pin" data-pin="{pin.name}"><p class="muted">{_("Loading…")}</p></div>', "script": SCRIPT, "style": STYLE}).insert(ignore_permissions=True)
	pin.db_set("custom_block", block.name)
	space = _workspace(frappe.session.user)
	content = json.loads(space.content or "[]")
	content.append({"id": frappe.generate_hash(length=10), "type": "custom_block", "data": {"custom_block_name": block.name, "col": 12 if show_as == "Table" else 6}})
	space.content = json.dumps(content)
	space.append("custom_blocks", {"custom_block_name": block.name, "label": title})
	space.save(ignore_permissions=True)
	return {"name": pin.name, "workspace": space.name, "route": "private/" + frappe.scrub(WORKSPACE).replace("_", "-")}


@frappe.whitelist()
def data(name):
	"""A pin's rows, worked out again now as the person viewing it."""
	pin = frappe.db.get_value(DOCTYPE, guard.text(name, _("Pin"), 140, required=True), ["owner", "title", "show_as", "query", "chart", "enabled"], as_dict=True)
	if not pin or pin.owner != frappe.session.user:
		return {"error": _("This pin is not yours or no longer exists.")}
	if not pin.enabled:
		return {"title": pin.title, "error": _("This pin is turned off.")}
	guard.start()
	try:
		rows = _rows(frappe.parse_json(pin.query))
	except Exception as error:
		frappe.local.message_log = []
		return {"title": pin.title, "error": _("Could not load it: {0}").format(cstr(error)[:200])}
	out = {"title": pin.title, "show_as": pin.show_as, "columns": list(rows[0].keys()) if rows else [], "rows": rows[:SHOWN_ROWS], "total": len(rows)}
	if pin.show_as == "Number":
		first = rows[0] if rows else {}
		key = next((key for key, value in first.items() if isinstance(value, (int, float))), None)
		out.update({"value": first.get(key) if key else 0, "label": key or ""})
	if pin.show_as == "Chart":
		out["chart"] = frappe.parse_json(pin.chart) if pin.chart else None
	return out


def remove_block(pin):
	"""When a pin is deleted, take its block off the workspace too."""
	if not pin.custom_block:
		return
	for name in frappe.get_all("Workspace Custom Block", filters={"custom_block_name": pin.custom_block, "parenttype": "Workspace"}, pluck="parent"):
		space = frappe.get_doc("Workspace", name)
		space.content = json.dumps([row for row in json.loads(space.content or "[]") if (row.get("data") or {}).get("custom_block_name") != pin.custom_block])
		space.set("custom_blocks", [row for row in space.custom_blocks if row.custom_block_name != pin.custom_block])
		space.save(ignore_permissions=True)
	if frappe.db.exists("Custom HTML Block", pin.custom_block):
		frappe.delete_doc("Custom HTML Block", pin.custom_block, ignore_permissions=True, force=True)
