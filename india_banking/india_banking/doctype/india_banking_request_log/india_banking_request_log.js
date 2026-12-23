// Copyright (c) 2024, Aerele Technologies Private Limited and contributors
// For license information, please see license.txt

frappe.ui.form.on("India Banking Request Log", {
	refresh(frm) {
		if (frm.doc.encrypted && frappe.user_roles.includes("System Manager")) {
			frm.add_custom_button(__("Decrypt Log"), () => {
				frm.call("decrypt_log").then((r) => {
					if (!r.exc && r.message) {
						Object.keys(r.message).forEach((field) => {
							frm.set_value(field, r.message[field]);
						});
					}
				});
			});
		}
		frm.add_custom_button("Show Formated Response", function () {
			frm.call("show_failure_message");
		}).addClass("btn-primary");
	},
});
