"""Small writers for geodata test inputs: GeoTIFF (classic and BigTIFF), shapefile header, dBASE header, FlatGeobuf
header. Just enough of the formats for the extractors; not for real use."""

import struct

# --- TIFF -------------------------------------------------------------------------------------------------------
_TYPES = {"B": 1, "s": 2, "H": 3, "I": 4, "d": 12, "Q": 16}


def tiff(tags: dict, width=30, height=20, big=False, ifd_at_end=False, pixel_bytes=None) -> bytes:
    """TIFF with one IFD. tags: {tag: (code, values)}; code is a struct code ('H', 'I', 'd', 's' for ASCII).
    Image size tags and one strip of zero bytes are added."""
    order = "<"
    pixels = pixel_bytes if pixel_bytes is not None else b"\x00" * (width * height)
    all_tags = {256: ("I", [width]), 257: ("I", [height]), 258: ("H", [8]), 277: ("H", [1])}
    all_tags.update(tags)
    header_len = 16 if big else 8
    entry_len, count_len, off_code = (20, 8, "Q") if big else (12, 2, "I")
    n = len(all_tags) + 2  # + StripOffsets, StripByteCounts
    ifd_len = count_len + n * entry_len + (8 if big else 4)
    data_start = header_len if ifd_at_end else header_len + ifd_len
    blobs, extra = [], bytearray()
    strip_at = data_start
    extra += pixels
    for tag in sorted(all_tags):
        code, values = all_tags[tag]
        raw = (values.encode() + b"\x00") if code == "s" else struct.pack(order + code * len(values), *values)
        count = len(raw) if code == "s" else len(values)
        inline = 8 if big else 4
        if len(raw) <= inline:
            blobs.append((tag, _TYPES[code], count, raw.ljust(inline, b"\x00")))
        else:
            pos = data_start + len(extra)
            extra += raw + (b"\x00" if len(raw) % 2 else b"")
            blobs.append((tag, _TYPES[code], count, struct.pack(order + off_code, pos)))
    blobs.append((273, 4, 1, struct.pack(order + "I", strip_at).ljust(8 if big else 4, b"\x00")))
    blobs.append((279, 4, 1, struct.pack(order + "I", len(pixels)).ljust(8 if big else 4, b"\x00")))
    blobs.sort()
    ifd_pos = header_len + len(extra) if ifd_at_end else header_len
    if big:
        header = b"II" + struct.pack(order + "HHHQ", 43, 8, 0, ifd_pos)
        ifd = struct.pack(order + "Q", len(blobs))
        ifd += b"".join(struct.pack(order + "HHQ", t, ty, c) + v for t, ty, c, v in blobs) + b"\x00" * 8
    else:
        header = b"II" + struct.pack(order + "HI", 42, ifd_pos)
        ifd = struct.pack(order + "H", len(blobs))
        ifd += b"".join(struct.pack(order + "HHI", t, ty, c) + v for t, ty, c, v in blobs) + b"\x00" * 4
    return header + (bytes(extra) + ifd if ifd_at_end else ifd + bytes(extra))


def geokeys(keys: dict, ascii_params: str = "") -> dict:
    """GeoKeyDirectory (+ GeoAsciiParams) tags; keys: {key: int or str}."""
    directory, text = [1, 1, 0, len(keys)], ""
    for key in sorted(keys):
        value = keys[key]
        if isinstance(value, str):
            directory += [key, 34737, len(value) + 1, len(text)]
            text += value + "|"
        else:
            directory += [key, 0, 1, value]
    tags = {34735: ("H", directory)}
    if text or ascii_params:
        tags[34737] = ("s", text + ascii_params)
    return tags


# --- Shapefile / dBASE ------------------------------------------------------------------------------------------
def shp_header(shape_type: int, box) -> bytes:
    return (
        struct.pack(">i", 9994)
        + b"\x00" * 20
        + struct.pack(">i", 50)
        + struct.pack("<ii", 1000, shape_type)
        + struct.pack("<4d", *box)
        + b"\x00" * 32
    )


