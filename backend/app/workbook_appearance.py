"""Read presentation metadata for the visible portion of a source workbook."""

from colorsys import hls_to_rgb, rgb_to_hls
import math
import re

from app.catalog_excel import NS, xml
from app.workbook_cells import simple_sheet_actions


DRAWING = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
HEX = re.compile(r"(?:[0-9A-Fa-f]{2})?([0-9A-Fa-f]{6})\Z")
DEFAULT_THEME = ("FFFFFF", "000000", "EEECE1", "1F497D", "4F81BD", "C0504D",
                 "9BBB59", "8064A2", "4BACC6", "F79646", "0000FF", "800080")
INDEXED = ("000000", "FFFFFF", "FF0000", "00FF00", "0000FF", "FFFF00", "FF00FF", "00FFFF",
           "000000", "FFFFFF", "FF0000", "00FF00", "0000FF", "FFFF00", "FF00FF", "00FFFF",
           "800000", "008000", "000080", "808000", "800080", "008080", "C0C0C0", "808080",
           "9999FF", "993366", "FFFFCC", "CCFFFF", "660066", "FF8080", "0066CC", "CCCCFF",
           "000080", "FF00FF", "FFFF00", "00FFFF", "800080", "800000", "008080", "0000FF",
           "00CCFF", "CCFFFF", "CCFFCC", "FFFF99", "99CCFF", "FF99CC", "CC99FF", "FFCC99",
           "3366FF", "33CCCC", "99CC00", "FFCC00", "FF9900", "FF6600", "666699", "969696",
           "003366", "339966", "003300", "333300", "993300", "993366", "333399", "333333")


def _number(value, default):
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def _hex(value):
    match = HEX.fullmatch(value or "")
    return match[1] if match else None


def _theme(package):
    if "xl/theme/theme1.xml" not in package.namelist():
        return DEFAULT_THEME
    root = xml(package.read("xl/theme/theme1.xml"))
    scheme = root.find(f".//{DRAWING}clrScheme")
    if scheme is None:
        return DEFAULT_THEME
    names = ("lt1", "dk1", "lt2", "dk2", *(f"accent{i}" for i in range(1, 7)), "hlink", "folHlink")
    colors = []
    for name, default in zip(names, DEFAULT_THEME):
        element = scheme.find(DRAWING + name)
        child = element[0] if element is not None and len(element) else None
        colors.append(_hex(child.get("lastClr") or child.get("val")) or default if child is not None else default)
    return colors


def _color(element, theme, indexed):
    if element is None:
        return None
    color = _hex(element.get("rgb"))
    for attribute, palette in (("theme", theme), ("indexed", indexed)):
        index = element.get(attribute, "")
        if color is None and index.isascii() and index.isdigit() and len(index) < 4 and int(index) < len(palette):
            color = palette[int(index)]
    if not color:
        return None
    tint = max(-1, min(1, _number(element.get("tint"), 0)))
    if tint:
        hue, light, saturation = rgb_to_hls(*(int(color[i:i + 2], 16) / 255 for i in (0, 2, 4)))
        light = light * (1 + tint) if tint < 0 else light + (1 - light) * tint
        color = "".join(f"{round(channel * 255):02x}" for channel in hls_to_rgb(hue, light, saturation))
    return "#" + color


def _styles(package, used, *, include_indent=False):
    if not used or "xl/styles.xml" not in package.namelist():
        return {}
    root = xml(package.read("xl/styles.xml"))
    theme = _theme(package)
    indexed = [_hex(item.get("rgb")) for item in root.findall(f"{{{NS}}}colors/{{{NS}}}indexedColors/*")] or INDEXED
    xfs, fonts, fills, borders = (root.findall(f"{{{NS}}}{name}/*") for name in ("cellXfs", "fonts", "fills", "borders"))

    def entry(collection, xf, attribute):
        index = int(_number(xf.get(attribute), 0))
        return collection[index] if 0 <= index < len(collection) else None

    result = {}
    for key in used:
        index = int(_number(key, -1))
        if not 0 <= index < len(xfs):
            continue
        xf = xfs[index]
        font = entry(fonts, xf, "fontId")
        fill = entry(fills, xf, "fillId")
        border = entry(borders, xf, "borderId")
        pattern = fill.find(f"{{{NS}}}patternFill") if fill is not None else None
        style = {}
        if pattern is not None and pattern.get("patternType") == "solid":
            style["fill"] = _color(pattern.find(f"{{{NS}}}fgColor"), theme, indexed)
        if font is not None and (style.get("fill") or xf.get("fontId", "0") != "0"):
            style["color"] = _color(font.find(f"{{{NS}}}color"), theme, indexed)
            for tag, field in (("b", "bold"), ("i", "italic"), ("u", "underline")):
                node = font.find(f"{{{NS}}}{tag}")
                if node is not None and node.get("val") not in ("0", "false", "none"):
                    style[field] = True
        if border is not None:
            edges = {}
            for side in ("top", "bottom", "left", "right"):
                edge = border.find(f"{{{NS}}}{side}")
                if edge is not None and (line := edge.get("style")) and line != "none":
                    edges[side] = dict(color=_color(edge.find(f"{{{NS}}}color"), theme, indexed),
                                       line="dotted" if line == "dotted" else "dashed" if "ash" in line.lower() else
                                       "double" if line == "double" else "solid",
                                       width=3 if line in ("thick", "double") else 2 if line.startswith("medium") else 1)
            if edges:
                style["borders"] = edges
        alignment = xf.find(f"{{{NS}}}alignment")
        if include_indent and alignment is not None and alignment.get("indent"):
            style["indent"] = int(alignment.get("indent"))
        if alignment is not None and alignment.get("horizontal") in ("left", "center", "right"):
            style["align"] = alignment.get("horizontal")
        if style := {key: value for key, value in style.items() if value is not None}:
            result[key] = style
    return result


def workbook_appearance(package, sheet, parts, title, page, *, structure=False):
    visible = {number for number, _ in page}
    used = {str(cell["style"]) for _, row in page for cell in row.values() if cell["style"] is not None}
    widths = []
    for node in sheet.findall(f"{{{NS}}}cols/{{{NS}}}col"):
        first = int(_number(node.get("min"), 0))
        last = int(_number(node.get("max"), 0))
        width = _number(node.get("width"), 0)
        if 0 < first <= last <= 16384 and width > 0:
            widths.append([first, last, round(min(width, 255) * 7 + 5)])
    heights = {}
    for node in sheet.findall(f"{{{NS}}}sheetData/{{{NS}}}row"):
        number = int(_number(node.get("r"), 0))
        height = _number(node.get("ht"), 0)
        if number in visible and height > 0:
            heights[number] = round(min(height, 409) * 4 / 3)
    can_rename = structure and simple_sheet_actions(package, title, parts, sheet)
    return dict(widths=widths, heights=heights, styles=_styles(package, used),
                can_rename=can_rename, can_delete=can_rename and len(parts) > 1)
