# Custom template fields

Each configured OCR field is a `TemplateField` row related to one `DocumentTemplate`. Its stable `key` identifies the value, `label` and `aliases` identify printed text the OCR may recognize, `data_type` controls normalization, and `position` controls presentation/export order.

The key is not a fixed database column name. Extracted values are persisted as key/value entries in the document's existing JSON `values` field. The same value map is copied into `ExtractionRun.values` and, after approval, `ApprovedRecord.values`. This allows each template to define its own fields without a SQL migration for every new field.

Every uploaded document also stores a `template_snapshot` containing the field key, label, aliases, normalization type, required flag and order used at extraction time. Editing or removing a field from a template changes future uploads only. Previously processed documents and approved records keep their original snapshot and values.

The builder accepts up to 50 fields per template. Fields can be added one at a time. The red minus control marks a field for removal; saving the template applies the deletion. A removed field definition does not erase values from already processed documents.

## OCR mapping example

A field with:

- key: `delivery_address`
- label: `Delivery address`
- aliases: `Ship To`, `Delivery location`
- normalization type: `Text`

maps OCR text such as `Ship To: 42 Harbor Road` to:

```json
{
  "delivery_address": "42 Harbor Road"
}
```

The key is available to document review and the existing export pipeline. Choose a normalization type that matches the value: text, identifier, number, date, currency or amount. This list describes how to normalize values; it does not limit the number or names of template fields.
