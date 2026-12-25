#!/usr/bin/env python3
"""boot.img 안의 QCDT(dt) 영역에서 GPU 최대 클럭을 바꾼다 (제자리 수정, 크기 변화 없음).
사용: patch_gpu_dt.py 입력boot.img 출력boot.img [새클럭Hz, 기본 720000000] [--volt]

바꾸는 곳 (DTB마다 3곳):
  1) qcom,gcc-gfx / qcom,gfxfreq-corner 의 600000000 (corner 9)
  2) gpu-speed-config@0 / gpu-pwrlevel@0 의 600000000   (speed-bin 0, 3)
  3) gpu-speed-config@1 / gpu-pwrlevel@0 의 621330000   (speed-bin 2)
새 클럭은 커널 clock-gcc-8976.c 의 ftbl_gfx3d_clk_src 에 있어야 한다.
"""
import struct, re, sys, hashlib

args = [a for a in sys.argv[1:] if not a.startswith("--")]
VOLT = "--volt" in sys.argv
src, dst = args[0], args[1]
NEW = int(args[2]) if len(args) > 2 else 720000000

d = bytearray(open(src, "rb").read())
assert d[:8] == b"ANDROID!", "not a boot.img"
ks, ka, rs, ra, ss, sa, ta, ps, dts = struct.unpack("<9I", d[8:44])
up = lambda x: ((x + ps - 1) // ps) * ps
off = ps + up(ks) + up(rs) + up(ss)
assert d[off:off + 4] == b"QCDT", "QCDT not found"
dt = bytes(d[off:off + dts])

def put(pos, old, label, new=None):
    new = NEW if new is None else new
    cur = struct.unpack(">I", d[pos:pos + 4])[0]
    assert cur == old, "%s: expected %d, found %d" % (label, old, cur)
    d[pos:pos + 4] = struct.pack(">I", new)

# --volt: GPU 최고 corner(9) 전압 올리기 (gpu-oc-t713.patch 의 전압 부분과 같은 값)
#   pm8004_s5 최대 1165000 -> 1225000 uV
#   CPR ceiling[9] 1165000 -> 1225000, floor[9] 945000 -> 1000000
#   init-voltage-adjustment[9] +50000 -> +120000 (퓨즈 버전 2개 모두)
#   target-quotients corner 9 를 720/600 비율(약 1.2배)로 (퓨즈 버전 2개 모두)
Q9_V0_OLD = [1326, 1256, 1455, 1367, 808, 852, 628, 682]
Q9_V0_NEW = [1591, 1507, 1746, 1640, 970, 1022, 754, 818]
Q9_V1_OLD = [1301, 1234, 1430, 1345, 792, 834, 616, 668]
Q9_V1_NEW = [1561, 1481, 1716, 1614, 950, 1001, 739, 802]
GFX_EDITS = {
    "qcom,cpr-voltage-ceiling": [(8, 1165000, 1225000)],
    "qcom,cpr-voltage-floor": [(8, 945000, 1000000)],
    "qcom,cpr-init-voltage-adjustment": [(8, 50000, 120000), (17, 50000, 120000)],
    "qcom,cpr-target-quotients":
        [(64 + k, Q9_V0_OLD[k], Q9_V0_NEW[k]) for k in range(8)] +
        [(136 + k, Q9_V1_OLD[k], Q9_V1_NEW[k]) for k in range(8)],
}

# 720MHz 초과: 최고 corner 전압을 1.225V로 고정 (상한은 올리지 않음)
if NEW > 720000000:
    GFX_EDITS["qcom,cpr-voltage-floor"] = [(8, 945000, 1225000)]

# 800MHz + --volt: 최고 corner 만 1.250V (720/733 은 그대로 1.225V)
if VOLT and NEW >= 800000000:
    GFX_EDITS["qcom,cpr-voltage-ceiling"] = [(8, 1165000, 1250000)]
    GFX_EDITS["qcom,cpr-voltage-floor"] = [(8, 945000, 1250000)]
    GFX_EDITS["qcom,cpr-init-voltage-adjustment"] = [(8, 50000, 145000), (17, 50000, 145000)]
S5_MAX = 1250000 if NEW >= 800000000 else 1225000

def patch_dtb(b, base):
    offs, offstr = struct.unpack(">II", b[8:16])
    szstr = struct.unpack(">I", b[32:36])[0]
    strs = b[offstr:offstr + szstr]
    p, path, hits = offs, [], set()
    while True:
        tag = struct.unpack(">I", b[p:p + 4])[0]
        p += 4
        if tag == 1:                       # BEGIN_NODE
            e = b.index(b"\0", p)
            path.append(b[p:e].decode())
            p = (e + 4) & ~3
        elif tag == 2:                     # END_NODE
            path.pop()
        elif tag == 3:                     # PROP
            ln, no = struct.unpack(">II", b[p:p + 8])
            p += 8
            nm = strs[no:strs.index(b"\0", no)].decode()
            vp = p
            p = (p + ln + 3) & ~3
            full = "/".join(path)
            at = lambda x: off + base + x
            if nm == "qcom,gfxfreq-corner" and "qcom,gcc-gfx" in full:
                # 마지막 <freq corner> 쌍이 최고 클럭
                put(at(vp + ln - 8), 600000000, "gfxfreq-corner")
                hits.add("corner")
            elif VOLT and nm == "regulator-max-microvolt" and full.endswith("qpnp-regulator@2000") \
                    and "pm8004@5" in full:
                put(at(vp), 1165000, "pm8004_s5 max", S5_MAX)
                hits.add("s5max")
            elif VOLT and full.endswith("regulator@98000") and nm in GFX_EDITS:
                for idx, old, new in GFX_EDITS[nm]:
                    assert idx * 4 < ln, "%s too short" % nm
                    put(at(vp + idx * 4), old, "%s[%d]" % (nm, idx), new)
                hits.add(nm)
            elif nm == "qcom,gpu-freq" and full.endswith("qcom,gpu-pwrlevel@0"):
                if "gpu-speed-config@0" in full:
                    put(at(vp), 600000000, "speed-config@0")
                    hits.add("cfg0")
                elif "gpu-speed-config@1" in full:
                    put(at(vp), 621330000, "speed-config@1")
                    hits.add("cfg1")
        elif tag == 4:                     # NOP
            pass
        else:                              # END(9) 또는 이상값
            break
    return hits

idx = [m.start() for m in re.finditer(b"\xd0\x0d\xfe\xed", dt)]
assert idx, "no DTB found"
for i in idx:
    tot = struct.unpack(">I", dt[i + 4:i + 8])[0]
    hits = patch_dtb(dt[i:i + tot], i)
    print("DTB @%d patched: %s" % (i, sorted(hits)))
    want = {"corner", "cfg0", "cfg1"}
    if VOLT:
        want |= {"s5max"} | set(GFX_EDITS)
    assert hits == want, "missing: %s" % sorted(want - hits)

# 헤더의 SHA-1 id 다시 계산 (repack_kernel.py 와 같은 방식)
def sect(o, n):
    return bytes(d[o:o + n]), o + up(n)
o = ps
kernel, o = sect(o, ks)
ramdisk, o = sect(o, rs)
second, o = sect(o, ss)
dtb, o = sect(o, dts)
sha = hashlib.sha1()
for blob in (kernel, ramdisk, second, dtb):
    sha.update(blob)
    sha.update(struct.pack("<I", len(blob)))
d[576:608] = sha.digest().ljust(32, b"\0")

open(dst, "wb").write(d)
print("wrote", dst, "GPU max =", NEW, "| voltage boost =", VOLT)
