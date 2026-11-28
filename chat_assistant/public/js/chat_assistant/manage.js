// Quick-create dialogs for the assistant page's Manage panel. Each saves through frappe.client.insert,
// so the record's own permissions and validation apply exactly as on its form.

function save(doc, dialog, done) {
	dialog.disable_primary_action();
	frappe.db.insert(doc).then(saved => {
		dialog.hide();
		frappe.show_alert({ message: __("Saved {0}", [frappe.utils.escape_html(saved.name)]), indicator: "green" });
		done && done(saved);
	}).catch(() => dialog.enable_primary_action());
}

function newTool(done) {
	const dialog = new frappe.ui.Dialog({
		title: __("New tool"),
		size: "large",
		fields: [
			{ fieldname: "tool_name", fieldtype: "Data", label: __("Tool Name"), reqd: 1, description: __("Small letters and underscores, for example unpaid_invoices_of_customer.") },
			{ fieldname: "source", fieldtype: "Select", label: __("Source"), options: "Query\nReport\nServer Script", default: "Query", reqd: 1 },
			{ fieldname: "col", fieldtype: "Column Break" },
			{ fieldname: "use_for", fieldtype: "Small Text", label: __("Use For"), reqd: 1, description: __("The questions it answers. The assistant reads this to decide when to use it.") },
			{ fieldname: "sec", fieldtype: "Section Break" },
			{ fieldname: "query", fieldtype: "Code", options: "SQL", label: __("Query"), depends_on: "eval:doc.source=='Query'", mandatory_depends_on: "eval:doc.source=='Query'",
				description: __("One SELECT with plain table names in backticks and %(name)s for each parameter, for example SELECT `name` FROM `Sales Invoice` WHERE `customer` = %(customer)s") },
			{ fieldname: "report", fieldtype: "Link", options: "Report", label: __("Report"), depends_on: "eval:doc.source=='Report'", mandatory_depends_on: "eval:doc.source=='Report'" },
			{ fieldname: "server_script", fieldtype: "Link", options: "Server Script", label: __("Server Script"), depends_on: "eval:doc.source=='Server Script'", mandatory_depends_on: "eval:doc.source=='Server Script'" },
			{ fieldname: "show_as", fieldtype: "Select", label: __("Show As"), options: "Auto\nTable\nChart", default: "Auto" },
			{ fieldname: "parameters", fieldtype: "Table", label: __("Parameters"), fields: [
				{ fieldname: "parameter", fieldtype: "Data", label: __("Parameter"), reqd: 1, in_list_view: 1 },
				{ fieldname: "parameter_type", fieldtype: "Select", label: __("Type"), options: "Text\nNumber\nDate\nYes or No", default: "Text", in_list_view: 1 },
				{ fieldname: "required", fieldtype: "Check", label: __("Required"), in_list_view: 1 },
				{ fieldname: "meaning", fieldtype: "Data", label: __("Meaning"), in_list_view: 1 },
			] },
		],
		primary_action_label: __("Save tool"),
		primary_action(values) {
			save({ doctype: "AI Tool", enabled: 1, ...values, parameters: (values.parameters || []).map(row => ({ parameter: row.parameter, parameter_type: row.parameter_type, required: row.required, meaning: row.meaning })) }, dialog, done);
		},
	});
	dialog.show();
}

function newValidation(done) {
	const dialog = new frappe.ui.Dialog({
		title: __("New validation"),
		size: "large",
		fields: [
			{ fieldname: "reference_doctype", fieldtype: "Link", options: "DocType", label: __("Document Type"), reqd: 1, get_query: () => ({ filters: { istable: 0, issingle: 0 } }) },
			{ fieldname: "event", fieldtype: "Select", label: __("Check On"), options: "Save\nSubmit", default: "Save" },
			{ fieldname: "col", fieldtype: "Column Break" },
			{ fieldname: "rule", fieldtype: "Small Text", label: __("Rule"), reqd: 1, description: __("In plain words, for example: A lead's mobile number must be exactly 10 digits.") },
			{ fieldname: "sec", fieldtype: "Section Break", label: __("Check") },
			{ fieldname: "condition", fieldtype: "Code", options: "Python", label: __("Block When"), description: __("Press Write check to fill this from the rule. Read it before saving.") },
			{ fieldname: "message", fieldtype: "Small Text", label: __("Message") },
			{ fieldname: "test_result", fieldtype: "HTML" },
		],
		primary_action_label: __("Save and turn on"),
		primary_action(values) {
			if (!values.condition || !values.message) {
				frappe.msgprint(__("Write the check first, or fill Block When and Message."));
				return;
			}
			save({ doctype: "AI Validation", enabled: 1, reference_doctype: values.reference_doctype, event: values.event, rule: values.rule, condition: values.condition, message: values.message }, dialog, done);
		},
	});
	dialog.add_custom_action(__("Write check"), () => {
		const values = dialog.get_values(true);
		if (!values.reference_doctype || !values.rule) {
			frappe.msgprint(__("Fill in Document Type and Rule first."));
			return;
		}
		frappe.call({ method: "chat_assistant.api.validation.write", args: { doctype: values.reference_doctype, rule: values.rule }, freeze: true, freeze_message: __("Writing the check…") }).then(r => {
			const out = r.message || {};
			dialog.set_values({ condition: out.condition || "", message: out.message || "", event: out.event || values.event });
		});
	}, "btn-default");
	dialog.add_custom_action(__("Test"), () => {
		const values = dialog.get_values(true);
		if (!values.reference_doctype || !values.condition) return;
		frappe.xcall("chat_assistant.api.validation.test", { doctype: values.reference_doctype, condition: values.condition }).then(out => {
			const esc = frappe.utils.escape_html;
			const failed = out.errors ? ` ${__("The check failed on {0}: {1}", [out.errors, esc(out.first_error || "")])}` : "";
			dialog.fields_dict.test_result.$wrapper.html(`<p class="text-muted small">${__("{0} of the last {1} records would be blocked.", [out.blocked, out.checked])}${failed}</p>`);
		});
	}, "btn-default");
	dialog.show();
}

