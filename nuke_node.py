"""
Utility classes for managing Nuke nodes, including snapping to grid and avoiding overlap.

NukeNodes:
Wraps a list of NukeNode objects and has snapping and overlap avoidance methods.

NukeNode:
Wraps a single nuke.Node, also has a create_node() constructor.
Has nicer setters (node.x = 100 instead of node.setXpos(100))
Setters include:
    - x, y: set the node's center position
    - color: set the node's tile color
Methods include:
    - snap(): snap the node to the nearest grid point
    - step_left/right/up/down(): move the node by one grid unit in the given direction

NukeBackdrop & NukeGroup:
Subclasses of NukeNode that add the extra setters and functionality for those particular
node classes. Can be called directly or done automatically when called through NukeNode.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Generator, Iterable
from contextlib import contextmanager

import nuke

from . import node_storage


Rect = tuple[int, int, int, int]  # left, top, right, bottom

_NODE_SNAP_PADDING = 20  # pixels to pad snapped nodes by to avoid overlap and collision
_CELL_WIDTH, _CELL_HEIGHT = 100, 50  # pixels, roughly one node per cell. Only affects speed


class NukePrefs:
    """
    Reads the Nuke preferences the node wrappers need, on first use, and caches them.

    Share one instance between many NukeNodes so the preferences are only queried once.
    """

    def __init__(self):
        self._node = None  # cache for preferences node
        self._grid_size = None  # cache for (x, y) grid size
        self._tile_size = None  # cache for (width, height) default node size

    @property
    def node(self) -> nuke.Node:
        """
        Cache and return the preferences node.
        """
        if self._node is None:
            self._node = nuke.toNode('preferences')
            assert self._node is not None, "Preferences node not found"
        return self._node

    @property
    def grid_snap(self) -> bool:
        """
        Return True if the users settings is set to snap to the grid, False otherwise.
        """
        return self.node['SnapToGrid'].value()

    @property
    def tile_size(self) -> tuple[int, int]:
        """
        Cache and return the default (width, height) of a node.
        """
        if self._tile_size is None:
            self._tile_size = (
                max(int(self.node['TileWidth'].value()), 1),
                max(int(self.node['TileHeight'].value()), 1),
            )
        return self._tile_size

    @property
    def grid_size(self) -> tuple[int, int]:
        """
        Cache and return the (x, y) grid size, or the padded tile size if grid snapping is off.
        """
        if self._grid_size is None:
            if self.grid_snap:
                self._grid_size = (
                    max(int(self.node['GridWidth'].value()), 1),
                    max(int(self.node['GridHeight'].value()), 1),
                )
            else:
                tile_w, tile_h = self.tile_size
                self._grid_size = (tile_w + _NODE_SNAP_PADDING, tile_h + _NODE_SNAP_PADDING)
        return self._grid_size


class _RectIndex:
    """
    Finds overlapping rectangles quickly, by filing each one under the coarse cells it touches.

    A lookup only checks nearby rectangles, so it stays fast with thousands of nodes. It's
    plain Python data, so searching for a free space never calls into Nuke.
    """

    def __init__(self):
        self._cells = defaultdict(dict)  # (column, row) -> {key: rect}

    @staticmethod
    def _cells_for(rect: Rect):
        left, top, right, bottom = rect
        for column in range(left // _CELL_WIDTH, (right - 1) // _CELL_WIDTH + 1):
            for row in range(top // _CELL_HEIGHT, (bottom - 1) // _CELL_HEIGHT + 1):
                yield column, row

    def add(self, key, rect: Rect):
        for cell in self._cells_for(rect):
            self._cells[cell][key] = rect

    def remove(self, key, rect: Rect):
        for cell in self._cells_for(rect):
            del self._cells[cell][key]

    def blocked_until(self, rect: Rect) -> int | None:
        """
        The furthest right edge of anything overlapping `rect`, or None if the space is free.

        Touching edges don't count as an overlap.
        """
        left, top, right, bottom = rect
        edges = [
            other[2]
            for cell in self._cells_for(rect) if cell in self._cells
            for other in self._cells[cell].values()
            if other[0] < right and left < other[2] and other[1] < bottom and top < other[3]
        ]
        return max(edges, default=None)


class NukeNodes:
    """
    Wraps a list of nuke.Node objects to provide helpers to manipulate 
    them while maintaining the original API.
    """

    def __init__(self, nodes: Iterable[nuke.Node | NukeNode] | None = None):
        """
        `nodes` can mix raw nodes and NukeNodes, and defaults to all nodes. Duplicates are dropped.
        """
        if nodes is None:
            nodes = nuke.allNodes()
        self.prefs = NukePrefs()  # shared, so preferences are queried once for all nodes
        # # Unwrap NukeNodes so every node is rewrapped with the shared prefs.
        raw_nodes = (node.node if isinstance(node, NukeNode) else node for node in nodes)
        # # dict.fromkeys drops duplicates but keeps the order.
        self.nodes = [NukeNode(node, prefs=self.prefs) for node in dict.fromkeys(raw_nodes)]

    def __iter__(self):
        return iter(self.nodes)

    def __len__(self):
        return len(self.nodes)

    def __getitem__(self, index):
        return self.nodes[index]

    def __repr__(self) -> str:
        return repr(self.nodes)

    def __str__(self) -> str:
        return str([str(n) for n in self.nodes]).replace("'", '')
    
    def autoplace_snap(self, backdrops: bool = False, stickynotes: bool | None = None):
        """
        Snap all the wrapped nodes to the grid, then move any that overlap to a free space.

        Backdrops are left where they are, unless `backdrops` is True.
        """
        stickynotes = backdrops if stickynotes is None else stickynotes
        for node in self.nodes:
            if not backdrops and node.Class() == 'BackdropNode':
                continue
            if not stickynotes and node.Class() == 'StickyNote':
                continue
            node.snap()
        self.move_overlapping_nodes()

    def move_overlapping_nodes(self):
        """
        Move nodes that overlap another node right, in grid steps, to the next free space.

        Only these nodes move, but they avoid every node in the group, so a selection never
        lands on an unselected node. Where nodes overlap, the oldest one stays in place.
        Backdrops are ignored. Assumes all the nodes are in the same group.
        """
        if not self.nodes:
            return

        # # Read every position once up front, then work on plain numbers. Nuke is only
        # # called again to move the nodes that need it, once each.
        movable = {node.node: node for node in self.nodes}
        index = _RectIndex()
        rects = {}
        for raw_node in nuke.allNodes(group=self.nodes[0].node.parent()):
            if raw_node.Class() == 'BackdropNode':
                continue
            node = movable.get(raw_node) or NukeNode(raw_node, prefs=self.prefs)
            rect = node.rect
            index.add(raw_node, rect)
            if raw_node in movable:
                rects[raw_node] = rect

        # # allNodes is newest first, so newer nodes move out of the way of older ones.
        # # One pass is enough, because a node only ever moves to a space clear of all others.
        step = self.prefs.grid_size[0]
        last_offsets = {}  # rect -> offset last used from there, so big stacks don't re-search the row
        for raw_node, rect in rects.items():
            index.remove(raw_node, rect)
            left, top, right, bottom = rect
            offset = 0
            while (edge := index.blocked_until((left + offset, top, right + offset, bottom))) is not None:
                # # Jump straight past the blocker, rounding up to a whole grid step.
                offset += -(-(edge - left - offset) // step) * step
                offset = max(offset, last_offsets.get(rect, 0))
            index.add(raw_node, (left + offset, top, right + offset, bottom))
            if offset:
                last_offsets[rect] = offset
                raw_node.setXpos(left + offset)

    def step_left(self):
        for node in self.nodes:
            node.step_left()

    def step_right(self):
        for node in self.nodes:
            node.step_right()

    def step_down(self):
        for node in self.nodes:
            node.step_down()

    def step_up(self):
        for node in self.nodes:
            node.step_up()

    def select(self):
        for node in self.nodes:
            node.select()

    def deselect(self):
        for node in self.nodes:
            node.deselect()

class NukeNode:
    """
    Wraps an nuke.Node to provide helpers to manipulate it while maintaining the original API.
    There are special subclasses for Backdrops and Groups that get applied automatically on __new__.
    """

    store_knob_name: str = 'store_knob'
    store_knob_tab: str | None = 'storage_tab'
    store_base64: bool = False  # format for new storage knobs, False for readable text

    def __new__(cls, node=None, prefs=None):  # node=None so copy() works
        """Return the specialised wrapper for the node's class, if there is one."""
        if cls is NukeNode and isinstance(node, nuke.Node):

            # All available sub class wrappers get mapped to their node classes here:
            wrappers: dict[str, type] = {  # 'node class': wrapper
                'BackdropNode': NukeBackdrop,
                'Group': NukeGroup,
                'LiveGroup': NukeGroup,
            }

            cls = wrappers.get(node.Class(), cls)
        return super().__new__(cls)

    def __init__(self, node: nuke.Node, prefs: NukePrefs | None = None):
        """
        `prefs` is an optional shared preferences cache. Without it, the node looks up its own.
        """
        if not isinstance(node, nuke.Node):
            raise TypeError(f"Expected nuke.Node, got {type(node).__name__}")
        self.node = node

        self._prefs = prefs if prefs is not None else NukePrefs()

    def __getattr__(self, name):
        # Pass anything not defined here to the wrapped node (name(), knobs(), etc.)
        # # 'node' itself must not be forwarded: copy/deepcopy build the object without
        # # __init__, so self.node doesn't exist yet and the lookup would recurse forever.
        if name == 'node':
            raise AttributeError(name)
        return getattr(self.node, name)

    def __getitem__(self, knob):
        return self.node[knob]

    def __eq__(self, other) -> bool:
        """Equal when both wrap the same Nuke node, or `other` is that raw nuke.Node."""
        other = other.node if isinstance(other, NukeNode) else other
        return isinstance(other, nuke.Node) and self.node == other

    def __hash__(self):
        """Hash as the wrapped node, so wrappers work in sets and as dict keys.

        Matches __eq__: a wrapper and its raw nuke.Node hash the same. Nuke's own
        node hash is stable across renames and still works after the node is deleted.
        """
        return hash(self.node)

    def _full_name(self) -> str:
        """The node's full name, or '<deleted>' if the node no longer exists."""
        # # Any call on a deleted node raises ValueError; repr/str must not, or
        # # debugging output and tracebacks break.
        try:
            return self.node.fullName()
        except ValueError:
            return '<deleted>'

    def __repr__(self):
        name = self._full_name()
        if name == '<deleted>':
            return "NukeNode(<deleted>)"
        return f"{type(self).__name__}(nuke.toNode({name!r}))"

    def __str__(self):
        return f"{type(self).__name__}({self._full_name()})"

    def __bool__(self):  # always true because of the catch in __init__, but this is here for completeness
        return self.node is not None

    def __setattr__(self, name, value):
        """Raise on unknown names, so typos don't silently do nothing."""
        # # node and _prefs are set in __init__, so the class itself doesn't have them.
        if name not in ('node', '_prefs') and not hasattr(type(self), name):
            raise AttributeError(f"{type(self).__name__} has no settable property {name!r}")
        super().__setattr__(name, value)

    @classmethod
    def create_node(cls, *args, **kwargs):
        """
        Create a new node of the given type and return it wrapped in a NukeNode.
        """
        return cls(nuke.createNode(*args, **kwargs))

    @property
    def color(self):
        return self.node['tile_color'].value()

    @color.setter
    def color(self, value):
        self.node['tile_color'].setValue(value)

    @property
    def prefs_node(self) -> nuke.Node:
        return self._prefs.node

    @property
    def grid_x(self) -> int:
        return self._prefs.grid_size[0]

    @property
    def grid_y(self) -> int:
        return self._prefs.grid_size[1]

    @property
    def grid_snap(self) -> bool:
        """
        Return True if the users settings is set to snap to the grid, False otherwise.
        """
        return self._prefs.grid_snap

    @property
    def x(self):
        return self.node.xpos() + self.w // 2

    @x.setter
    def x(self, value):
        self.node.setXpos(int(value) - self.w // 2)

    @property
    def y(self):
        return self.node.ypos() + self.h // 2

    @y.setter
    def y(self, value):
        self.node.setYpos(int(value) - self.h // 2)

    @property
    def w(self):
        return self.node.screenWidth()

    @property
    def h(self):
        return self.node.screenHeight()

    @property
    def rect(self) -> Rect:
        """
        The node's (left, top, right, bottom) in the node graph.

        Nuke reports a size of 0 for nodes it hasn't drawn yet, so those use the default tile size.
        """
        left, top = self.node.xpos(), self.node.ypos()
        tile_w, tile_h = self._prefs.tile_size
        return left, top, left + (self.w or tile_w), top + (self.h or tile_h)

    def step_left(self):
        self.x -= self.grid_x

    def step_right(self):
        self.x += self.grid_x

    def step_up(self):
        self.y -= self.grid_y

    def step_down(self):
        self.y += self.grid_y

    def snap(self):
        """
        Move the node's centre to the nearest grid point.
        """
        self.x = (self.x + self.grid_x // 2) // self.grid_x * self.grid_x
        self.y = (self.y + self.grid_y // 2) // self.grid_y * self.grid_y

    def snap_left(self):
        self.x = ((self.x - 1) // self.grid_x) * self.grid_x

    def snap_right(self):
        self.x = (self.x // self.grid_x + 1) * self.grid_x

    def snap_up(self):
        self.y = ((self.y - 1) // self.grid_y) * self.grid_y

    def snap_down(self):
        self.y = (self.y // self.grid_y + 1) * self.grid_y

    def select(self):
        self.setSelected(True)

    def deselect(self):
        self.setSelected(False)

    # ---------------------------------------------------------------------------
    # Node data storage (Generic) - Dicts only, for now
    # ---------------------------------------------------------------------------

    def store_data(self, data: dict, knob_name: str | None = None,
                   tab_name: str | None = None, hide: bool = True, lock: bool = False,
                   use_base64: bool | None = None):
        """
        Store a dict on the node in a hidden knob.

        The knob is created if it doesn't exist. Names default to the class's
        store_knob_name and store_knob_tab. Set store_knob_tab to None to add the
        knob to the node's existing user tab (Nuke makes a visible 'User' tab if
        there isn't one).

        The knob can hold any JSON-serializable data. `use_base64` False stores it as
        readable JSON, but falls back to base64 if the data holds characters Nuke would
        corrupt on load (see node_storage). None keeps the knob's current format, or
        uses the class's store_base64 if the knob is new or empty.
        """
        knob_name = knob_name or self.store_knob_name
        tab_name = tab_name or self.store_knob_tab

        # Only creates if the knob is missing:
        node_storage.create_hidden_store_knobs(self.node, knob_name, tab_name, hide, lock)
        if use_base64 is None and not self.node[knob_name].value():
            use_base64 = self.store_base64
        node_storage.save_dict_to_knob(self.node, knob_name, data, use_base64)

    def get_data(self, knob_name: str | None = None) -> dict:
        """Load the storage knobs data, raises if the knob is missing (use the data property to avoid the error)."""
        knob = self.node.knob(knob_name or self.store_knob_name)
        if knob is None:
            raise ValueError(f"Store knob not found on {self._full_name()}")
        return node_storage.read_dict_from_knob(self.node, knob_name or self.store_knob_name)

    def update_data(self, **values):
        """Merge the given keys into the stored data."""
        self.data = {**self.data, **values}

    def make_data_readable(self, knob_name: str | None = None) -> bool:
        """
        Convert the stored data from base64 to readable JSON, if Nuke can load it safely.

        Returns True if the data is now readable, including if it already was. Returns False
        and changes nothing if it has to stay base64, or there's no data.
        """
        return node_storage.make_knob_readable(self.node, knob_name or self.store_knob_name)

    @property
    def data(self):
        """Return the node's storage data or {}"""
        return node_storage.read_dict_from_knob(self.node, self.store_knob_name)

    @data.setter
    def data(self, data):
        self.store_data(data)

    def delete_data(self, knob_name: str | None=None, tab_name: str | None = None):
        """Deletes the storage knob and the tab, if given or is the default."""
        knob_name = knob_name or self.store_knob_name
        if tab_name is None and knob_name == self.store_knob_name:
            tab_name = self.store_knob_tab
        
        node_storage.delete_hidden_store_knobs(self.node, knob_name, tab_name)


class NukeBackdrop(NukeNode):
    @property
    def w(self) -> int:
        return int(self.node['bdwidth'].value())

    @w.setter
    def w(self, value):
        self.node['bdwidth'].setValue(int(value))

    @property
    def h(self) -> int:
        return int(self.node['bdheight'].value())

    @h.setter
    def h(self, value):
        self.node['bdheight'].setValue(int(value))

    @property
    def corner_tl(self) -> tuple[int, int]:  # top left corner
        return self.node.xpos(), self.node.ypos()

    @corner_tl.setter
    def corner_tl(self, value):
        self.node.setXYpos(*map(int, value))

    @property
    def corner_br(self) -> tuple[int, int]:  # bottom right corner
        return self.node.xpos() + self.w, self.node.ypos() + self.h

    @corner_br.setter
    def corner_br(self, value):
        self.node['bdwidth'].setValue(int(value[0] - self.xpos()))
        self.node['bdheight'].setValue(int(value[1] - self.ypos()))


class NukeGroup(NukeNode):
    node: nuke.Group  # narrows the type for Pylance, does nothing at runtime

    def __enter__(self):
        self.node.begin()
        return self

    def __exit__(self, *exc):
        self.node.end()

    def internalNode(self, node_name) -> NukeNode | None:
        n = self.node.node(node_name)
        if isinstance(n, nuke.Node):
            return NukeNode(n)

    def internalNodes(self, class_filter: str | None = None) -> NukeNodes:
        if class_filter is not None:
            nodes = []
            for node in self.node.nodes():
                if node.Class() == class_filter:
                    nodes.append(node)
            return NukeNodes(nodes)
        return NukeNodes(self.node.nodes())


@contextmanager
def undo_block(label: str) -> Generator[None, None, None]:
    # # Not `with nuke.Undo(label)`, which Nuke 17 doesn't accept.
    nuke.Undo.begin(label)
    try:
        yield
    finally:
        nuke.Undo.end()


def dependents(node: NukeNode) -> list[tuple[nuke.Node, int]]:
    """Every (node, input number) plugged into this node."""
    found = node.dependent(nuke.INPUTS | nuke.HIDDEN_INPUTS, forceEvaluate=False)
    return [(other, i) for other in found for i in range(other.inputs()) if other.input(i) == node.node]


def reconnect(wires: Iterable[tuple[nuke.Node, int]], node: nuke.Node | None) -> None:
    for other, index in wires:
        other.setInput(index, node)
