#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""TYT "Enhanced Privacy" (TYT EP): print the 49-bit voice keystream for a 128-bit key.

    python3 tyt_ep_keystream.py 736B9A9C5645288B243AD5CB8701EF8A
    python3 tyt_ep_keystream.py '736B9A9C5645288B 243AD5CB8701EF8A'     # dsd-fme's -5 form also works

The scheme, as dsd-fme implements it (src/crypt-tyt.c, tyt_ep_aes_keystream_creation, at 85266d7):

  1. The 128-bit user key, written as 32 hex digits, is the 16 bytes K[0..15] in the order written.
  2. Those 16 bytes are REVERSED: block[i] = K[15 - i]. (dsd-fme parses two 64-bit halves big-endian
     into user_key[0..15], then loads input_register[15 - i] = user_key[i]: a full 16-byte reversal,
     not a per-half or per-word swap. The first hex digit pair of the key ends up in the LAST byte.)
  3. block is encrypted ONCE with AES-128 under a fixed key, the same in every radio:
     6e028d8acaeb9bbe4272fb82645631fa. The user key is the plaintext, not the AES key. (dsd-fme calls
     aes_ofb_keystream_output(block, static_key, out, type 0 = AES-128, nblocks 1): one OFB step from
     IV = block is exactly one AES encryption of block.)
  4. The first 49 bits of the 16-byte result, most significant bit of byte 0 first, are the mask.
  5. Every voice frame's 49 AMBE+2 parameter bits are XORed with that same mask (bit i of the mask
     with ambe_d[i], the order mbelib's mbe_eccAmbe3600x2450Data produces, which is also our b49[i]).
     dsd-fme leaves two kinds of frame alone: the AMBE+2 silence vector, and frames whose bits
     24..43 are all zero.

No dependencies. The AES-128 below is a plain FIPS-197 encryptor; it checks itself against the
FIPS-197 example and against keystreams computed with dsd-fme's own AES code before printing anything.

