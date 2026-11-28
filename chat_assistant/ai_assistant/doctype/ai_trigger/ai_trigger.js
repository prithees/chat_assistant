frappe.ui.form.on("AI Trigger", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Test"), () => {
			frappe.xcall("chat_assistant.api.trigger.test", { name: frm.doc.name }).then(out => {
				const esc = frappe.utils.escape_html;
				const list = (out.examples || []).map(name => `<li>${esc(name)}</li>`).join("");
				const failed = out.errors ? `<p>${__("Only When failed on {0} records: {1}", [out.errors, esc(out.first_error || "")])}</p>` : "";
				const who = (out.recipients || []).length ? `<p>${__("For the first one it would go to: {0}", [esc(out.recipients.join(", "))])}</p>` : "";
				const text = out.message ? `<p>${__("Message")}: <i>${esc(out.message)}</i></p>` : "";
				frappe.msgprint({
					title: __("Test"),
					message: `<p>${__("{0} of the last {1} records would make it act. Nothing was sent.", [out.matched, out.checked])}</p>${failed}${who}${text}${list ? `<ul>${list}</ul>` : ""}`,
				});
			});
		});
	},
});
