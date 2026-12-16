function esslUpload(list) {
  if (
    !["System Manager", "ESSL Manager"].some((r) =>
      frappe.user_roles.includes(r)
    )
  )
    return;
  list.page.add_inner_button(__("Upload eSSL Export"), () => {
    const master = list.doctype;
    const dialog = new frappe.ui.Dialog({
      title: __("Upload eSSL Export"),
      fields: [
        {
          fieldname: "connection",
          label: __("Connection"),
          fieldtype: "Link",
          options: "ESSL Connection",
          reqd: 1,
        },
        {
          fieldname: "file",
          label: __("eSSL export"),
          fieldtype: "Attach",
          reqd: 1,
          options: {
            as_dataurl: true,
            disable_file_browser: true,
            allow_web_link: false,
            allow_google_drive: false,
            allow_take_photo: false,
            allow_toggle_private: false,
            allow_toggle_optimize: false,
            restrictions: {
              allowed_file_types: [".xls", ".xlsx", ".csv", ".tsv"],
              max_file_size: 6000001,
              max_number_of_files: 1,
            },
            on_success(file) {
              dialog.set_value("file", file.file_obj.name + "," + file.dataurl);
            },
          },
        },
      ],
      primary_action_label: __("Match Fields"),
      async primary_action({ connection, file }) {
        const args = {
          master,
          connection,
          payload: file.slice(file.lastIndexOf(",") + 1),
        };
        const call = async (extra, message) =>
          (
            await frappe.call({
              method: "essl_integration.masters.upload",
              args: { ...args, ...extra },
              freeze: true,
              freeze_message: message,
            })
          ).message;
        const info = await call({}, __("Reading the eSSL export…"));
        dialog.hide();
        const people = master === "ESSL User Mapping";
        const labels = {
          employee_code: __("Employee code"),
          code: people ? __("Device code") : __("Serial number"),
          label: __("Display name"),
          reason: __("Reason"),
        };
        const match = new frappe.ui.Dialog({
          title: __("Match Fields"),
          fields: Object.keys(info.preset).map((k) => ({
            fieldname: k,
            label: labels[k],
            fieldtype: "Select",
            options: ["", ...info.headers],
            default: info.headers.includes(info.preset[k])
              ? info.preset[k]
              : "",
            reqd: k !== "label",
            description: frappe.utils.escape_html(
              info.sample[info.preset[k]] || ""
            ),
          })),
          primary_action_label: __("Preview"),
          async primary_action(mapping) {
            const rows = await call(
              { mapping },
              __("Preparing the import preview…")
            );
            match.hide();
            const preview = new frappe.ui.Dialog({
              title: __("Review master import"),
              description:
                master === "ESSL User Mapping"
                  ? __(
                      "Employee code matches the Employee using the connection’s match field. Importing writes Device code to Attendance Device ID. Choose an Employee for any unmatched row you want to import."
                    )
                  : "",
              size: "extra-large",
              fields: [
                {
                  fieldtype: "Table",
                  fieldname: "rows",
                  cannot_add_rows: true,
                  cannot_delete_rows: true,
                  data: rows.map((r) => ({
                    ...r,
                    include: r.reason === "Ready",
                  })),
                  fields: [
                    {
                      fieldname: "include",
                      label: __("Import"),
                      fieldtype: "Check",
                      columns: 1,
                      in_list_view: 1,
                    },
                    ...[...Object.keys(info.preset), "reason"].map((k) => ({
                      fieldname: k,
                      label: labels[k],
                      fieldtype: "Data",
                      columns: people && k === "employee_code" ? 1 : 2,
                      read_only: 1,
                      in_list_view: 1,
                    })),
                    ...(people
                      ? [
                          {
                            fieldname: "employee",
                            label: __("Employee"),
                            fieldtype: "Link",
                            options: "Employee",
                            change() {
                              const row = this.grid_row || this.layout.grid_row;
                              row.refresh_field("employee");
                              if (
                                rows[row.doc.index].reason !== "Select employee"
                              )
                                return;
                              row.doc.include = row.doc.employee ? 1 : 0;
                              row.doc.reason = row.doc.employee
                                ? "Ready"
                                : "Select employee";
                              row.refresh_field("include");
                              row.refresh_field("reason");
                            },
                            get_query: () => ({
                              query: "essl_integration.masters.candidates",
                              filters: { connection },
                            }),
                            columns: 2,
                            in_list_view: 1,
                          },
                        ]
                      : []),
                  ],
                },
              ],
              primary_action_label: __("Import selected"),
              async primary_action() {
                const data = preview.fields_dict.rows.df.data;
                const chosen = data.filter((r) => r.include);
                if (people) {
                  const firstRow = new Map();
                  for (const row of chosen) {
                    if (!row.employee) continue;
                    if (firstRow.has(row.employee)) {
                      frappe.msgprint(
                        __(
                          "Rows {0} and {1} both select Employee {2}. Select one row per Employee.",
                          [
                            firstRow.get(row.employee),
                            row.index + 1,
                            frappe.utils.escape_html(row.employee),
                          ]
                        )
                      );
                      return;
                    }
                    firstRow.set(row.employee, row.index + 1);
                  }
                }
                const result = await call(
                  {
                    mapping,
                    selected: chosen.map((r) => r.index),
                    overrides: Object.fromEntries(
                      data
                        .filter((r) => r.employee)
                        .map((r) => [r.index, r.employee])
                    ),
                  },
                  __("Importing selected rows… Please keep this dialog open.")
                );
                const counts = {};
                for (const r of result)
                  counts[r.reason] = (counts[r.reason] || 0) + 1;
                frappe.msgprint(
                  Object.entries(counts)
                    .map(([k, v]) => k + " " + v)
                    .join("<br>")
                );
                preview.hide();
                list.refresh();
              },
            });
            preview.show();
          },
        });
        match.show();
      },
    });
    dialog.show();
  });
  list.page.add_inner_button(__("Download template"), () => {
    const device = list.doctype === "ESSL Device";
    const a = document.createElement("a");
    a.download = device ? "devices.csv" : "employees.csv";
    a.href =
      "data:text/csv;charset=utf-8," +
      encodeURIComponent(
        device
          ? "SerialNumber,DeviceSName\n"
          : "DeviceCode,EmployeeCode,EmployeeName\n"
      );
    a.click();
  });
}
for (const doctype of ["ESSL Device", "ESSL User Mapping"]) {
  frappe.listview_settings[doctype] = { onload: esslUpload };
}
