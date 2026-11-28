frappe.ui.form.on("AI Tool", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Try"), () => {
			const fields = (frm.doc.parameters || []).map(row => ({
				fieldname: row.parameter,
				label: row.parameter,
				fieldtype: { Number: "Float", Date: "Date", "Yes or No": "Check" }[row.parameter_type] || "Data",
				reqd: row.required,
				description: row.meaning,
			}));
			const run = values => frappe.xcall("chat_assistant.api.chat.try_tool", { name: frm.doc.name, values }).then(out => {
				const rows = out.rows || [];
				const columns = rows.length ? Object.keys(rows[0]) : [];
				const table = rows.length ? `<table class="table table-bordered table-sm"><tr>${columns.map(c => `<th>${frappe.utils.escape_html(c)}</th>`).join("")}</tr>${rows.slice(0, 20).map(r => `<tr>${columns.map(c => `<td>${frappe.utils.escape_html(String(r[c] ?? ""))}</td>`).join("")}</tr>`).join("")}</table>` : "";
				frappe.msgprint({ title: out.error ? __("Error") : __("{0} rows", [out.row_count ?? rows.length]), message: out.error ? frappe.utils.escape_html(out.error) : table || `<pre>${frappe.utils.escape_html(JSON.stringify(out, null, 1))}</pre>`, wide: true });
			});
			fields.length ? frappe.prompt(fields, run, __("Try {0}", [frm.doc.name])) : run({});
		});
	},
});
