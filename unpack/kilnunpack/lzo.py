"""Pure-Python LZO1X decompressor (the bitstream squashfs and U-Boot use).

Follows the format description in the Linux kernel's
Documentation/staging/lzo.rst. Slow but dependency-free.
"""


class LzoError(Exception):
    pass


def _extlen(src, ip, base):
    """Length with zero-byte extension: base + 255*zeros + next non-zero byte."""
    n = len(src)
    zeros = 0
    while ip < n and src[ip] == 0:
        zeros += 1
        ip += 1
    if ip >= n:
        raise LzoError("input overrun in length")
    return base + zeros * 255 + src[ip], ip + 1


def _copy_match(out, dist, length):
    start = len(out) - dist
    if start < 0:
        raise LzoError("lookbehind overrun")
    if length <= dist:
        out += out[start:start + length]
    else:
        chunk = out[start:]
        reps = length // dist + 1
        out += (chunk * reps)[:length]


def decompress(src, max_out=1 << 30):
    src = bytes(src)
    n = len(src)
    out = bytearray()
    ip = 0
    state = 0
    if n == 0:
        raise LzoError("empty input")
    first = src[0]
    if first > 17:
        t = first - 17
        ip = 1
        if ip + t > n:
            raise LzoError("input overrun")
        out += src[ip:ip + t]
        ip += t
        state = 4 if t >= 4 else t
    elif first == 17:
        raise LzoError("LZO-RLE bitstream not supported")
    while True:
        if ip >= n:
            raise LzoError("input overrun (no end marker)")
        inst = src[ip]
        ip += 1
        if inst < 16:
            if state == 0:
                # long literal run
                if inst == 0:
                    length, ip = _extlen(src, ip, 18)
                else:
                    length = inst + 3
                if ip + length > n:
                    raise LzoError("input overrun in literals")
                out += src[ip:ip + length]
                ip += length
                state = 4
                if len(out) > max_out:
                    raise LzoError("output too large")
                continue
            if ip >= n:
                raise LzoError("input overrun")
            h = src[ip]
            ip += 1
            d = (inst >> 2) & 3
            s = inst & 3
            if state < 4:
                dist = (h << 2) + d + 1
                length = 2
            else:
                dist = (h << 2) + d + 2049
                length = 3
        elif inst < 32:
            hbit = (inst >> 3) & 1
            length = inst & 7
            if length == 0:
                length, ip = _extlen(src, ip, 7 + 2)
            else:
                length += 2
            if ip + 2 > n:
                raise LzoError("input overrun")
            v = src[ip] | (src[ip + 1] << 8)
            ip += 2
            s = v & 3
            dist = 16384 + (hbit << 14) + (v >> 2)
            if dist == 16384:
                break  # end of stream
        elif inst < 64:
            length = inst & 31
            if length == 0:
                length, ip = _extlen(src, ip, 31 + 2)
            else:
                length += 2
            if ip + 2 > n:
                raise LzoError("input overrun")
            v = src[ip] | (src[ip + 1] << 8)
            ip += 2
            s = v & 3
            dist = (v >> 2) + 1
        else:
            if ip >= n:
                raise LzoError("input overrun")
            h = src[ip]
            ip += 1
            s = inst & 3
            d = (inst >> 2) & 7
            dist = (h << 3) + d + 1
            if inst < 128:
                length = 3 + ((inst >> 5) & 1)
            else:
                length = 5 + ((inst >> 5) & 3)
        _copy_match(out, dist, length)
        if s:
            if ip + s > n:
                raise LzoError("input overrun in trailing literals")
            out += src[ip:ip + s]
            ip += s
        state = s
        if len(out) > max_out:
            raise LzoError("output too large")
    return bytes(out)
