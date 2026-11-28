frappe.ui.form.on("AI Watch", {
	refresh(frm) {
		frm.add_custom_button(__("Use a ready-made watch"), () => pickPreset(frm));
		if (frm.is_new()) return;
		frm.add_custom_button(__("Preview for me"), () => {
			frappe.xcall("chat_assistant.api.insights.preview", { name: frm.doc.name }).then(out => {
				const rows = out.rows || [];
				const body = out.error
					? `<p class="text-danger">${frappe.utils.escape_html(out.error)}</p>`
					: rows.length
						? `<ul>${rows.map(row => `<li><b>${frappe.utils.escape_html(row.title)}</b>${row.detail ? `<br><small>${frappe.utils.escape_html(row.detail)}</small>` : ""}</li>`).join("")}</ul>`
						: `<p>${__("Nothing to alert you about right now.")}</p>`;
				frappe.msgprint({ title: __("What this watch finds for you now ({0})", [rows.length]), message: body, wide: true });
			});
		});
		frm.add_custom_button(__("Run now"), () => {
			frappe.xcall("chat_assistant.api.insights.run_now", { name: frm.doc.name }).then(out => {
				const problems = (out.problems || []).length ? `<br>${__("Problems")}: ${frappe.utils.escape_html(out.problems.join("; "))}` : "";
				frappe.msgprint(__("Found {0} things to tell people about. They show under For you in the assistant.", [out.found]) + problems);
				frm.reload_doc();
			});
		});
	},
});

function pickPreset(frm) {
	frappe.xcall("chat_assistant.api.insights.presets").then(rows => {
		if (!rows.length) {
			frappe.msgprint(__("No ready-made watches fit this site's document types."));
			return;
		}
		const dialog = new frappe.ui.Dialog({
			title: __("Ready-made watches for this site"),
			fields: [{ fieldname: "key", fieldtype: "Select", label: __("Watch"), reqd: 1, options: rows.map(row => ({ value: row.key, label: row.label })) }, { fieldname: "about", fieldtype: "HTML" }],
			primary_action_label: __("Use it"),
			primary_action(values) {
				const row = rows.find(item => item.key === values.key);
				for (const [field, value] of Object.entries(row.values)) {
					if (Array.isArray(value)) {
						frm.clear_table(field);
						value.forEach(item => frm.add_child(field, item));
						frm.refresh_field(field);
					} else {
						frm.set_value(field, value);
					}
				}
				dialog.hide();
			},
		});
		const show = () => {
			const row = rows.find(item => item.key === dialog.get_value("key"));
			dialog.fields_dict.about.$wrapper.html(row ? `<p class="text-muted">${frappe.utils.escape_html(row.about)}</p>` : "");
		};
		dialog.fields_dict.key.$input.on("change", show);
		dialog.set_value("key", rows[0].key).then(show);
		dialog.show();
	});
}
