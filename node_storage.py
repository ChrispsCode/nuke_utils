"""
Copied from Template Module Manager (TMM)

Data is stored as base64-encoded JSON. Nuke runs TCL substitution on a
String_Knob's value when a script is loaded or pasted, which corrupts raw JSON
holding \\, ", \\n, $ or [...]. Base64 has none of those characters.
"""
from __future__ import annotations

import base64
import json
from typing import Any

import nuke


def _get_knob(node: nuke.Node, knob_name: str) -> nuke.Knob:
    knob = node.knob(knob_name)
    if knob is None:
        raise KeyError(f"Knob '{knob_name}' not found on node '{node.name()}'. "
                       "Call create_hidden_store_knobs() first.")
    return knob


def _encode(data: list | dict) -> str:
    return base64.b64encode(json.dumps(data).encode('utf-8')).decode('ascii')


def _decode(value: str) -> Any:
    return json.loads(base64.b64decode(value).decode('utf-8'))


# ---------------------------------------------------------------------------
# Node data storage (Generic)
# ---------------------------------------------------------------------------

def save_list_to_knob(node: nuke.Node, knob_name: str, data: list) -> None:
    """Save a list to a nuke node's knob as base64 JSON."""
    _get_knob(node, knob_name).setValue(_encode(data))


def read_list_from_knob(node: nuke.Node, knob_name: str) -> list:
    """Read a list from a nuke node's knob containing base64 JSON."""
    knob = node.knob(knob_name)
    if knob is None or not knob.value():
        return []
    return _decode(knob.value())


def save_dict_to_knob(node: nuke.Node, knob_name: str, data: dict) -> None:
    """Save a dict to a nuke node's knob as base64 JSON."""
    _get_knob(node, knob_name).setValue(_encode(data))


def read_dict_from_knob(node: nuke.Node, knob_name: str) -> dict:
    """Read a dict from a nuke node's knob containing base64 JSON."""
    knob = node.knob(knob_name)
    if knob is None or not knob.value():
        return {}
    return _decode(knob.value())


def create_hidden_store_knobs(node: nuke.Node, knob_name: str = 'store_knob',
                               tab_name: str | None = None, hide: bool = True, lock: bool = False) -> None:
    """
    Create hidden knobs on the given node to store data.

    The knobs are created as String_Knobs with the given names, and are
    hidden from the user. They can be used to store base64 JSON data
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
