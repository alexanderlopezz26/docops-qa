"""Jurisdiction-isolated Mexican SAT CFDI 4.0 XML structural & catalog validator.

IMPORTANT LEGAL DISCLAIMER:
This module validates CFDI 4.0 XML structure, arithmetic consistency, and official
SAT catalog codes ONLY. It does NOT certify fiscal validity, does NOT perform
PAC timbrado, and does NOT replace official SAT/PAC status verification.

Keeping this module separate from generic procurement extraction allows adding
other fiscal jurisdictions (e.g. EU UBL/Factur-X, Colombia DIAN, US EDI 810)
without coupling fiscal rules to core matching or OCR.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from .document_types import extract_related_po_numbers

XML_SIZE_LIMIT = 4 * 1024 * 1024
CFDI_40_NS = "http://www.sat.gob.mx/cfd/4"
TFD_11_NS = "http://www.sat.gob.mx/TimbreFiscalDigital"
CENT = Decimal("0.01")
FISCAL_TOLERANCE = Decimal("0.02")

DISCLAIMER_EN = (
    "Structural and SAT CFDI 4.0 catalog validation only. DocOps does not certify "
    "fiscal validity, perform timbrado, or replace legal PAC/SAT verification."
)
DISCLAIMER_ES = (
    "Validación estructural y de catálogos SAT CFDI 4.0 únicamente. DocOps no "
    "certifica validez fiscal, no realiza timbrado ni sustituye la verificación legal de un PAC/SAT."
)

# Official SAT CFDI 4.0 catalog subsets (Anexo 20)
SAT_TIPO_COMPROBANTE = {
    "I": "Ingreso",
    "E": "Egreso",
    "T": "Traslado",
    "N": "Nómina",
    "P": "Pago",
}
SAT_METODO_PAGO = {
    "PUE": "Pago en una sola exhibición",
    "PPD": "Pago en parcialidades o diferido",
}
SAT_FORMA_PAGO = {
    "01", "02", "03", "04", "05", "06", "08", "12", "13", "14", "15", "17",
    "23", "24", "25", "26", "27", "28", "29", "30", "31", "99",
}
SAT_MONEDA = {"MXN", "USD", "EUR", "CAD", "GBP", "JPY", "CHF", "XXX"}
SAT_EXPORTACION = {"01", "02", "03", "04"}
SAT_USO_CFDI = {
    "G01", "G02", "G03",
    "I01", "I02", "I03", "I04", "I05", "I06", "I07", "I08",
    "D01", "D02", "D03", "D04", "D05", "D06", "D07", "D08", "D09", "D10",
    "S01", "CP01", "CN01",
}
SAT_REGIMEN_FISCAL = {
    "601", "603", "605", "606", "607", "608", "610", "611", "612",
    "614", "615", "616", "620", "621", "622", "623", "624", "625", "626",
}
SAT_OBJETO_IMP = {"01", "02", "03", "04", "05"}
SAT_IMPUESTO = {"001": "ISR", "002": "IVA", "003": "IEPS"}

_RFC_PATTERN = re.compile(r"^[A-ZÑ&]{3,4}[0-9]{6}[A-Z0-9]{3}$")
_CP_PATTERN = re.compile(r"^[0-9]{5}$")
_UUID_PATTERN = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_FECHA_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}$")
_UNSAFE_XML_PATTERN = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def _dec(raw: str | None) -> Decimal | None:
    if raw is None or str(raw).strip() == "":
        return None
    try:
        value = Decimal(str(raw).strip())
        return value if value.is_finite() else None
    except InvalidOperation:
        return None


def _q(val: Decimal) -> str:
    return str(val.quantize(CENT, rounding=ROUND_HALF_UP))


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def _find_child(parent: ET.Element, local_name: str) -> ET.Element | None:
    for child in parent:
        if _local_tag(child.tag) == local_name:
            return child
    return None


def _find_all_children(parent: ET.Element, local_name: str) -> list[ET.Element]:
    return [child for child in parent if _local_tag(child.tag) == local_name]


def parse_and_validate_cfdi40(xml_bytes: bytes) -> dict[str, Any]:
    """Parse and validate a Mexican SAT CFDI 4.0 XML payload safely.

    Returns extracted canonical values, line_items, evidence, issues,
    related_po_numbers, and isolated fiscal_validation metadata.
    """
    validation: dict[str, Any] = {
        "jurisdiction": "MX",
        "standard": "SAT CFDI 4.0",
        "is_fiscal_certification": False,
        "is_pac_timbrado": False,
        "disclaimer": DISCLAIMER_EN,
        "disclaimer_es": DISCLAIMER_ES,
        "valid_structure": False,
        "valid_catalogs": False,
        "valid_arithmetic": False,
        "errors": [],
        "warnings": [],
        "metadata": {},
    }

    if not xml_bytes or len(xml_bytes) > XML_SIZE_LIMIT:
        validation["errors"].append({"code": "xml_size_limit", "message": "XML exceeds 4 MiB or is empty."})
        return {"error": "xml_size_limit", "fiscal_validation": validation}

    if _UNSAFE_XML_PATTERN.search(xml_bytes[:4096]) or _UNSAFE_XML_PATTERN.search(xml_bytes):
        validation["errors"].append({"code": "xml_xxe_rejected", "message": "DOCTYPE/ENTITY declarations are forbidden."})
        return {"error": "xml_xxe_rejected", "fiscal_validation": validation}

    try:
        root = ET.fromstring(xml_bytes)  # nosec B314 - DOCTYPE/ENTITY explicitly rejected above
    except ET.ParseError as exc:
        validation["errors"].append({"code": "xml_malformed", "message": f"Malformed XML: {exc}"})
        return {"error": "xml_malformed", "fiscal_validation": validation}

    if _local_tag(root.tag) != "Comprobante":
        validation["errors"].append({
            "code": "not_cfdi_comprobante",
            "message": f"Expected cfdi:Comprobante root element, got '{_local_tag(root.tag)}'.",
        })
        return {"error": "not_cfdi_comprobante", "fiscal_validation": validation}

    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    struct_ok = True
    catalog_ok = True
    math_ok = True

    def add_err(code: str, field: str, message: str, *, kind: str = "structure") -> None:
        nonlocal struct_ok, catalog_ok, math_ok
        errors.append({"code": code, "field": field, "message": message})
        if kind == "structure":
            struct_ok = False
        elif kind == "catalog":
            catalog_ok = False
        elif kind == "math":
            math_ok = False

    version = (root.attrib.get("Version") or "").strip()
    if version != "4.0":
        add_err("cfdi_version_unsupported", "Version", f"Expected CFDI Version '4.0', found '{version or 'missing'}'.")

    fecha = (root.attrib.get("Fecha") or "").strip()
    if not _FECHA_PATTERN.match(fecha):
        add_err("cfdi_invalid_fecha", "Fecha", f"Invalid CFDI Fecha timestamp: '{fecha}'.")

    tipo = (root.attrib.get("TipoDeComprobante") or "").strip().upper()
    if tipo not in SAT_TIPO_COMPROBANTE:
        add_err("sat_invalid_tipo_comprobante", "TipoDeComprobante", f"Unknown SAT c_TipoDeComprobante '{tipo}'.", kind="catalog")

    moneda = (root.attrib.get("Moneda") or "").strip().upper()
    if moneda not in SAT_MONEDA:
        add_err("sat_invalid_moneda", "Moneda", f"Unknown SAT c_Moneda '{moneda}'.", kind="catalog")

    exportacion = (root.attrib.get("Exportacion") or "").strip()
    if exportacion not in SAT_EXPORTACION:
        add_err("sat_invalid_exportacion", "Exportacion", f"Invalid SAT c_Exportacion '{exportacion}'.", kind="catalog")

    lugar_exp = (root.attrib.get("LugarExpedicion") or "").strip()
    if not _CP_PATTERN.match(lugar_exp):
        add_err("sat_invalid_lugar_expedicion", "LugarExpedicion", f"Invalid 5-digit postal code '{lugar_exp}'.", kind="catalog")

    metodo_pago = (root.attrib.get("MetodoPago") or "").strip().upper()
    forma_pago = (root.attrib.get("FormaPago") or "").strip()
    if tipo in {"I", "E"}:
        if metodo_pago not in SAT_METODO_PAGO:
            add_err("sat_invalid_metodo_pago", "MetodoPago", f"Invalid SAT c_MetodoPago '{metodo_pago}'.", kind="catalog")
        if forma_pago not in SAT_FORMA_PAGO:
            add_err("sat_invalid_forma_pago", "FormaPago", f"Invalid SAT c_FormaPago '{forma_pago}'.", kind="catalog")
        if metodo_pago == "PPD" and forma_pago and forma_pago != "99":
            add_err("sat_ppd_requires_forma_99", "FormaPago", "SAT CFDI 4.0 rule: MetodoPago='PPD' requires FormaPago='99'.", kind="catalog")

    subtotal = _dec(root.attrib.get("SubTotal"))
    descuento = _dec(root.attrib.get("Descuento")) or Decimal("0.00")
    total = _dec(root.attrib.get("Total"))
    if subtotal is None or subtotal < 0:
        add_err("cfdi_invalid_subtotal", "SubTotal", "Missing or negative SubTotal.", kind="math")
    if total is None or total < 0:
        add_err("cfdi_invalid_total", "Total", "Missing or negative Total.", kind="math")

    emisor = _find_child(root, "Emisor")
    receptor = _find_child(root, "Receptor")
    conceptos_node = _find_child(root, "Conceptos")
    impuestos_node = _find_child(root, "Impuestos")
    complemento_node = _find_child(root, "Complemento")

    emisor_rfc = emisor_nombre = emisor_regimen = ""
    if emisor is None:
        add_err("cfdi_missing_emisor", "Emisor", "Missing required cfdi:Emisor element.")
    else:
        emisor_rfc = (emisor.attrib.get("Rfc") or "").strip().upper()
        emisor_nombre = (emisor.attrib.get("Nombre") or "").strip()
        emisor_regimen = (emisor.attrib.get("RegimenFiscal") or "").strip()
        if not _RFC_PATTERN.match(emisor_rfc):
            add_err("sat_invalid_emisor_rfc", "Emisor.Rfc", f"Invalid Mexican RFC format '{emisor_rfc}'.", kind="catalog")
        if not emisor_nombre:
            add_err("cfdi_missing_emisor_nombre", "Emisor.Nombre", "Missing Emisor Nombre.")
        if emisor_regimen not in SAT_REGIMEN_FISCAL:
            add_err("sat_invalid_regimen_fiscal", "Emisor.RegimenFiscal", f"Invalid SAT c_RegimenFiscal '{emisor_regimen}'.", kind="catalog")

    receptor_rfc = receptor_nombre = receptor_uso = receptor_regimen = receptor_cp = ""
    if receptor is None:
        add_err("cfdi_missing_receptor", "Receptor", "Missing required cfdi:Receptor element.")
    else:
        receptor_rfc = (receptor.attrib.get("Rfc") or "").strip().upper()
        receptor_nombre = (receptor.attrib.get("Nombre") or "").strip()
        receptor_uso = (receptor.attrib.get("UsoCFDI") or "").strip().upper()
        receptor_regimen = (receptor.attrib.get("RegimenFiscalReceptor") or "").strip()
        receptor_cp = (receptor.attrib.get("DomicilioFiscalReceptor") or "").strip()
        if not _RFC_PATTERN.match(receptor_rfc):
            add_err("sat_invalid_receptor_rfc", "Receptor.Rfc", f"Invalid Receptor RFC '{receptor_rfc}'.", kind="catalog")
        if receptor_uso not in SAT_USO_CFDI:
            add_err("sat_invalid_uso_cfdi", "Receptor.UsoCFDI", f"Invalid SAT c_UsoCFDI '{receptor_uso}'.", kind="catalog")
        if receptor_regimen not in SAT_REGIMEN_FISCAL:
            add_err("sat_invalid_receptor_regimen", "Receptor.RegimenFiscalReceptor", f"Invalid SAT RegimenFiscalReceptor '{receptor_regimen}'.", kind="catalog")
        if not _CP_PATTERN.match(receptor_cp):
            add_err("sat_invalid_receptor_cp", "Receptor.DomicilioFiscalReceptor", f"Invalid 5-digit DomicilioFiscalReceptor '{receptor_cp}'.", kind="catalog")

    line_items: list[dict[str, Any]] = []
    conceptos_sum = Decimal("0.00")
    conceptos_text_lines: list[dict[str, Any]] = []
    if conceptos_node is None:
        add_err("cfdi_missing_conceptos", "Conceptos", "Missing required cfdi:Conceptos element.")
    else:
        conceptos = _find_all_children(conceptos_node, "Concepto")
        if not conceptos:
            add_err("cfdi_empty_conceptos", "Conceptos", "CFDI must include at least one cfdi:Concepto.")
        for idx, node in enumerate(conceptos, start=1):
            qty = _dec(node.attrib.get("Cantidad"))
            unit_val = _dec(node.attrib.get("ValorUnitario"))
            importe = _dec(node.attrib.get("Importe"))
            desc_amt = _dec(node.attrib.get("Descuento")) or Decimal("0.00")
            objeto_imp = (node.attrib.get("ObjetoImp") or "").strip()
            clave_prod = (node.attrib.get("ClaveProdServ") or "").strip()
            no_ident = (node.attrib.get("NoIdentificacion") or clave_prod or f"LINE-{idx}").strip()
            descripcion = (node.attrib.get("Descripcion") or "").strip()
            conceptos_text_lines.append({"text": f"{no_ident} {descripcion}"})

            if objeto_imp not in SAT_OBJETO_IMP:
                add_err("sat_invalid_objeto_imp", f"Concepto[{idx}].ObjetoImp", f"Invalid SAT c_ObjetoImp '{objeto_imp}'.", kind="catalog")
            if clave_prod and not re.fullmatch(r"[0-9]{8}", clave_prod):
                warnings.append({"code": "sat_clave_prod_serv_format", "message": f"Concepto[{idx}] ClaveProdServ '{clave_prod}' is not 8 digits."})
            if qty is None or unit_val is None or importe is None:
                add_err("cfdi_invalid_concepto_amounts", f"Concepto[{idx}]", "Concepto missing Cantidad, ValorUnitario, or Importe.", kind="math")
            else:
                expected_imp = (qty * unit_val).quantize(CENT, rounding=ROUND_HALF_UP)
                if abs(expected_imp - importe) > FISCAL_TOLERANCE:
                    add_err(
                        "cfdi_concepto_arithmetic_mismatch",
                        f"Concepto[{idx}].Importe",
                        f"Cantidad ({qty}) * ValorUnitario ({unit_val}) = {expected_imp} != Importe ({importe}).",
                        kind="math",
                    )
                conceptos_sum += importe

            line_items.append({
                "sku": no_ident[:60],
                "clave_prod_serv": clave_prod[:16],
                "description": descripcion[:200],
                "quantity": _q(qty) if qty is not None else "",
                "unit_price": _q(unit_val) if unit_val is not None else "",
                "discount": _q(desc_amt) if desc_amt > 0 else "",
                "line_total": _q(importe) if importe is not None else "",
                "computed_total": False,
                "page": 1,
            })

    trasladados = Decimal("0.00")
    retenidos = Decimal("0.00")
    if impuestos_node is not None:
        t_raw = _dec(impuestos_node.attrib.get("TotalImpuestosTrasladados"))
        r_raw = _dec(impuestos_node.attrib.get("TotalImpuestosRetenidos"))
        if t_raw is not None:
            trasladados = t_raw
        if r_raw is not None:
            retenidos = r_raw
        traslados_wrap = _find_child(impuestos_node, "Traslados")
        if traslados_wrap is not None:
            for tr in _find_all_children(traslados_wrap, "Traslado"):
                imp_code = (tr.attrib.get("Impuesto") or "").strip()
                if imp_code and imp_code not in SAT_IMPUESTO:
                    add_err("sat_invalid_impuesto", "Impuestos.Traslado.Impuesto", f"Invalid SAT c_Impuesto '{imp_code}'.", kind="catalog")

    if subtotal is not None and line_items and abs(conceptos_sum - subtotal) > FISCAL_TOLERANCE:
        add_err(
            "cfdi_subtotal_mismatch",
            "SubTotal",
            f"Sum of Conceptos ({_q(conceptos_sum)}) differs from SubTotal ({_q(subtotal)}).",
            kind="math",
        )
    if subtotal is not None and total is not None:
        expected_total = (subtotal - descuento + trasladados - retenidos).quantize(CENT, rounding=ROUND_HALF_UP)
        if abs(expected_total - total) > FISCAL_TOLERANCE:
            add_err(
                "cfdi_total_mismatch",
                "Total",
                f"SubTotal ({_q(subtotal)}) - Descuento ({_q(descuento)}) + Traslados ({_q(trasladados)}) - Retenciones ({_q(retenidos)}) = {expected_total} != Total ({_q(total)}).",
                kind="math",
            )

    uuid_val = ""
    fecha_timbrado = ""
    if complemento_node is not None:
        tfd = _find_child(complemento_node, "TimbreFiscalDigital")
        if tfd is not None:
            uuid_val = (tfd.attrib.get("UUID") or "").strip().upper()
            fecha_timbrado = (tfd.attrib.get("FechaTimbrado") or "").strip()
            if uuid_val and not _UUID_PATTERN.match(uuid_val):
                add_err("cfdi_invalid_uuid", "TimbreFiscalDigital.UUID", f"Invalid UUID format '{uuid_val}'.")
    if not uuid_val:
        warnings.append({
            "code": "cfdi_unsigned_no_tfd",
            "message": "No TimbreFiscalDigital UUID found (pre-stamped or unsigned XML).",
        })

    serie = (root.attrib.get("Serie") or "").strip()
    folio = (root.attrib.get("Folio") or "").strip()
    invoice_num = f"{serie}-{folio}" if (serie and folio) else (folio or serie or uuid_val[:18])
    po_hint_lines = [
        {"text": f"{root.attrib.get('CondicionesDePago', '')} {serie} {folio}"},
        *conceptos_text_lines,
    ]
    related_pos = extract_related_po_numbers(po_hint_lines)
    primary_order_num = related_pos[0] if related_pos else invoice_num

    net_tax = (trasladados - retenidos).quantize(CENT, rounding=ROUND_HALF_UP)
    values = {
        "order_number": primary_order_num,
        "invoice_number": invoice_num,
        "supplier": emisor_nombre,
        "tax_id": emisor_rfc,
        "issue_date": fecha[:10] if len(fecha) >= 10 else "",
        "currency": moneda or "MXN",
        "subtotal": _q(subtotal) if subtotal is not None else "",
        "tax": _q(max(Decimal("0.00"), net_tax)),
        "total": _q(total) if total is not None else "",
        "cfdi_uuid": uuid_val,
        "tipo_comprobante": tipo,
        "metodo_pago": metodo_pago,
        "forma_pago": forma_pago,
        "uso_cfdi": receptor_uso,
    }

    evidence = {
        key: [{
            "raw": str(val),
            "value": str(val),
            "page": 1,
            "method": "xml_cfdi40",
            "confidence": 99.0,
        }]
        for key, val in values.items()
        if val
    }

    issues = [
        {"field": err.get("field") or "fiscal", "code": err["code"], "message": err["message"]}
        for err in errors
    ]

    validation.update({
        "valid_structure": struct_ok,
        "valid_catalogs": catalog_ok,
        "valid_arithmetic": math_ok,
        "validation_layers": {
            "structure": "passed" if struct_ok else "failed",
            "consistency_and_catalogs": "passed" if (catalog_ok and math_ok) else "failed",
            "external_pac_sat": "not_performed",
        },
        "errors": errors,
        "warnings": warnings,
        "metadata": {
            "version": version,
            "uuid": uuid_val,
            "fecha_timbrado": fecha_timbrado,
            "tipo_comprobante": tipo,
            "tipo_comprobante_desc": SAT_TIPO_COMPROBANTE.get(tipo, ""),
            "emisor_rfc": emisor_rfc,
            "emisor_regimen": emisor_regimen,
            "receptor_rfc": receptor_rfc,
            "receptor_nombre": receptor_nombre,
            "receptor_uso_cfdi": receptor_uso,
            "receptor_regimen": receptor_regimen,
            "metodo_pago": metodo_pago,
            "forma_pago": forma_pago,
            "lugar_expedicion": lugar_exp,
            "trasladados": _q(trasladados),
            "retenidos": _q(retenidos),
        },
    })

    return {
        "values": values,
        "line_items": line_items,
        "evidence": evidence,
        "issues": issues,
        "page_count": 0,
        "method": "xml_cfdi40",
        "duration_ms": 2,
        "related_po_numbers": related_pos,
        "fiscal_validation": validation,
    }


def compare_cfdi_xml_and_pdf(xml_values: dict[str, Any], pdf_values: dict[str, Any]) -> dict[str, Any]:
    """Cross-check a CFDI 4.0 XML against its visual PDF representation."""
    mismatches = []
    checked_fields = ("total", "subtotal", "tax", "currency", "tax_id", "issue_date")
    compared = 0
    for field in checked_fields:
        xv = str(xml_values.get(field) or "").strip().upper()
        pv = str(pdf_values.get(field) or "").strip().upper()
        if xv and pv:
            compared += 1
            if xv != pv:
                mismatches.append({
                    "field": field,
                    "xml_value": xv,
                    "pdf_value": pv,
                })
    return {
        "consistent": len(mismatches) == 0 and compared > 0,
        "compared_fields": compared,
        "mismatches": mismatches,
        "is_fiscal_certification": False,
        "disclaimer": DISCLAIMER_EN,
    }
