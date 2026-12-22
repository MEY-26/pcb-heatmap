"""Pure KiCad board-file stackup parsing for PCB Heatmap.

This module has no pcbnew, wx or NumPy dependency, so the portable test group
can check copper-layer alias matching without a KiCad installation.
"""
from __future__ import annotations

from pathlib import Path
import re

from .model import AnalysisError, Layer

_IU = 1_000_000.0


def _parse(text, require_board=True):
    """Small data-only s-expression parser; does not evaluate board contents."""
    tokens = re.finditer(r'\(|\)|"(?:\\.|[^"\\])*"|[^\s()]+', text)
    stack, root = [], None
    for match in tokens:
        token = match.group()
        if token == '(':
            node = []
            if stack:
                stack[-1].append(node)
            stack.append(node)
            if root is None:
                root = node
        elif token == ')':
            if not stack:
                raise AnalysisError('Invalid KiCad file: unmatched closing parenthesis.')
            stack.pop()
        else:
            if token.startswith('"'):
                token = re.sub(r'\\([\\"])', r'\1', token[1:-1])
            if not stack:
                raise AnalysisError('Invalid KiCad file.')
            stack[-1].append(token)
    if stack or not root or (require_board and root[0] != 'kicad_pcb'):
        raise AnalysisError('Not a complete .kicad_pcb file.')
    return root


def _child(node, key):
    return next((x for x in node if isinstance(x, list) and x and x[0] == key), None)


def _number(node, key, default=None):
    found = _child(node or [], key)
    return float(found[1]) if found and len(found) > 1 else default


def _find_block(text, key):
    """Return the balanced ``(key ...)`` s-expression, or None.

    Tokenising the whole 22 MB board just to locate the stackup cost more than
    the rest of inspection, so only that subtree is parsed.
    """
    start = text.find('(' + key)
    if start < 0:
        return None
    depth, in_string, escape = 0, False, False
    for position in range(start, len(text)):
        character = text[position]
        if in_string:
            if escape:
                escape = False
            elif character == '\\':
                escape = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character == '(':
            depth += 1
        elif character == ')':
            depth -= 1
            if depth == 0:
                return text[start:position + 1]
    return None


def _read_stackup(path, board):
    native_ids = list(board.GetEnabledLayers().CuStack())
    names = [board.GetLayerName(i) for i in native_ids]
    standard = []
    for layer_id in native_ids:
        try:
            standard.append(board.GetStandardLayerName(layer_id))
        except Exception:
            standard.append(None)
    lookup = {}
    for index, (name, canonical) in enumerate(zip(names, standard)):
        if name:
            lookup[name] = index
        if canonical:
            lookup[canonical] = index
    try:
        nominal = board.GetDesignSettings().GetBoardThickness() / _IU
    except Exception:
        nominal = 1.6
    text = Path(path).read_text(encoding='utf-8-sig')
    block = _find_block(text, 'stackup')
    stack = _parse(block, require_board=False) if block else None
    copper = []
    z = 0.0
    warnings = []
    if stack:
        copper_by_index = {}
        order = []
        for item in stack[1:]:
            if not isinstance(item, list) or not item or item[0] != 'layer':
                continue
            name = item[1]
            if name in lookup:
                index = lookup[name]
                if index in copper_by_index:
                    raise AnalysisError('Physical stackup repeats a copper layer.')
                thickness = _number(item, 'thickness')
                if thickness is None or thickness <= 0:
                    raise AnalysisError(f'Missing copper thickness in stackup: {name}.')
                copper_by_index[index] = Layer(names[index], thickness, z + thickness / 2)
                order.append(index)
                z += thickness
            elif str(name).lower().startswith('dielectric '):
                # KiCad can store multiple dielectric sublayers within one item.
                thicknesses = [float(c[1]) for c in item[2:] if isinstance(c, list)
                               and c and c[0] == 'thickness']
                if not thicknesses or any(t <= 0 for t in thicknesses):
                    raise AnalysisError(f'Missing dielectric thickness: {name}.')
                z += sum(thicknesses)
        if order != list(range(len(native_ids))):
            raise AnalysisError('Physical stackup does not match the enabled copper-layer order.')
        copper = [copper_by_index[index] for index in range(len(native_ids))]
        # Mask is excluded from the FR4/copper heat-conduction slab.
        if abs(z - nominal) > max(.05, nominal * .05):
            warnings.append(f'Copper/dielectric stackup is {z:.4g} mm; nominal board thickness '
                            f'is {nominal:.4g} mm. The physical stackup is used.')
    else:
        # Inspect may still be useful, but analysis must not invent foil thickness.
        warnings.append('No explicit physical stackup. Set copper and dielectric thicknesses in Board Setup.')
        copper = [Layer(name, 0.0, nominal * (i + .5) / len(names)) for i, name in enumerate(names)]
        z = nominal
    return native_ids, copper, z, warnings
