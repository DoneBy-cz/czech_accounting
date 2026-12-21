// Copyright (c) 2026, DoneBy s.r.o. and contributors
// For license information, see license.txt

frappe.query_reports["Radky priznani DPH"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
			reqd: 1,
		},
		{
			fieldname: "period",
			label: __("VAT Period (YYYY-MM)"),
			fieldtype: "Data",
			default: frappe.datetime.add_months(frappe.datetime.get_today(), -1).slice(0, 7),
			reqd: 1,
		},
		{
			fieldname: "details",
			label: __("Show documents"),
			fieldtype: "Check",
		},
	],
};
