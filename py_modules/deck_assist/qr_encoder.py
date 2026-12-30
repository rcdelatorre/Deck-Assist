"""Self-contained ISO/IEC 18004 QR Code Generator (Byte mode, ECC Level M, Versions 1-6)."""

_QR_ECC_M = {
    1: (21, 16, 10, 1, []),
    2: (25, 28, 16, 1, [6, 18]),
    3: (29, 44, 26, 1, [6, 22]),
    4: (33, 64, 18, 2, [6, 26]),
    5: (37, 86, 24, 2, [6, 30]),
    6: (41, 108, 16, 4, [6, 34]),
}

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256


def _init_gf() -> None:
    x = 1
    for i in range(255):
        _GF_EXP[i] = x
        _GF_LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _GF_EXP[i] = _GF_EXP[i - 255]


_init_gf()


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_remainder(data: list, ec_len: int) -> list:
    poly = [1]
    for i in range(ec_len):
        nxt = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, factor)
        poly = nxt
    res = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = res[i]
        if coef != 0:
            for j, gcoef in enumerate(poly):
                res[i + j] ^= _gf_mul(gcoef, coef)
    return res[len(data):]


def _qr_format_bits_m(mask: int) -> int:
    data = mask & 0x7
    rem = data << 10
    gen = 0x537
    for bit in range(14, 9, -1):
        if rem & (1 << bit):
            rem ^= gen << (bit - 10)
    return ((data << 10) | rem) ^ 0x5412