def dbf_header(fields) -> bytes:
    descriptors = b"".join(
        name.encode("latin-1").ljust(11, b"\x00") + b"C" + b"\x00" * 4 + bytes([10]) + b"\x00" * 15 for name in fields
    )
    hdr_len = 32 + len(descriptors) + 1
    return (
        struct.pack("<BBBBIHH", 3, 120, 1, 1, 0, hdr_len, 10 * len(fields) + 1) + b"\x00" * 20 + descriptors + b"\x0d"
    )


# --- FlatGeobuf ---------------------------------------------------------------------------------------------------
class _Builder:
    """Forward FlatBuffers writer: tables whose children are placed after them (offsets are always positive)."""

    def __init__(self):
        self.buf = bytearray(b"\x00" * 4)  # root offset, patched by finish()
        self.patches = []

    def _align(self, n=4):
        while len(self.buf) % n:
            self.buf += b"\x00"

    def table(self, fields: list) -> int:
        """fields: list of (index, kind, value); kind: 'str', 'u8', 'i32', 'u64', 'doubles', 'tables', 'table'.
        Returns the table position; children are written afterwards."""
        n = max((i for i, _, _ in fields), default=-1) + 1
        self._align(2)
        layout, size = {}, 4
        for i, kind, _ in sorted(fields):
            width = {"u8": 1, "i32": 4, "u64": 8}.get(kind, 4)
            size = (size + width - 1) // width * width
            layout[i] = (size, width)
            size += width
        vt = len(self.buf)
        self.buf += struct.pack("<HH", 4 + 2 * n, size)
        for i in range(n):
            self.buf += struct.pack("<H", layout[i][0] if i in layout else 0)
        self._align(8)
        pos = len(self.buf)
        self.buf += b"\x00" * size
        struct.pack_into("<i", self.buf, pos, pos - vt)
        for i, kind, value in fields:
            at = pos + layout[i][0]
            if kind == "u8":
                struct.pack_into("<B", self.buf, at, value)
            elif kind == "i32":
                struct.pack_into("<i", self.buf, at, value)
            elif kind == "u64":
                struct.pack_into("<Q", self.buf, at, value)
            else:
                self.patches.append((at, kind, value))
        return pos

    def _flush(self):
        while self.patches:
            at, kind, value = self.patches.pop(0)
            self._align(8)
            target = len(self.buf)
            if kind == "str":
                raw = value.encode()
                self.buf += struct.pack("<I", len(raw)) + raw + b"\x00"
            elif kind == "doubles":
                while (len(self.buf) + 4) % 8:
                    self.buf += b"\x00"
                target = len(self.buf)
                self.buf += struct.pack("<I", len(value)) + struct.pack(f"<{len(value)}d", *value)
            elif kind == "tables":
                self.buf += struct.pack("<I", len(value)) + b"\x00" * 4 * len(value)
                slots = [target + 4 + 4 * k for k in range(len(value))]
                for slot, fields in zip(slots, value):
                    child = self.table(fields)
                    struct.pack_into("<I", self.buf, slot, child - slot)
            elif kind == "table":
                target = self.table(value)
            struct.pack_into("<I", self.buf, at, target - at)

    def finish(self, root_fields) -> bytes:
        root = self.table(root_fields)
        struct.pack_into("<I", self.buf, 0, root)
        self._flush()
        return bytes(self.buf)


def flatgeobuf(columns, envelope, epsg=None, name="layer", title=None, wkt=None) -> bytes:
    fields = [(0, "str", name), (1, "doubles", list(envelope)), (2, "u8", 1), (8, "u64", 2)]
    fields.append((7, "tables", [[(0, "str", c), (1, "u8", 11)] + ([(2, "str", t)] if t else []) for c, t in columns]))
    if epsg or wkt:
        crs = [(0, "str", "EPSG"), (1, "i32", epsg)] if epsg else []
        if wkt:
            crs.append((4, "str", wkt))
        fields.append((10, "table", crs))
    if title:
        fields.append((11, "str", title))
    header = _Builder().finish(fields)
    return b"fgb\x03fgb\x00" + struct.pack("<I", len(header)) + header
