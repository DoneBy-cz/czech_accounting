// "Import Statement" on a Bank Account: upload a camt.053 (XML) or CSV file and import it on the server.
frappe.ui.form.on("Bank Account", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(
			__("Import Statement"),
			() => {
				new frappe.ui.FileUploader({
					doctype: "Bank Account",
					docname: frm.doc.name,
					restrictions: { allowed_file_types: [".xml", ".csv"] },
					on_success(file) {
						frappe.call({
							method: "czech_accounting.api.import_bank_statement",
							args: { bank_account: frm.doc.name, file_url: file.file_url },
							freeze: true,
							callback(r) {
								const v = r.message;
								const summary = __("Read {0}, new {1}, already imported {2}.", [v.read, v.created, v.skipped]);
								// Suggestions are by variable symbol only; the accountant reconciles the payment.
								const rows = (v.matches || []).map((m) => {
									const invoices = m.invoices
										.map(
											(d) =>
												`<a href="${frappe.utils.get_form_link(d.doctype, d.invoice)}">${frappe.utils.escape_html(d.invoice)}</a> (${format_currency(d.outstanding, d.currency)})`
										)
										.join(", ");
									const tx = `<a href="${frappe.utils.get_form_link("Bank Transaction", m.transaction)}">${frappe.utils.escape_html(m.transaction)}</a>`;
									return `<li>${tx}, VS ${frappe.utils.escape_html(m.variable_symbol)}: ${invoices}</li>`;
								});
								const matches = rows.length
									? `<p>${__("Invoices with the same variable symbol")}:</p><ul>${rows.join("")}</ul>`
									: "";
								frappe.msgprint({ title: __("Statement import"), message: `<p>${summary}</p>${matches}` });
							},
						});
					},
				});
			},
			__("Actions")
		);
	},
});