def _qr_mask_cond(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _qr_penalty(grid: list, size: int) -> int:
    score = 0
    for r in range(size):
        run = 1
        row = grid[r]
        for c in range(1, size):
            if row[c] == row[c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for c in range(size):
        run = 1
        for r in range(1, size):
            if grid[r][c] == grid[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for r in range(size - 1):
        for c in range(size - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] and v == grid[r + 1][c] and v == grid[r + 1][c + 1]:
                score += 3
    p1 = (1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0)
    p2 = (0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1)
    for r in range(size):
        row = grid[r]
        for c in range(size - 10):
            seg = tuple(row[c:c + 11])
            if seg == p1 or seg == p2:
                score += 40
    for c in range(size):
        for r in range(size - 10):
            seg = tuple(grid[r + k][c] for k in range(11))
            if seg == p1 or seg == p2:
                score += 40
    dark = sum(sum(row) for row in grid)
    pct = (dark * 100.0) / (size * size)
    score += int(abs(pct - 50.0) // 5) * 10
    return score


def _encode_qr_data_codewords(raw: bytes, data_cw: int, ec_per_blk: int, num_blocks: int, version: int) -> list:
    payload = list(raw[: data_cw - 2])
    bits: list = []

    def push_bits(val: int, length: int) -> None:
        for i in range(length - 1, -1, -1):
            bits.append((val >> i) & 1)

    push_bits(0b0100, 4)
    push_bits(len(payload), 8)
    for b in payload:
        push_bits(b, 8)
    total_bits = data_cw * 8
    push_bits(0, min(4, total_bits - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)

    data_bytes = []
    for i in range(0, len(bits), 8):
        v = 0
        for j in range(8):
            v = (v << 1) | bits[i + j]
        data_bytes.append(v)
    pads = (0xEC, 0x11)
    p_idx = 0
    while len(data_bytes) < data_cw:
        data_bytes.append(pads[p_idx % 2])
        p_idx += 1

    blk_size = data_cw // num_blocks
    data_blocks = []
    ec_blocks = []
    for b in range(num_blocks):
        sl = data_bytes[b * blk_size : (b + 1) * blk_size]
        data_blocks.append(sl)
        ec_blocks.append(_rs_remainder(sl, ec_per_blk))

    final_bytes = []
    for i in range(blk_size):
        for b in range(num_blocks):
            final_bytes.append(data_blocks[b][i])
    for i in range(ec_per_blk):
        for b in range(num_blocks):
            final_bytes.append(ec_blocks[b][i])

    stream_bits = []
    for byte in final_bytes:
        for i in range(7, -1, -1):
            stream_bits.append((byte >> i) & 1)
    if version >= 2:
        stream_bits.extend([0] * 7)
    return stream_bits


def _build_qr_function_matrix(size: int, version: int, align: list):
    is_func = [[False] * size for _ in range(size)]
    base_grid = [[0] * size for _ in range(size)]

    def set_func(r: int, c: int, val: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            base_grid[r][c] = val
            is_func[r][c] = True

    def draw_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    dark = (
                        0 <= dr <= 6
                        and 0 <= dc <= 6
                        and (dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4))
                    )
                    set_func(r, c, 1 if dark else 0)

    draw_finder(0, 0)
    draw_finder(0, size - 7)
    draw_finder(size - 7, 0)

    for rc in align:
        for cc in align:
            if (rc <= 8 and cc <= 8) or (rc <= 8 and cc >= size - 8) or (rc >= size - 8 and cc <= 8):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    set_func(rc + dr, cc + dc, 1 if max(abs(dr), abs(dc)) != 1 else 0)

    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        if not is_func[6][i]:
            set_func(6, i, val)
        if not is_func[i][6]:
            set_func(i, 6, val)

    set_func(4 * version + 9, 8, 1)

    for i in range(9):
        if not is_func[8][i]:
            set_func(8, i, 0)
        if not is_func[i][8]:
            set_func(i, 8, 0)
    for i in range(8):
        if not is_func[8][size - 1 - i]:
            set_func(8, size - 1 - i, 0)
        if i < 7 and not is_func[size - 1 - i][8]:
            set_func(size - 1 - i, 8, 0)

    return base_grid, is_func


def _place_qr_data_bits(base_grid: list, is_func: list, size: int, stream_bits: list) -> list:
    data_coords = []
    bit_idx = 0
    up = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        for step in range(size):
            r = (size - 1 - step) if up else step
            for dc in range(2):
                c = col - dc
                if not is_func[r][c]:
                    base_grid[r][c] = stream_bits[bit_idx] if bit_idx < len(stream_bits) else 0
                    if bit_idx < len(stream_bits):
                        bit_idx += 1
                    data_coords.append((r, c))
        col -= 2
        up = not up
    return data_coords


def _apply_best_qr_mask(base_grid: list, data_coords: list, size: int) -> list:
    fmt_coords_1 = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    fmt_coords_2 = [
        (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8), (size - 5, 8), (size - 6, 8), (size - 7, 8),
        (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5), (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
    ]

    best_score = 10 ** 9
    best_grid = base_grid
    for mask in range(8):
        cand = [list(row) for row in base_grid]
        for r, c in data_coords:
            if _qr_mask_cond(mask, r, c):
                cand[r][c] ^= 1
        fmt = _qr_format_bits_m(mask)
        for k in range(15):
            bit = (fmt >> (14 - k)) & 1
            r1, c1 = fmt_coords_1[k]
            r2, c2 = fmt_coords_2[k]
            cand[r1][c1] = bit
            cand[r2][c2] = bit
        sc = _qr_penalty(cand, size)
        if sc < best_score:
            best_score = sc
            best_grid = cand
    return best_grid


def encode_qr_rows(text: str) -> list:
    """Encode UTF-8 text into a list of '0'/'1' strings representing QR matrix rows."""
    raw = text.encode("utf-8")
    version = 1
    while version <= 6 and len(raw) > _QR_ECC_M[version][1] - 2:
        version += 1
    if version > 6:
        version = 6
    size, data_cw, ec_per_blk, num_blocks, align = _QR_ECC_M[version]
    stream_bits = _encode_qr_data_codewords(raw, data_cw, ec_per_blk, num_blocks, version)
    base_grid, is_func = _build_qr_function_matrix(size, version, align)
    data_coords = _place_qr_data_bits(base_grid, is_func, size, stream_bits)
    best_grid = _apply_best_qr_mask(base_grid, data_coords, size)
    return ["".join("1" if cell else "0" for cell in row) for row in best_grid]
