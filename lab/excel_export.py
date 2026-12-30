"""Excel downloads from the same typed records as the CSV exports."""
import csv
from io import BytesIO, StringIO

from fastapi import HTTPException
from fastapi.responses import Response
from xlsxwriter import Workbook
from xlsxwriter.utility import cell_autofit_width


def export_response(rows, fields, *, format, filename, sheet_name, excel_filename=None):
    """Both formats follow the calling experiment's own CSV column order."""
    if format == "xlsx":
        return excel_response(rows, fields, excel_filename or filename, sheet_name)
    buffer = StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return Response("\ufeff" + buffer.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}.csv"'})


def excel_response(rows, fields, filename, sheet_name):
    if len(rows) > 1_048_575:
        raise HTTPException(422, "Dữ liệu vượt giới hạn một trang Excel. Hãy xuất CSV.")
    output = BytesIO()
    options = {"constant_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    with Workbook(output, options) as book:
        sheet = book.add_worksheet(sheet_name)
        header = book.add_format({"bold": True, "font_color": "white", "bg_color": "#01796F",
                                  "valign": "vcenter", "align": "left"})
        sheet.freeze_panes(1, 0)
        sheet.set_row(0, 25)
        sheet.write_row(0, 0, fields, header)
        sheet.autofilter(0, 0, len(rows), len(fields)-1)
        widths = [max(105, cell_autofit_width(name)+36) for name in fields]
        for index, row in enumerate(rows, 1):
            values = [row.get(field) for field in fields]
            sheet.write_row(index, 0, values)
            if index <= 200:
                for col, value in enumerate(values):
                    if value is not None:
                        widths[col] = max(widths[col], cell_autofit_width(str(value))+12)
        for col, width in enumerate(widths):
            sheet.set_column_pixels(col, col, min(540, width))
    return Response(output.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'})
