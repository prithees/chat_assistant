// Share a chat read-only with other people, and see or remove who it is shared with.

export function shareChat(name, title) {
	const esc = frappe.utils.escape_html;
	const dialog = new frappe.ui.Dialog({
		title: __("Share {0}", [title || __("chat")]),
		fields: [
			{ fieldname: "warning", fieldtype: "HTML" },
			{ fieldname: "users", fieldtype: "MultiSelectPills", label: __("Share with"), get_data: txt => frappe.db.get_link_options("User", txt, { user_type: "System User", enabled: 1 }) },
			{ fieldname: "current", fieldtype: "HTML" },
		],
		primary_action_label: __("Share"),
		primary_action(values) {
			if (!(values.users || []).length) return;
			dialog.disable_primary_action();
			frappe.xcall("chat_assistant.api.conversation.share", { name, users: values.users }).then(rows => {
				show(rows);
				dialog.set_value("users", []);
				frappe.show_alert({ message: __("Shared"), indicator: "green" });
			}).finally(() => dialog.enable_primary_action());
		},
	});
	dialog.fields_dict.warning.$wrapper.html(`<p class="text-muted small">${__("They can read everything in this chat, including figures from data they may not be allowed to open themselves. They cannot change it, but can continue it as their own chat, where their own permissions apply.")}</p>`);

	function show(rows) {
		const list = (rows || []).map(row => `<div class="d-flex align-items-center justify-content-between py-1">
			<span>${esc(row.full_name || row.user)} <span class="text-muted small">${esc(row.user)}</span></span>
			<button class="btn btn-xs btn-default" data-user="${esc(row.user)}">${__("Remove")}</button></div>`).join("");
		dialog.fields_dict.current.$wrapper.html(rows && rows.length ? `<div class="mt-2"><div class="text-muted small mb-1">${__("Shared with")}</div>${list}</div>` : "");
		dialog.fields_dict.current.$wrapper.find("button[data-user]").on("click", event => {
			frappe.xcall("chat_assistant.api.conversation.unshare", { name, user: event.currentTarget.dataset.user }).then(show);
		});
	}

	frappe.xcall("chat_assistant.api.conversation.shared_with", { name }).then(show);
	dialog.show();
}
