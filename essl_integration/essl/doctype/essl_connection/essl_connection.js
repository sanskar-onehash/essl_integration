frappe.ui.form.on("ESSL Connection", {
  async onload(frm) {
    const { employee_fields, timezones } = await frappe.xcall(
      "essl_integration.masters.connection_options"
    );
    const current = frm.doc.employee_field;
    const options = employee_fields.map(({ value, label }) => ({
      value,
      label: frappe.utils.escape_html(label),
    }));
    if (current && !options.some((option) => option.value === current)) {
      options.push({
        value: current,
        label: __("Unavailable field ({0})", [
          frappe.utils.escape_html(current),
        ]),
      });
    }
    const zones = [...timezones];
    if (frm.doc.source_timezone && !zones.includes(frm.doc.source_timezone))
      zones.push(frm.doc.source_timezone);
    frm.fields_dict.source_timezone.set_data(zones);
    frm.fields_dict.employee_field.set_data(options);
    frm.refresh_field("employee_field");
    if (frm.is_new() && !current) await frm.set_value("employee_field", "name");
  },

  refresh(frm) {
    // Set the template as plain input text so the angle brackets survive metadata sanitization.
    frm.fields_dict.endpoint.$input?.attr(
      "placeholder",
      "https://<server-name-or-ip>:<port>/iclock/WebAPIService.asmx"
    );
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
