frappe.ui.form.on("AI Validation", {
	refresh(frm) {
		frm.add_custom_button(__("Write Check"), () => {
			if (!frm.doc.reference_doctype || !frm.doc.rule) {
				frappe.msgprint(__("Fill in Document Type and Rule first."));
				return;
			}
			frappe.call({ method: "chat_assistant.api.validation.write", args: { doctype: frm.doc.reference_doctype, rule: frm.doc.rule }, freeze: true, freeze_message: __("Writing the check…") }).then(r => {
				const out = r.message || {};
				frm.set_value("condition", out.condition);
				frm.set_value("message", out.message);
				if (out.event) frm.set_value("event", out.event);
			});
		});
		frm.add_custom_button(__("Test"), () => {
			if (!frm.doc.condition) return;
			frappe.xcall("chat_assistant.api.validation.test", { doctype: frm.doc.reference_doctype, condition: frm.doc.condition }).then(out => {
				const list = (out.examples || []).map(name => `<li>${frappe.utils.escape_html(name)}</li>`).join("");
				const failed = out.errors ? `<p>${__("The check failed on {0} records: {1}", [out.errors, frappe.utils.escape_html(out.first_error || "")])}</p>` : "";
				frappe.msgprint({ title: __("Test"), message: `<p>${__("{0} of the last {1} records would be blocked.", [out.blocked, out.checked])}</p>${failed}${list ? `<ul>${list}</ul>` : ""}` });
			});
		});
	},
});