function newTrigger(done) {
	const dialog = new frappe.ui.Dialog({
		title: __("New trigger"),
		size: "large",
		fields: [
			{ fieldname: "title", fieldtype: "Data", label: __("Title"), reqd: 1, description: __("What it is for, for example: Tell sales when a big order comes in.") },
			{ fieldname: "reference_doctype", fieldtype: "Link", options: "DocType", label: __("Document Type"), reqd: 1, get_query: () => ({ filters: { istable: 0, issingle: 0 } }) },
			{ fieldname: "event", fieldtype: "Select", label: __("Event"), options: "New\nSave\nSubmit\nCancel", default: "New", reqd: 1 },
			{ fieldname: "condition", fieldtype: "Code", options: "Python", label: __("Only When"), description: __("Optional, for example: doc.grand_total > 100000 and changed(\"status\")") },
			{ fieldname: "col", fieldtype: "Column Break" },
			{ fieldname: "action", fieldtype: "Select", label: __("Action"), options: "Notify\nComment\nAssign\nAsk AI", default: "Notify", reqd: 1 },
			{ fieldname: "send_to", fieldtype: "Select", label: __("Send To"), options: "Chosen Users\nRecord Owner\nAssigned Users\nRecord Owner and Assigned Users", default: "Chosen Users", depends_on: "eval:doc.action!='Comment'" },
			{ fieldname: "users", fieldtype: "Table MultiSelect", options: "AI Trigger User", label: __("Users"), depends_on: "eval:doc.action=='Assign' || (doc.action!='Comment' && doc.send_to=='Chosen Users')" },
			{ fieldname: "message", fieldtype: "Small Text", label: __("Message"), depends_on: "eval:doc.action!='Ask AI'", description: __("{field} puts in a value, for example: {name} for {customer} is {grand_total}") },
			{ fieldname: "question", fieldtype: "Small Text", label: __("Question"), depends_on: "eval:doc.action=='Ask AI'", mandatory_depends_on: "eval:doc.action=='Ask AI'", description: __("Uses AI credits every time it fires.") },
		],
		primary_action_label: __("Save and turn on"),
		primary_action(values) {
			save({ doctype: "AI Trigger", enabled: 1, ...values, users: (values.users || []).map(row => ({ user: row.user })) }, dialog, done);
		},
	});
	dialog.show();
}

function newNote(done, canShare) {
	const dialog = new frappe.ui.Dialog({
		title: __("New note"),
		fields: [
			{ fieldname: "note", fieldtype: "Small Text", label: __("Note"), reqd: 1, description: __("A fact or rule the assistant should follow, for example: GI means the Great Indian warehouse.") },
			{ fieldname: "topics", fieldtype: "Data", label: __("Topics"), description: __("Optional, comma separated. The note is only used when a question mentions one.") },
			{ fieldname: "applies_to", fieldtype: "Select", label: __("Applies To"), options: canShare ? "User\nRole\nEveryone" : "User", default: "User", read_only: canShare ? 0 : 1 },
			{ fieldname: "role", fieldtype: "Link", options: "Role", label: __("Role"), depends_on: "eval:doc.applies_to=='Role'", mandatory_depends_on: "eval:doc.applies_to=='Role'" },
		],
		primary_action_label: __("Save note"),
		primary_action(values) {
			save({ doctype: "AI Note", enabled: 1, ...values }, dialog, done);
		},
	});
	dialog.show();
}

// A watch has many settings and ready-made presets, so it opens its own form.
export const CREATE = { tools: newTool, validations: newValidation, triggers: newTrigger, watches: () => frappe.new_doc("AI Watch"), documents: () => frappe.new_doc("AI Document"), profiles: () => frappe.new_doc("AI Profile"), notes: newNote };
