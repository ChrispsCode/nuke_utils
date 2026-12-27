"""
Copied from Template Module Manager (TMM)

Data is stored as JSON, either as readable text (the default for dicts) or base64-encoded.

Nuke runs TCL substitution on a String_Knob's value when a script is loaded or
pasted, which corrupts JSON holding backslashes, $ or square brackets. Data with any
of those is always saved as base64, whatever the caller asked for. Reading
detects the format by itself.
"""
from __future__ import annotations

import base64
import json
from typing import Any

import nuke

# # Quotes, newlines and non-ASCII characters count too, as JSON escapes them with a backslash.
# # % is only a precaution: it survived save/reopen in testing (15.2 and 17.1).
_UNSAFE_CHARACTERS = '\\$[]%'


def _get_knob(node: nuke.Node, knob_name: str) -> nuke.Knob:
    knob = node.knob(knob_name)
    if knob is None:
        raise KeyError(f"Knob '{knob_name}' not found on node '{node.name()}'. "
                       "Call create_hidden_store_knobs() first.")
    return knob


def _encode(data: list | dict, use_base64: bool = True) -> str:
    text = json.dumps(data)
    if use_base64 or any(character in text for character in _UNSAFE_CHARACTERS):
        return base64.b64encode(text.encode('utf-8')).decode('ascii')
    return text


def _is_base64(value: str) -> bool:
    # # A JSON dict or list always starts with a bracket, which base64 never contains.
    return not value.lstrip().startswith(('{', '['))


def _decode(value: str) -> Any:
    if _is_base64(value):
        value = base64.b64decode(value).decode('utf-8')
    return json.loads(value)


# ---------------------------------------------------------------------------
# Node data storage (Generic)
# ---------------------------------------------------------------------------

def save_list_to_knob(node: nuke.Node, knob_name: str, data: list) -> None:
    """Save a list to a nuke node's knob as base64 JSON (a list's brackets aren't safe as text)."""
    _get_knob(node, knob_name).setValue(_encode(data))


def read_list_from_knob(node: nuke.Node, knob_name: str) -> list:
    """Read a list from a nuke node's knob, in either format."""
    knob = node.knob(knob_name)
    if knob is None or not knob.value():
        return []
    return _decode(knob.value())


def save_dict_to_knob(node: nuke.Node, knob_name: str, data: dict,
                      use_base64: bool | None = None) -> None:
    """
    Save a dict to a nuke node's knob as JSON.

    `use_base64` False saves readable text, unless the data holds unsafe characters (see
    the module docstring). None keeps the knob's current format, or readable if it's empty.
    """
    knob = _get_knob(node, knob_name)
    if use_base64 is None:
        use_base64 = bool(knob.value()) and _is_base64(knob.value())
    knob.setValue(_encode(data, use_base64))


def read_dict_from_knob(node: nuke.Node, knob_name: str) -> dict:
    """Read a dict from a nuke node's knob, in either format."""
    knob = node.knob(knob_name)
    if knob is None or not knob.value():
        return {}
    return _decode(knob.value())


def make_knob_readable(node: nuke.Node, knob_name: str) -> bool:
    """
    Convert a knob's base64 data to readable JSON, if it's safe as text.

    Returns True if the knob was converted or is already readable. 
    Returns False and leaves it alone if the data holds unsafe 
    characters, or there's no data.
    """
    knob = node.knob(knob_name)
    if knob is None or not knob.value():
        return False
    if not _is_base64(knob.value()):
        return True
    text = _encode(_decode(knob.value()), use_base64=False)
    if _is_base64(text):  # not safe as text, so _encode fell back to base64
        return False
    knob.setValue(text)
    return True


def create_hidden_store_knobs(node: nuke.Node, knob_name: str = 'store_knob',
                               tab_name: str | None = None, hide: bool = True, lock: bool = False) -> None:
    """
    Create hidden knobs on the given node to store data.

    The knobs are created as String_Knobs with the given names, and are
    hidden from the user. They can be used to store JSON data
    using the save_*_to_knob() functions above.
    """
    if tab_name and node.knob(tab_name) is None:
        tab_knob = nuke.Tab_Knob(tab_name)
        node.addKnob(tab_knob)
        if hide:
            tab_knob.setFlag(nuke.INVISIBLE)

    if node.knob(knob_name) is None:
        store_knob = nuke.String_Knob(knob_name, '')
        store_knob.setValue('')
        node.addKnob(store_knob)
        if hide:
            store_knob.setFlag(nuke.INVISIBLE)
        if lock:
            store_knob.setEnabled(False)


def delete_hidden_store_knobs(node: nuke.Node, knob_name: str = 'store_knob', tab_name: str | None = None) -> None:
    """Delete the hidden store knobs from the given node."""
    knob = node.knob(knob_name)
    if knob is not None:
        node.removeKnob(knob)

    if tab_name:
        tab = node.knob(tab_name)
        if tab is not None:
            node.removeKnob(tab)
