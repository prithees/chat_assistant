import re

import frappe

from nova.assistant import custom, erp, tools

CORE = ("find_tables", "run_sql", "run_report", "get_record", "list_records", "aggregate", "calculate", "ask_user", "match_name")
GROUPS = (
	(("record_history", "linked_records", "print_link", "search_text"), r"histor|chang|edit|modif|updat|who (made|created|added|did)|link|connect|relat|made from|turn|became|convert|pdf|print|download|comment|note|remark"),
	(("search_text", "search_docs"), r"comment|note|remark|said|wrote|writ|complain|reason|feedback|e-?mail|document|policy|sop|process|procedure|how (do|to|can|should)|rule|guide|step|attach|file"),
	(("propose_action",), r"\b(create|add|new|make|update|change|set|mark|edit|rename|comment|enter|log|save|put|assign)\b"),
	(("my_day",), r"\b(my|me|i|today|todo|to do|tasks?|approv\w*|notif\w*|remind\w*|pending|day)\b"),
	(("why_no_access",), r"access|permission|can'?t|cannot|unable|not (able|allowed)|allowed|denied|restrict"),
	(("person_activity",), r"perform|activit|productiv|\bwork|\bdid\b|done by|how (is|was) |contribut|efficien"),
	(("find_duplicates", "missing_data"), r"duplicat|same (name|number|phone|mobile|e-?mail)|repeat|twice|missing|empty|blank|without|not (filled|entered|updated)|no (mobile|e-?mail|phone|gst|address)|incomplete|data quality|clean"),
	(("compare_periods",), r"compar|\bvs\b|versus|than|previous|last (week|month|quarter|year)|grow|drop|declin|increas|decreas|trend|why|change|better|worse"),
	(("open_view", "navigate"), r"\b(open|go to|goto|take me|navigate|show me the|page|settings|form|new)\b"),
	(("stock_level",), r"stock|inventor|\bqty|quantit|warehouse|store|godown|available|on hand"),
	(("party_summary",), r"outstanding|\bowe|\bdue\b|balance|receivable|payable|ledger|\bpaid|payment|advance|customer|supplier|vendor|party|credit"),
	(("account_balance",), r"\bbank|\bcash|account|balance|ledger|\bgl\b|expense|income|loan|capital|tax|\bgst|\btds|fund|petty|deposit|reserve"),
	(("workflow_status", "propose_action"), r"approv|workflow|reject|pending (with|at|for)|stage|\bstate|next step|who (should|must|will|can|has to)|stuck|waiting|escalat|sign.?off"),
	(("remember",), r"\bremember|keep in mind|note (that|down|this)|make a note|from now on|\bforget|\balways (use|mean|show|take|treat)"),
	(("schedule_question",), r"every (day|morning|evening|night|week|month|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|\bdaily\b|\bweekly\b|\bmonthly\b|schedul|each (day|week|month)|send me .* (at|on|every)"),
)
ERP_ONLY = {"stock_level", "party_summary", "account_balance"}


ACTING = re.compile(r"\b(confirm|card|created|updated|prepared|required|lead source|missing)\b|\[\[", re.I)


def _acting(rows):
	said = [row["text"] for row in rows if row.get("role") == "user"][-4:]
	replies = [row["text"] for row in rows if row.get("role") == "assistant"][-2:]
	return any(re.search(GROUPS[2][1], text.lower()) for text in said) and any(ACTING.search(text or "") for text in replies)


def offered(text, rows, context):
	recent = [row["text"] for row in rows if row.get("role") == "user"][-2:]
	low = " ".join([text] + recent).lower()
	names = set(CORE)
	if _acting(rows):
		names.add("propose_action")
	for group, pattern in GROUPS:
		if re.search(pattern, low):
			names.update(group)
	if (context or {}).get("name") or tools.ID.search(low):
		names.update(GROUPS[0][0])
	if not erp.available():
		names -= ERP_ONLY
	return custom.schemas() + [tool for tool in tools.TOOLS if tool["name"] in names]
