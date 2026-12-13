"""Minimal pure-Python BIFF8 (.xls) reader: CFB container + SST/LABELSST/NUMBER/RK/MULRK/LABEL."""
import struct, sys, json

def cfb_stream(data, want=("Workbook", "Book")):
    ssz = 1 << struct.unpack_from("<H", data, 30)[0]
    mssz = 1 << struct.unpack_from("<H", data, 32)[0]
    ndifat_in_hdr = 109
    first_dir = struct.unpack_from("<I", data, 48)[0]
    mini_cut = struct.unpack_from("<I", data, 56)[0]
    first_mfat = struct.unpack_from("<I", data, 60)[0]
    first_difat = struct.unpack_from("<I", data, 68)[0]
    n_difat = struct.unpack_from("<I", data, 72)[0]
    sec = lambda i: data[512 + i * ssz: 512 + (i + 1) * ssz]
    difat = list(struct.unpack_from("<109I", data, 76))
    d = first_difat
    for _ in range(n_difat):
        s = sec(d); n = ssz // 4
        vals = struct.unpack("<%dI" % n, s)
        difat += vals[:-1]; d = vals[-1]
    fat = []
    for f in difat:
        if f >= 0xFFFFFFFA: continue
        fat += struct.unpack("<%dI" % (ssz // 4), sec(f))
    def chain(start):
        out = []; i = start
        while i < 0xFFFFFFFA and len(out) < len(fat):
            out.append(i); i = fat[i]
        return out
    dirdata = b"".join(sec(i) for i in chain(first_dir))
    entries = []
    for k in range(len(dirdata) // 128):
        e = dirdata[k * 128:(k + 1) * 128]
        nl = struct.unpack_from("<H", e, 64)[0]
        name = e[:max(nl - 2, 0)].decode("utf-16-le")
        start, size = struct.unpack_from("<II", e, 116)
        entries.append((name, e[66], start, size))
    root = entries[0]
    for name, typ, start, size in entries:
        if name in want:
            if size >= mini_cut:
                return b"".join(sec(i) for i in chain(start))[:size]
            mstream = b"".join(sec(i) for i in chain(root[2]))
            mfat = []
            for f in chain(first_mfat):
                mfat += struct.unpack("<%dI" % (ssz // 4), sec(f))
            out = []; i = start
            while i < 0xFFFFFFFA:
                out.append(mstream[i * mssz:(i + 1) * mssz]); i = mfat[i]
            return b"".join(out)[:size]
    raise ValueError("no workbook stream")

def records(wb):
    p = 0
    while p + 4 <= len(wb):
        rid, ln = struct.unpack_from("<HH", wb, p)
        yield rid, wb[p + 4:p + 4 + ln], p
        p += 4 + ln

def rk(v):
    if v & 2: n = float(v >> 2 if not (v >> 31) else (v >> 2) - (1 << 30))
    else: n = struct.unpack("<d", struct.pack("<Q", (v & 0xFFFFFFFC) << 32))[0]
    return n / 100 if v & 1 else n

def read(path, cp="cp1251"):
    wb = cfb_stream(open(path, "rb").read())
    recs = list(records(wb))
    # SST with CONTINUE handling
    sst = []; sheets = []
    for idx, (rid, body, pos) in enumerate(recs):
        if rid == 0x0085:
            off = struct.unpack_from("<I", body, 0)[0]
            nm_len, flags = body[6], body[7]
            raw = body[8:8 + (nm_len * 2 if flags & 1 else nm_len)]
            sheets.append((raw.decode("utf-16-le") if flags & 1 else raw.decode(cp), off))
        if rid == 0x00FC:
            chunks = [body]; j = idx + 1
            while recs[j][0] == 0x003C: chunks.append(recs[j][1]); j += 1
            sst = parse_sst(chunks)
    out = {}
    for name, off in sheets:
        cells = {}
        p = off
        for rid, body, pos in records(wb[off:]):
            if rid == 0x00FD:
                r, c, x, i = struct.unpack_from("<HHHI", body); cells[(r, c)] = sst[i]
            elif rid == 0x0203:
                r, c, x, v = struct.unpack_from("<HHHd", body); cells[(r, c)] = v
            elif rid == 0x027E:
                r, c, x, v = struct.unpack_from("<HHHI", body); cells[(r, c)] = rk(v)
            elif rid == 0x00BD:
                r, c1 = struct.unpack_from("<HH", body); n = (len(body) - 6) // 6
                for k in range(n):
                    v = struct.unpack_from("<I", body, 4 + k * 6 + 2)[0]; cells[(r, c1 + k)] = rk(v)
            elif rid == 0x0204:
                r, c, x, l = struct.unpack_from("<HHHH", body); fl = body[8]
                cells[(r, c)] = body[9:9 + l * 2].decode("utf-16-le") if fl & 1 else body[9:9 + l].decode(cp)
            elif rid == 0x000A:
                break
        out[name] = cells
    return out

def parse_sst(chunks):
    total, uniq = struct.unpack_from("<II", chunks[0])
    ci = 0; buf = chunks[0]; p = 8; res = []
    def need():
        nonlocal ci, buf, p
        if p >= len(buf): ci += 1; buf = chunks[ci]; p = 0
    for _ in range(uniq):
        need()
        n = struct.unpack_from("<H", buf, p)[0]; fl = buf[p + 2]; p += 3
        rt = ext = 0
        if fl & 8: rt = struct.unpack_from("<H", buf, p)[0]; p += 2
        if fl & 4: ext = struct.unpack_from("<I", buf, p)[0]; p += 4
        s = []; left = n; wide = fl & 1
        while left:
            if p >= len(buf):
                ci += 1; buf = chunks[ci]; wide = buf[0] & 1; p = 1
            avail = (len(buf) - p) // (2 if wide else 1); take = min(avail, left)
            if wide: s.append(buf[p:p + take * 2].decode("utf-16-le")); p += take * 2
            else: s.append(buf[p:p + take].decode("latin-1")); p += take
            left -= take
        skip = rt * 4 + ext
        while skip:
            if p >= len(buf): ci += 1; buf = chunks[ci]; p = 0
            t = min(skip, len(buf) - p); p += t; skip -= t
        res.append("".join(s))
    return res

if __name__ == "__main__":
    data = read(sys.argv[1])
    out = {}
    for name, cells in data.items():
        rows = {}
        for (r, c), v in cells.items(): rows.setdefault(r, {})[c] = v
        out[name] = [[rows[r].get(c, "") for c in range(max(rows[r]) + 1)] for r in sorted(rows)]
    json.dump(out, sys.stdout, ensure_ascii=False)
