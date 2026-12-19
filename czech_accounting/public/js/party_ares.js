// "Load from ARES" on Customer and Supplier: look up a company by IČO and fill only the fields that are still empty.
for (const doctype of ["Customer", "Supplier"]) {
	frappe.ui.form.on(doctype, { refresh: add_ares_button });
}

function add_ares_button(frm) {
	frm.add_custom_button(
		__("Load from ARES"),
		() => {
			frappe.prompt(
				{ fieldname: "ico", fieldtype: "Data", label: __("IČO"), reqd: 1, default: frm.doc.cz_ico },
				(values) => {
					frappe.call({
						method: "czech_accounting.api.lookup_ares",
						args: { ico: values.ico },
						freeze: true,
						callback(r) {
							if (r.message) show_ares_result(frm, r.message);
						},
					});
				},
				__("Load from ARES"),
				__("Look up")
			);
		},
		__("Actions")
	);
}

function show_ares_result(frm, subject) {
	const name_field = frm.doctype === "Customer" ? "customer_name" : "supplier_name";
	const candidates = [
		[name_field, __("Name"), subject.name],
		["cz_ico", __("IČO"), subject.ico],
		["tax_id", __("DIČ"), subject.tax_id],
	];
	// Only empty fields are filled; a filled field that differs is shown but never overwritten.
	const rows = candidates
		.filter(([, , value]) => value)
		.map(([fieldname, label, value]) => {
			const current = frm.doc[fieldname];
			let state = __("will be filled");
			if (current === value) state = __("already set");
			else if (current) state = __("kept: {0}", [frappe.utils.escape_html(current)]);
			return `<tr><td>${label}</td><td>${frappe.utils.escape_html(value)}</td><td>${state}</td></tr>`;
		});
	const to_fill = candidates.filter(([fieldname, , value]) => value && !frm.doc[fieldname]);
	const address = subject.text_address
		? `<p>${__("Registered address")}: ${frappe.utils.escape_html(subject.text_address)}</p>`
		: "";
	const message = `<table class="table table-bordered"><tbody>${rows.join("")}</tbody></table>${address}`;
	if (!to_fill.length) {
		frappe.msgprint({ title: __("ARES"), message: `${message}<p>${__("No empty field to fill.")}</p>` });
		return;
	}
	frappe.confirm(`${message}<p>${__("Fill the empty fields?")}</p>`, () => {
		for (const [fieldname, , value] of to_fill) frm.set_value(fieldname, value);
	});
}
