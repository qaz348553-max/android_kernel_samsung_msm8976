#!/usr/bin/env python3
"""기존 boot.img(v0)의 램디스크/cmdline/dt는 그대로 두고 커널만 교체한다.
사용: repack_kernel.py 원본boot.img 새커널(Image.gz) 출력boot.img"""
import struct, sys, hashlib

def pad(b, page):
    return b + b'\0' * (-len(b) % page)

orig, kfile, out = sys.argv[1:4]
d = open(orig, 'rb').read()
assert d[:8] == b'ANDROID!'
(ksz, kaddr, rsz, raddr, ssz, saddr, taddr, page, dtsz, osver) = struct.unpack('<10I', d[8:48])
name = d[48:64]; cmdline = d[64:576]; extra = d[608:1632]

def sect(off, size):
    return d[off:off+size], off + len(pad(b'\0'*size, page))
off = page
kernel, off = sect(off, ksz)
ramdisk, off = sect(off, rsz)
second, off = sect(off, ssz)
dt, off = sect(off, dtsz)
tail = d[-16:] if d[-16:] == b'SEANDROIDENFORCE' else b''

newk = open(kfile, 'rb').read()
sha = hashlib.sha1()
for blob in (newk, ramdisk, second, dt):
    sha.update(blob); sha.update(struct.pack('<I', len(blob)))
ident = sha.digest().ljust(32, b'\0')

hdr = b'ANDROID!' + struct.pack('<10I', len(newk), kaddr, rsz, raddr, ssz, saddr, taddr, page, dtsz, osver)
hdr += name + cmdline + ident + extra
img = pad(hdr, page) + pad(newk, page) + pad(ramdisk, page) + pad(second, page) + pad(dt, page) + tail
open(out, 'wb').write(img)
print('wrote', out, len(img), 'bytes; kernel', len(newk))
