frappe.ui.form.on("ESSL Connection", {
  async refresh(frm) {
    if (
      !["System Manager", "ESSL Manager"].some((r) =>
        frappe.user_roles.includes(r)
      )
    )
      return;
    const { message } = await frappe.call(
      "essl_integration.masters.identifiers"
    );
    frm.fields_dict.employee_field.set_data?.(message);
  },
});
frappe.ui.form.on("ESSL Connection", {
  refresh(frm) {
    if (frm.is_new()) return;
    frm.add_custom_button(__("Test Connection"), () =>
      frappe.prompt(
        [
          {
            fieldtype: "Link",
            fieldname: "device",
            label: __("Device"),
            options: "ESSL Device",
            reqd: 1,
            get_query: () => ({ filters: { connection: frm.doc.name } }),
          },
          ...["start", "end"].map((k) => ({
            fieldname: k,
            label: __(frappe.unscrub(k)),
            fieldtype: "Datetime",
            reqd: 1,
          })),
        ],
        async (values) => {
          const { message } = await frappe.call({
            method: "essl_integration.sync.action",
            args: { ...values, mode: "Test" },
            freeze: true,
          });
          frappe.msgprint(
            message.error
              ? frappe.utils.escape_html(message.error)
              : __("Connected. Source reported {0} punches.", [
                  message.counts.fetched,
                ])
          );
        },
        __("Test Connection")
      )
    );
  },
});
