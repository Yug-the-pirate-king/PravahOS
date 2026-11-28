import itertools
from tempfile import NamedTemporaryFile

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.writer.excel import save_workbook

def save_virtual_workbook(workbook):
    with NamedTemporaryFile() as f:
        save_workbook(workbook, f)
        f.seek(0)
        return f.read()

_BD = Side(style='thin', color="000000")
_CENTER = Alignment(
    horizontal="center",
    vertical="center",
)
_RIGHT = Alignment(
    horizontal="right",
    vertical="center",
)
_FONT_TITLE = Font(name='Arial', size=18, bold=True)
_FONT_HEADER = Font(name='Arial', size=12, bold=True)
_FONT_VALUE = Font(name='Calibri', size=12, bold=False)

def add_all_border(cell_):
    """ Add thin borders to all sides of a cell """
    cell_.border = Border(left=_BD, top=_BD, right=_BD, bottom=_BD)

def cell_center(cell_):
    """ Center-align cell horizontally and vertically """
    cell_.alignment = _CENTER

def cell_right(cell_):
    """ Right-align cell horizontally and center-align vertically """
    cell_.alignment = _RIGHT

def gen_workbook(title, thead, trs, trs_types=()):
    wb = Workbook()
    ws = wb.active
    ws.append([title, ])
    ws.append(thead)
    for tr in trs:
        _tr = []
        for index, value in enumerate(tr):
            try:
                value_type = trs_types[index]
            except IndexError:
                value_type = "str"
            if value_type == "str":
                value = str(value)
            elif value_type == "int":
                value = int(value)
            elif value_type == "float":
                value = float(value)
            else:
                raise ValueError("Unable to parse column data type: " + str(value_type))
            _tr.append(value)
        ws.append(_tr)
    # Merge first row (title)
    ws.merge_cells("A1:%s1" % ws[2][-1].column_letter)
    # Center-align and add all borders to every cell
    for cell in itertools.chain.from_iterable(ws.rows):
        cell_center(cell)
        add_all_border(cell)
    # Set fonts for each row
    ws['A1'].font = _FONT_TITLE
    for cell in ws[2]:
        cell.font = _FONT_HEADER
    for cell in itertools.chain.from_iterable(list(ws.rows)[2:]):
        cell.font = _FONT_VALUE
    # Auto-fit column widths
    for col in ws.columns:
        max_len_set = set()
        for cell in col:
            cell_len = 0
            if not cell.value:
                continue
            for char in str(cell.value):
                if ord(char) <= 256:
                    cell_len += 1.3
                else:
                    cell_len += 2.6
            max_len_set.add(cell_len)
        ws.column_dimensions[col[1].column_letter].width = max(max_len_set)
    return save_virtual_workbook(wb)

def test():
    title_ = "Title"
    thead_ = ["Head 1", "Head 2", "Head 3"]
    trs_ = [["Value 1", "Value 2", "Value 3"] for _ in range(9)]
    return gen_workbook(title_, thead_, trs_)
