"""Small writers for test inputs: OLE2 compound files (with mini stream), OLE2 property sets, BIFF5/BIFF8 workbook
streams. Just enough of the formats to test the extractors; not for real use."""

import struct

SECTOR = 512
MINI = 64
CUTOFF = 4096
END, FREE, FATSECT = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD


def compound_file(streams: dict) -> bytes:
    """CFB version 3 with the given top-level streams (name -> bytes); small streams go to the mini stream."""
    names = list(streams)
    mini_data, mini_fat, entries = bytearray(), [], []
    big = []
    for name in names:
        data = streams[name]
        if len(data) < CUTOFF:
            start = len(mini_data) // MINI
            blocks = max(1, -(-len(data) // MINI))
            mini_fat += [start + i + 1 for i in range(blocks - 1)] + [END]
            mini_data += data.ljust(blocks * MINI, b"\x00")
            entries.append((name, start, len(data)))
        else:
            big.append(name)
            entries.append((name, None, len(data)))
    sectors, fat = [], []

    def add_chain(data: bytes) -> int:
        n = max(1, -(-len(data) // SECTOR))
        first = len(sectors)
        for i in range(n):
            sectors.append(data[i * SECTOR : (i + 1) * SECTOR].ljust(SECTOR, b"\x00"))
            fat.append(first + i + 1 if i < n - 1 else END)
        return first

    starts = {name: add_chain(streams[name]) for name in big}
    mini_start = add_chain(bytes(mini_data)) if mini_data else END
    minifat_bytes = b"".join(struct.pack("<I", v) for v in mini_fat)
    minifat_start = add_chain(minifat_bytes.ljust(SECTOR, b"\xff")) if mini_fat else END
    n_minifat = -(-len(minifat_bytes) // SECTOR) if mini_fat else 0

    def dir_entry(name, kind, start, size, child=FREE, right=FREE):
        raw = name.encode("utf-16-le") + b"\x00\x00"
        e = raw.ljust(64, b"\x00") + struct.pack("<HBB", len(raw), kind, 1)
        e += struct.pack("<III", FREE, right, child) + b"\x00" * 36 + struct.pack("<III", start, size, 0)
        return e

    dir_entries = [dir_entry("Root Entry", 5, mini_start, len(mini_data), child=1 if entries else FREE)]
    for i, (name, start, size) in enumerate(entries):
        start = starts[name] if start is None else start
        dir_entries.append(dir_entry(name, 2, start, size, right=i + 2 if i + 1 < len(entries) else FREE))
    dir_data = b"".join(dir_entries)
    dir_data = dir_data.ljust(-(-len(dir_data) // SECTOR) * SECTOR, b"\x00")
    dir_start = add_chain(dir_data)
    n_fat = 1
    while (len(sectors) + n_fat) > n_fat * (SECTOR // 4):
        n_fat += 1
    fat_start = len(sectors)
    fat += [FATSECT] * n_fat
    fat_bytes = b"".join(struct.pack("<I", v) for v in fat).ljust(n_fat * SECTOR, b"\xff")
    sectors += [fat_bytes[i * SECTOR : (i + 1) * SECTOR] for i in range(n_fat)]
    difat = [fat_start + i for i in range(n_fat)] + [FREE] * (109 - n_fat)
    header = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 16 + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6)
    header += b"\x00" * 6 + struct.pack("<IIIIIIIII", 0, n_fat, dir_start, 0, CUTOFF, minifat_start, n_minifat, END, 0)
    header += struct.pack("<109I", *difat)
    return header + b"".join(sectors)


def filetime(year, month, day, hour=0, minute=0, second=0) -> int:
    from datetime import datetime, timezone

    delta = datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc) - datetime(
        1601, 1, 1, tzinfo=timezone.utc
    )
    return (delta.days * 86400 + delta.seconds) * 10_000_000


def property_set(props: dict, codepage: int = 1252) -> bytes:
    """Property set stream with one section; values: str (VT_LPSTR) or int (VT_FILETIME)."""
    items = [(1, struct.pack("<IH", 2, codepage) + b"\x00\x00")]
    for pid, value in props.items():
        if isinstance(value, str):
            raw = value.encode(f"cp{codepage}") + b"\x00"
            raw = struct.pack("<II", 0x1E, len(raw)) + raw
            items.append((pid, raw.ljust(-(-len(raw) // 4) * 4, b"\x00")))
        else:
            items.append((pid, struct.pack("<IQ", 0x40, value)))
    offsets, body = [], b""
    table_len = 8 + 8 * len(items)
    for pid, raw in items:
        offsets.append((pid, table_len + len(body)))
        body += raw
    section = struct.pack("<II", table_len + len(body), len(items))
    section += b"".join(struct.pack("<II", pid, off) for pid, off in offsets) + body
    fmtid = bytes.fromhex("e0859ff2f94f6810ab9108002b27b3d9")
    header = struct.pack("<HHI", 0xFFFE, 0, 0x00020006) + b"\x00" * 16 + struct.pack("<I", 1) + fmtid
    return header + struct.pack("<I", 48) + section


# --- BIFF -------------------------------------------------------------------------------------------------------
def record(rtype: int, data: bytes = b"") -> bytes:
    return struct.pack("<HH", rtype, len(data)) + data


def xl_string(text: str, len_size: int = 2) -> bytes:
    """BIFF8 XLUnicodeString (compressed if latin-1, else UTF-16)."""
    try:
        raw, flags = text.encode("latin-1"), 0
    except UnicodeEncodeError:
        raw, flags = text.encode("utf-16-le"), 1
    return (struct.pack("<B", len(text)) if len_size == 1 else struct.pack("<H", len(text))) + bytes([flags]) + raw


def sst_records(strings, split_at: int = 0) -> bytes:
    """SST record; with split_at, a CONTINUE starts `split_at` bytes into the string data (inside a string: the
    CONTINUE begins with the flags byte of the rest of that string)."""
    parts = [xl_string(s) for s in strings]
    data = struct.pack("<II", len(strings), len(strings)) + b"".join(parts)
    if not split_at:
        return record(0x00FC, data)
    cut = 8 + split_at
    rest = data[cut:]
    # find the string the cut falls into, to add its flags byte at the start of the CONTINUE
    pos = 8
    for s, part in zip(strings, parts):
        if pos + 3 <= cut < pos + len(part):
            rest = bytes([part[2]]) + rest
            break
        pos += len(part)
    return record(0x00FC, data[:cut]) + record(0x003C, rest)


def workbook_biff8(sheets: dict, strings, split_at: int = 0) -> bytes:
    """Workbook stream: sheets = {name: [(row, col, value)]}; str values become LABELSST (if in `strings`) or
    LABEL, float values NUMBER, ('formula', text) a FORMULA with STRING result."""
    bof_globals = record(0x0809, struct.pack("<HHHHII", 0x0600, 0x0005, 0, 0, 0, 0))
    sheet_streams = []
    for cells in sheets.values():
        body = record(0x0809, struct.pack("<HHHHII", 0x0600, 0x0010, 0, 0, 0, 0))
        for row, col, value in cells:
            if isinstance(value, tuple):
                body += record(0x0006, struct.pack("<HHH", row, col, 0) + b"\x00" * 6 + b"\xff\xff" + b"\x00" * 6)
                body += record(0x0207, xl_string(value[1]))
            elif isinstance(value, str) and value in strings:
                body += record(0x00FD, struct.pack("<HHHI", row, col, 0, strings.index(value)))
            elif isinstance(value, str):
                body += record(0x0204, struct.pack("<HHH", row, col, 0) + xl_string(value))
            else:
                body += record(0x0203, struct.pack("<HHHd", row, col, 0, float(value)))
        sheet_streams.append(body + record(0x000A))
    names = list(sheets)

    def globals_with(positions):
        out = bof_globals + record(0x0042, struct.pack("<H", 1200))
        for name, pos in zip(names, positions):
            out += record(0x0085, struct.pack("<IBB", pos, 0, 0) + xl_string(name, 1))
        return out + sst_records(strings, split_at) + record(0x000A)

    size = len(globals_with([0] * len(names)))
    positions = []
    for body in sheet_streams:
        positions.append(size)
        size += len(body)
    return globals_with(positions) + b"".join(sheet_streams)


def workbook_biff5(sheets: dict) -> bytes:
    """BIFF5 (Excel 5.0/95) workbook stream with LABEL (cp1252) and NUMBER cells."""
    bof = record(0x0809, struct.pack("<HHHH", 0x0500, 0x0005, 0, 0))
    bodies = []
    for cells in sheets.values():
        body = record(0x0809, struct.pack("<HHHH", 0x0500, 0x0010, 0, 0))
        for row, col, value in cells:
            if isinstance(value, str):
                raw = value.encode("cp1252")
                body += record(0x0204, struct.pack("<HHHH", row, col, 0, len(raw)) + raw)
            else:
                body += record(0x0203, struct.pack("<HHHd", row, col, 0, float(value)))
        bodies.append(body + record(0x000A))

    def globals_with(positions):
        out = bof + record(0x0042, struct.pack("<H", 1252))
        for name, pos in zip(sheets, positions):
            raw = name.encode("cp1252")
            out += record(0x0085, struct.pack("<IBBB", pos, 0, 0, len(raw)) + raw)
        return out + record(0x000A)

    size = len(globals_with([0] * len(sheets)))
    positions = []
    for body in bodies:
        positions.append(size)
        size += len(body)
    return globals_with(positions) + b"".join(bodies)
