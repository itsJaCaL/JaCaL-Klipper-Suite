"""Ed25519 signatures (RFC 8032) in plain Python, with the names Moonraker expects from libnacl.sign.

Moonraker signs its login tokens with this. Only for people who switch logins on: slow, but once per login.
Plain Python takes a different time for different keys, so do not use it where a stranger can time it."""
import hashlib
import hmac
import os

P = 2 ** 255 - 19
L = 2 ** 252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, P - 2, P) % P
I = pow(2, (P - 1) // 4, P)


def _add(a, b):
    p, q = (a[1] - a[0]) * (b[1] - b[0]) % P, (a[1] + a[0]) * (b[1] + b[0]) % P
    r, s = 2 * a[3] * b[3] * D % P, 2 * a[2] * b[2] % P
    e, f, g, h = q - p, s - r, s + r, q + p
    return e * f % P, g * h % P, f * g % P, e * h % P


def _mul(n, a):
    out = (0, 1, 1, 0)
    while n:
        if n & 1:
            out = _add(out, a)
        a = _add(a, a)
        n >>= 1
    return out


def _x(y, sign):
    if y >= P:
        return None
    xx = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    x = pow(xx, (P + 3) // 8, P)
    if (x * x - xx) % P:
        x = x * I % P
    if (x * x - xx) % P or (x == 0 and sign):
        return None
    return P - x if x & 1 != sign else x


BY = 4 * pow(5, P - 2, P) % P
BX = _x(BY, 0)
B = (BX, BY, 1, BX * BY % P)


def _pack(a):
    z = pow(a[2], P - 2, P)
    return (a[1] * z % P | (a[0] * z % P & 1) << 255).to_bytes(32, 'little')


def _unpack(b):
    n = int.from_bytes(b, 'little')
    y, sign = n & (1 << 255) - 1, n >> 255
    x = _x(y, sign)
    return None if x is None else (x, y, 1, x * y % P)


def _hash(*parts):
    return int.from_bytes(hashlib.sha512(b''.join(parts)).digest(), 'little') % L


class Signer:
    def __init__(self, seed=None):
        self.seed = os.urandom(32) if seed is None else bytes(seed)
        if len(self.seed) != 32:
            raise ValueError('the seed has to be 32 bytes')
        h = hashlib.sha512(self.seed).digest()
        self._a = int.from_bytes(h[:32], 'little') & (1 << 254) - 8 | 1 << 254
        self._prefix = h[32:]
        self.vk = _pack(_mul(self._a, B))
        self.sk = self.seed + self.vk

    def hex_seed(self):
        return self.seed.hex().encode()

    def hex_vk(self):
        return self.vk.hex().encode()

    def signature(self, msg):
        r = _hash(self._prefix, msg)
        rs = _pack(_mul(r, B))
        return rs + ((r + _hash(rs, self.vk, msg) * self._a) % L).to_bytes(32, 'little')

    def sign(self, msg):
        return self.signature(msg) + msg


class Verifier:
    def __init__(self, vk_hex):
        self.vk = bytes.fromhex(vk_hex.decode() if isinstance(vk_hex, bytes) else vk_hex)
        if len(self.vk) != 32:
            raise ValueError('the key has to be 32 bytes')

    def hex_vk(self):
        return self.vk.hex().encode()

    def verify(self, smsg):
        """The message, or ValueError when the signature is not right."""
        rs, sb, msg = smsg[:32], smsg[32:64], smsg[64:]
        a, s = _unpack(self.vk), int.from_bytes(sb, 'little')
        if len(sb) == 32 and a and s < L:
            minus = (P - a[0], a[1], 1, P - a[3])
            if hmac.compare_digest(_pack(_add(_mul(s, B), _mul(_hash(rs, self.vk, msg), minus))), rs):
                return msg
        raise ValueError('Failed to validate message')