Checked on a stock TYT MD-UV390 Plus: with key 00000000000000000000000000000001, ciphertext XOR plaintext of
every captured frame equals this mask and the descrambled audio is clear. Only that key has been checked so far,
which pins the last key byte going first; a capture with a mixed key will settle the rest of the byte order.
The firmware's copy is application/source/crypto/dmr_tyt_ep.c (tests/test_tyt_ep.c uses the same vectors).
"""
import sys

# The fixed AES-128 key (dsd-fme src/crypt-tyt.c, static_key[0..15]).
TYT_EP_STATIC_KEY = bytes.fromhex("6e028d8acaeb9bbe4272fb82645631fa")
MASK_BITS = 49

# Checks: FIPS-197 Appendix C.1, and two outputs produced by compiling dsd-fme's own crypt-aes.c
# (85266d7) and running its tyt_ep_aes_keystream_creation steps on these keys.
FIPS197_KEY = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
FIPS197_PT = bytes.fromhex("00112233445566778899aabbccddeeff")
FIPS197_CT = bytes.fromhex("69c4e0d86a7b0430d8cdb78070b4c55a")
DSDFME_VECTORS = {
    "736B9A9C5645288B243AD5CB8701EF8A": "18c0a0ed45ace2a38fb3c51717b4e6c9",   # the example key in dsd-fme's -5 help
    "00000000000000000000000000000001": "721df37d51767ba60e714e3171bb60f9",
}

_SBOX = bytes.fromhex(
    "637c777bf26b6fc53001672bfed7ab76ca82c97dfa5947f0add4a2af9ca472c0"
    "b7fd9326363ff7cc34a5e5f171d8311504c723c31896059a071280e2eb27b275"
    "09832c1a1b6e5aa0523bd6b329e32f8453d100ed20fcb15b6acbbe394a4c58cf"
    "d0efaafb434d338545f9027f503c9fa851a3408f929d38f5bcb6da2110fff3d2"
    "cd0c13ec5f974417c4a77e3d645d197360814fdc222a908846eeb814de5e0bdb"
    "e0323a0a4906245cc2d3ac629195e479e7c8376d8dd54ea96c56f4ea657aae08"
    "ba78252e1ca6b4c6e8dd741f4bbd8b8a703eb5664803f60e613557b986c11d9e"
    "e1f8981169d98e949b1e87e9ce5528df8ca1890dbfe6426841992d0fb054bb16")


def _xtime(b):
    return ((b << 1) ^ 0x1B) & 0xFF if b & 0x80 else b << 1


def aes128_encrypt(key, block):
    """One AES-128 block encryption (FIPS-197), bytes -> bytes."""
    assert len(key) == 16 and len(block) == 16
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    rcon = 1
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = [_SBOX[b] for b in t[1:] + t[:1]]
            t[0] ^= rcon
            rcon = _xtime(rcon)
        w.append([a ^ b for a, b in zip(w[i - 4], t)])
    s = [b ^ k for b, k in zip(block, sum(w[0:4], []))]          # state, column-major as in FIPS-197
    for rnd in range(1, 11):
        s = [_SBOX[b] for b in s]                                  # SubBytes
        s = [s[(c * 4 + r + 4 * r) % 16] for c in range(4) for r in range(4)]   # ShiftRows
        if rnd != 10:                                              # MixColumns
            out = []
            for c in range(4):
                a = s[c * 4:c * 4 + 4]
                x = a[0] ^ a[1] ^ a[2] ^ a[3]
                out += [a[r] ^ x ^ _xtime(a[r] ^ a[(r + 1) % 4]) for r in range(4)]
            s = out
        s = [b ^ k for b, k in zip(s, sum(w[rnd * 4:rnd * 4 + 4], []))]   # AddRoundKey
    return bytes(s)


def parse_key(text):
    """32 hex digits, spaces and a 0x prefix allowed (dsd-fme's 'XXXXXXXXXXXXXXXX YYYYYYYYYYYYYYYY' too)."""
    h = "".join(text.split()).lower()
    if h.startswith("0x"):
        h = h[2:]
    if len(h) != 32:
        raise ValueError("a TYT EP key is 32 hex digits (128 bits); got %d" % len(h))
    return bytes.fromhex(h)


def keystream_block(key16):
    """The 16-byte AES output for a key; its first 49 bits are the mask."""
    # Step 2, the byte reversal: block[i] = key[15 - i]. The key as written ("736B...EF8A") goes in
    # back to front, so 0x8A (the last pair written) is the first byte AES sees.
    reversed_block = key16[::-1]
    return aes128_encrypt(TYT_EP_STATIC_KEY, reversed_block)


def mask_bits(key16):
    """[b0..b48]: bit i is XORed with AMBE+2 parameter bit i (ambe_d[i] / our b49[i])."""
    out = keystream_block(key16)
    return [(out[i // 8] >> (7 - (i % 8))) & 1 for i in range(MASK_BITS)]


def self_test():
    assert aes128_encrypt(FIPS197_KEY, FIPS197_PT) == FIPS197_CT, "AES-128 does not match FIPS-197 C.1"
    for k, want in DSDFME_VECTORS.items():
        assert keystream_block(bytes.fromhex(k)).hex() == want, "does not match dsd-fme for key %s" % k


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__.split("\n\n")[1])
    self_test()
    key = parse_key(" ".join(argv[1:]))
    block = keystream_block(key)
    bits = mask_bits(key)
    as_int = int("".join(map(str, bits)), 2)
    print("key (as written)     %s" % key.hex().upper())
    print("AES-128 input        %s   (the key's 16 bytes reversed)" % key[::-1].hex().upper())
    print("AES-128 output       %s" % block.hex().upper())
    print("mask, 49 bits        %s" % "".join(map(str, bits)))
    print("mask, 49 bits, hex   0x%013X   (bit 0 is the most significant of the 49)" % as_int)
    print("mask as 7 bytes      %s   (first 49 bits, then 7 zero bits; dsd-fme's 56-bit form)" %
          (as_int << 7).to_bytes(7, "big").hex().upper())
    print("by AMBE+2 bit        " + " ".join("%d-%d:%s" % (i, min(i + 7, 48), "".join(map(str, bits[i:i + 8])))
                                             for i in range(0, 49, 8)))


if __name__ == "__main__":
    main(sys.argv)
