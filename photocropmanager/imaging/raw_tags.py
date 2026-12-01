"""Bounded reader for optional metadata in classic TIFF-based RAW containers."""

import struct


def read_tiff_fields(path):
    # Do not read image strips, vendor payloads, EXIF pointers, or private tags.
    with path.open("rb") as file:
        header = file.read(8)
        if len(header) != 8 or header[:2] not in (b"II", b"MM"):
            return {}
        order = "<" if header[:2] == b"II" else ">"
        magic, first = struct.unpack(order + "HI", header[2:])
        if magic not in (42, 0x55, 0x4F52, 0x5352):
            return {}
        extent = path.stat().st_size
        limit = min(extent, 64 * 1024**2)
        fields, visited = {}, set()
        pending = [first]
        while pending and len(visited) < 12:
            offset = pending.pop(0)
            if offset in visited or not 8 <= offset <= limit - 2:
                continue
            visited.add(offset)
            file.seek(offset)
            count = struct.unpack(order + "H", file.read(2))[0]
            if count > 1024 or offset + 2 + count*12 + 4 > limit:
                continue
            block = file.read(count*12 + 4)
            page, ranges = {}, {}
            for tag, kind, n, data in struct.iter_unpack(order + "HHI4s", block[:-4]):
                if tag in (271, 272, 306, 315, 33432) and kind == 2 and 1 <= n <= 256:
                    if n > 4:
                        at = struct.unpack(order + "I", data)[0]
                        if not 8 <= at <= limit - n:
                            continue
                        file.seek(at)
                        data = file.read(n)
                    value = data[:n].split(b"\0", 1)[0].decode("ascii", "replace").strip()
                    if value:
                        page[tag] = value
                elif kind in (3, 4) and n == 1 and tag in (258, 259, 262, 274, 513, 514):
                    page[tag] = struct.unpack(order + ("H" if kind == 3 else "I"), data[:2] if kind == 3 else data)[0]
                elif kind in (3, 4) and tag in (273, 279, 324, 325) and 1 <= n <= 65536:
                    ranges[tag] = (kind, n, data)
                    if n == 1:
                        page[tag] = struct.unpack(order + ("H" if kind == 3 else "I"), data[:2] if kind == 3 else data)[0]
                elif tag == 330 and kind in (4, 13) and 1 <= n <= 8:
                    if n > 1:
                        at = struct.unpack(order + "I", data)[0]
                        if not 8 <= at <= limit - 4*n:
                            continue
                        file.seek(at)
                        data = file.read(4*n)
                    pending.extend(struct.unpack(order + f"{n}I", data))
            for tag in (271, 272, 274, 306, 315, 33432):
                if tag in page:
                    fields.setdefault(tag, page[tag])
            if page.get(262) in (32803, 34892):
                # Some LibRaw decoders silently pad I/O past end-of-file. If the
                # declared CFA/linear payload is provably incomplete, fail closed.
                for a, b in ((273, 279), (324, 325)):
                    if a not in ranges or b not in ranges:
                        continue
                    columns = []
                    for kind, n, data in (ranges[a], ranges[b]):
                        size = n * (2 if kind == 3 else 4)
                        if size > 4:
                            at = struct.unpack(order + "I", data)[0]
                            if not 8 <= at <= extent - size:
                                fields["truncated_payload"] = True
                                break
                            file.seek(at)
                            data = file.read(size)
                            if len(data) != size:
                                fields["truncated_payload"] = True
                                break
                        columns.append(struct.unpack(order + str(n) + ("H" if kind == 3 else "I"), data[:size]))
                    if len(columns) == 2 and (len(columns[0]) != len(columns[1])
                                              or any(start + length > extent for start, length in zip(*columns))):
                        fields["truncated_payload"] = True
                for tag in (258, 259):
                    if tag in page:
                        fields.setdefault(tag, page[tag])
            for a, b in ((513, 514), (273, 279)):
                start, length = page.get(a, 0), page.get(b, 0)
                if a == 273 and not (page.get(259) in (6, 7) and page.get(262) in (2, 6)):
                    continue
                if 8 <= start < extent and 32 <= length <= 24 * 1024**2 and start + length <= extent:
                    file.seek(start)
                    if file.read(2) == b"\xff\xd8" and length > fields.get("jpeg", (0, 0))[1]:
                        fields["jpeg"] = (start, length)
            pending.append(struct.unpack(order + "I", block[-4:])[0])
        return fields

