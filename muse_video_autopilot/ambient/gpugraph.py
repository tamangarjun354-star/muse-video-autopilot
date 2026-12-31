"""GPU render (OpenCL) for the Arjun Ambient Video Maker.

The CPU filter chain after the footage (hand-held camera, breathing light, lens glow, grain, fade, colour look
LUT, black layer, darker edges, effects, logos) is done in ONE OpenCL kernel on the graphics card, per pixel,
with the same maths as the ffmpeg filters it replaces.  The engine records every step it would add (a "spec")
and only when every step is known here does it swap the CPU filters for this one GPU pass - anything unknown
-> the normal CPU chain (nothing breaks).

Only ffmpeg's own filters are used: hwupload -> program_opencl -> hwdownload.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import struct
import subprocess
from pathlib import Path
from typing import Optional

KERNEL_VERSION = "g2"


# ------------------------------------------------------------------ ffmpeg expression -> OpenCL C
_NUM = re.compile(r"(?<![\w.])(\d+\.\d*|\.\d+|\d+)(?![\w.])")


def cl_expr(e: str) -> str:
    """ffmpeg expression (the few functions our own filters use) -> OpenCL float expression."""
    s = str(e).strip().strip("'")
    if re.search(r"[^\w\s.+\-*/(),]", s):
        raise ValueError("expression has unknown characters: " + s[:60])
    for name in re.findall(r"[A-Za-z_]\w*", s):
        if name not in ("sin", "cos", "pow", "exp", "min", "max", "PI", "t", "in", "sqrt", "abs"):
            raise ValueError("expression uses " + name)
    s = re.sub(r"\bPI\b", "M_PI_F", s)
    s = re.sub(r"\bt\b", "T_", s)
    s = re.sub(r"\bin\b", "N_", s)
    s = re.sub(r"\bmin\b", "fmin", s)
    s = re.sub(r"\bmax\b", "fmax", s)
    s = re.sub(r"\babs\b", "fabs", s)
    s = _NUM.sub(lambda m: (m.group(1) + ("" if "." in m.group(1) else ".0") + "f"), s)
    # "1--0.04f" (gamma 1 - (-0.04)) reads as a decrement in C and does not compile ("expression is not assignable"):
    # every 'towards night' video then went to the CPU.  -> "1+ 0.04f"; "+-" -> "- " the same way.
    while "--" in s or "+-" in s:
        s = s.replace("--", "+ ").replace("+-", "- ")
    return s


# ------------------------------------------------------------------ .cube -> 16-bit picture the kernel reads
def cube_to_png(ffmpeg: str, cube: str, out_dir: Path) -> tuple[str, int]:
    """A .cube LUT as a (N*N) x N RGBA 16-bit PNG: x = r + g*N, y = b.  Cached."""
    st = os.stat(cube)
    key = hashlib.sha1(f"{os.path.abspath(cube)}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:16]
    out_dir.mkdir(parents=True, exist_ok=True)
    n, vals, dmin, dmax = 0, [], (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
    with open(cube, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            ln = line.strip()
            if not ln or ln.startswith("#") or ln.startswith("TITLE"):
                continue
            if ln.startswith("LUT_3D_SIZE"):
                n = int(ln.split()[1])
                continue
            if ln.startswith("DOMAIN_MIN"):
                dmin = tuple(float(x) for x in ln.split()[1:4])
                continue
            if ln.startswith("DOMAIN_MAX"):
                dmax = tuple(float(x) for x in ln.split()[1:4])
                continue
            if ln.startswith("LUT_1D") or ln[0].isalpha():
                raise ValueError("unsupported cube line: " + ln[:40])
            p = ln.split()
            if len(p) >= 3:
                vals.append((float(p[0]), float(p[1]), float(p[2])))
    if n < 2 or len(vals) != n ** 3:
        raise ValueError("bad cube")
    if dmin != (0.0, 0.0, 0.0) or dmax != (1.0, 1.0, 1.0):
        raise ValueError("cube domain is not 0..1")
    out = out_dir / f"lut_{key}_{n}.png"
    if out.exists() and out.stat().st_size > 100:
        return str(out), n
    W, H = n * n, n
    buf = bytearray(W * H * 8)
    for b in range(n):
        for g in range(n):
            for r in range(n):
                v = vals[r + g * n + b * n * n]
                o = ((b * W) + (r + g * n)) * 8
                struct.pack_into("<HHHH", buf, o, *(max(0, min(65535, int(round(c * 65535)))) for c in v), 65535)
    tmp = out.with_suffix(".tmp.png")
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000
    p = subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba64le",
                        "-s", f"{W}x{H}", "-i", "-", "-frames:v", "1", "-pix_fmt", "rgba64be", str(tmp)],
                       input=bytes(buf), capture_output=True, timeout=60, **kw)
    if p.returncode != 0 or not tmp.exists():
        raise RuntimeError("lut picture failed: " + (p.stderr or b"").decode("utf-8", "replace")[-200:])
    os.replace(tmp, out)
    return str(out), n


def png_size(path: str) -> tuple[int, int]:
    with open(path, "rb") as fh:
        head = fh.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a png")
    return struct.unpack(">II", head[16:24])


def eval_pos(expr: str, W: int, H: int, w: int, h: int) -> int:
    """overlay x / y expression (our own: numbers, W H w h, + - * /) -> the pixel overlay uses (even, like yuv420)."""
    s = str(expr).strip().strip("'")
    if re.search(r"[^\w\s.+\-*/()]", s):
        raise ValueError("position expression: " + s)
    for name in re.findall(r"[A-Za-z_]\w*", s):
        if name not in ("W", "H", "w", "h", "main_w", "main_h", "overlay_w", "overlay_h"):
            raise ValueError("position uses " + name)
    v = eval(s, {"__builtins__": {}}, {"W": W, "H": H, "w": w, "h": h, "main_w": W, "main_h": H,
                                       "overlay_w": w, "overlay_h": h})
    return int(v) & ~1


# ------------------------------------------------------------------ kernel
_HEAD = r"""
__constant sampler_t S_LIN = CLK_NORMALIZED_COORDS_FALSE | CLK_ADDRESS_CLAMP_TO_EDGE | CLK_FILTER_LINEAR;
__constant sampler_t S_NRM = CLK_NORMALIZED_COORDS_TRUE  | CLK_ADDRESS_CLAMP_TO_EDGE | CLK_FILTER_LINEAR;
__constant sampler_t S_NEA = CLK_NORMALIZED_COORDS_FALSE | CLK_ADDRESS_CLAMP_TO_EDGE | CLK_FILTER_NEAREST;

inline uint hsh(uint x) { x ^= x >> 16; x *= 0x7feb352dU; x ^= x >> 15; x *= 0x846ca68bU; x ^= x >> 16; return x; }
inline float u01(uint h) { return (float)(h >> 8) * (1.0f / 16777216.0f); }
inline float gss(uint s) {
    float a = fmax(u01(hsh(s)), 1e-7f);
    float b = u01(hsh(s ^ 0x9e3779b9U));
    return sqrt(-2.0f * log(a)) * cos(6.2831853f * b);
}
/* BT.601 limited range, like ffmpeg's default yuv420p <-> rgb (values 0..255) */
inline float3 to_yuv(float3 c) {
    float3 o;
    o.x = 16.0f  + ( 65.481f * c.x + 128.553f * c.y +  24.966f * c.z) / 255.0f;
    o.y = 128.0f + (-37.797f * c.x -  74.203f * c.y + 112.000f * c.z) / 255.0f;
    o.z = 128.0f + (112.000f * c.x -  93.786f * c.y -  18.214f * c.z) / 255.0f;
    return o;
}
inline float3 to_rgb(float3 y) {
    float a = 1.164383f * (y.x - 16.0f);
    float3 o;
    o.x = a + 1.596027f * (y.z - 128.0f);
    o.y = a - 0.391762f * (y.y - 128.0f) - 0.812968f * (y.z - 128.0f);
    o.z = a + 2.017232f * (y.y - 128.0f);
    return clamp(o, 0.0f, 255.0f);
}
inline float eqg(float v, float g) {             /* vf_eq create_lut (contrast 1, brightness 0, weight 1) */
    float x = v / 255.0f;
    if (x <= 0.0f) return 0.0f;
    x = pow(x, 1.0f / g);
    return x >= 1.0f ? 255.0f : 256.0f * x;
}
inline float3 lut_tet(read_only image2d_t L, float3 c, int n) {   /* vf_lut3d interp_tetrahedral, c 0..1 */
    float s = (float)(n - 1);
    float3 p = clamp(c, 0.0f, 1.0f) * s;
    int3 i0 = convert_int3(floor(p));
    i0 = min(i0, (int3)(n - 2));
    float3 d = p - convert_float3(i0);
    int3 i1 = i0 + (int3)(1);
#define LT(r, g, b) read_imagef(L, S_NEA, (int2)((r) + (g) * n, (b))).xyz
    float3 c000 = LT(i0.x, i0.y, i0.z), c111 = LT(i1.x, i1.y, i1.z), o;
    if (d.x > d.y) {
        if (d.y > d.z) {
            float3 c100 = LT(i1.x, i0.y, i0.z), c110 = LT(i1.x, i1.y, i0.z);
            o = (1 - d.x) * c000 + (d.x - d.y) * c100 + (d.y - d.z) * c110 + d.z * c111;
        } else if (d.x > d.z) {
            float3 c100 = LT(i1.x, i0.y, i0.z), c101 = LT(i1.x, i0.y, i1.z);
            o = (1 - d.x) * c000 + (d.x - d.z) * c100 + (d.z - d.y) * c101 + d.y * c111;
        } else {
            float3 c001 = LT(i0.x, i0.y, i1.z), c101 = LT(i1.x, i0.y, i1.z);
            o = (1 - d.z) * c000 + (d.z - d.x) * c001 + (d.x - d.y) * c101 + d.y * c111;
        }
    } else {
        if (d.z > d.y) {
            float3 c001 = LT(i0.x, i0.y, i1.z), c011 = LT(i0.x, i1.y, i1.z);
            o = (1 - d.z) * c000 + (d.z - d.y) * c001 + (d.y - d.x) * c011 + d.x * c111;
        } else if (d.z > d.x) {
            float3 c010 = LT(i0.x, i1.y, i0.z), c011 = LT(i0.x, i1.y, i1.z);
            o = (1 - d.y) * c000 + (d.y - d.z) * c010 + (d.z - d.x) * c011 + d.x * c111;
        } else {
            float3 c010 = LT(i0.x, i1.y, i0.z), c110 = LT(i1.x, i1.y, i0.z);
            o = (1 - d.y) * c000 + (d.y - d.x) * c010 + (d.x - d.z) * c110 + d.z * c111;
        }
    }
#undef LT
    return o;
}
"""


def _role_planes(r: dict) -> list[str]:
    k = r["kind"]
    n = r["name"]
    if k in ("yuv", "stack"):
        return [n + "_y", n + "_u", n + "_v"]
    if k == "yuva":
        return [n + "_y", n + "_u", n + "_v", n + "_a"]
    return [n]


def plan_roles(spec: list[dict]) -> list[dict]:
    """the extra inputs (after the 3 main planes), in kernel order: [{name, kind, step}]"""
    roles = []
    if any(s["op"] == "glow" for s in spec):
        roles.append({"name": "glow", "kind": "gray"})
    k_fx = k_lg = 0
    for s in spec:
        op = s["op"]
        if op == "lut":
            roles.append({"name": f"lut{len([r for r in roles if r['kind'] == 'lut'])}", "kind": "lut", "step": s})
        elif op in ("fx_alpha", "fx_blend"):
            roles.append({"name": f"fx{k_fx}", "kind": s["src"], "step": s})
            k_fx += 1
        elif op in ("logo", "frame"):
            roles.append({"name": f"lg{k_lg}", "kind": "rgba", "step": s})
            k_lg += 1
    return roles


def build_kernel(spec: list[dict], W: int, H: int, F: float, mode: str = "y") -> str:
    """spec (the CPU chain's steps, in order) -> OpenCL source for one output plane.
    mode 'y': full-size luma plane; 'u' / 'v': half-size colour planes (worked out at the centre of each 2x2 block).
    Inputs: the 3 planes of the picture (the plane being made first), then plan_roles(spec) in order."""
    roles = plan_roles(spec)
    body: list[str] = []
    flip = any(s["op"] == "hflip" for s in spec)
    persp = next((s for s in spec if s["op"] == "persp"), None)
    dom = "yuv"                                      # the picture arrives as Y U V

    def need(d):
        nonlocal dom
        if dom != d:
            body.append("    c = to_yuv(c);" if d == "yuv" else "    c = to_rgb(c);")
            dom = d

    # output pixel -> place in the full-size picture (luma units)
    geo = ["    float ox = %s, oy = %s;" % (("(float)x + 0.5f", "(float)y + 0.5f") if mode == "y"
                                             else ("2.0f * (float)x + 1.0f", "2.0f * (float)y + 1.0f"))]
    geo.append("    float px = ox, py = oy;")
    if flip:
        geo.append(f"    px = {W}.0f - px;")
    if persp:
        cs = {k: cl_expr(persp[k]) for k in ("x0", "y0", "x1", "y1", "x2", "y2")}
        geo += [f"    float X0 = {cs['x0']}, Y0 = {cs['y0']};",
                f"    float X1 = {cs['x1']}, Y1 = {cs['y1']};",
                f"    float X2 = {cs['x2']}, Y2 = {cs['y2']};",
                f"    float uu = px / {W}.0f, vv = py / {H}.0f;",
                "    float sx = X0 + (X1 - X0) * uu + (X2 - X0) * vv;",
                "    float sy = Y0 + (Y1 - Y0) * uu + (Y2 - Y0) * vv;"]
    else:
        geo += ["    float sx = px, sy = py;"]
    geo += ["    float3 c;",
            "    c.x = read_imagef(mY, S_LIN, (float2)(sx, sy)).x * 255.0f;",
            "    c.y = read_imagef(mU, S_LIN, (float2)(sx * 0.5f, sy * 0.5f)).x * 255.0f;",
            "    c.z = read_imagef(mV, S_LIN, (float2)(sx * 0.5f, sy * 0.5f)).x * 255.0f;"]

    def yuv_at(n, xs="ox", ys="oy"):
        """an effect's colour (0..255 rgb) at full-size place (xs, ys)"""
        return (f"to_rgb((float3)(read_imagef({n}_y, S_LIN, (float2)({xs}, {ys})).x * 255.0f,"
                f" read_imagef({n}_u, S_LIN, (float2)({xs} * 0.5f, {ys} * 0.5f)).x * 255.0f,"
                f" read_imagef({n}_v, S_LIN, (float2)({xs} * 0.5f, {ys} * 0.5f)).x * 255.0f))")

    ri = iter([r for r in roles if r["kind"] != "gray"])
    for s in spec:
        op = s["op"]
        if op in ("persp", "hflip", "fx_blend_part", "fx_part"):
            continue
        if op == "eq":
            need("yuv")
            if s.get("bri"):
                body.append(f"    {{ float b = clamp((float)({cl_expr(s['bri'])}), -1.0f, 1.0f);"
                            "      if (b != 0.0f) { int bi = ((int)(100.0f * b + 100.0f) * 511) / 200 - 256;"
                            " c.x = clamp(floor(c.x + 0.5f) + (float)bi, 0.0f, 255.0f); } }")
            if s.get("gr") and s.get("gb"):
                body.append(f"    {{ float gr = clamp((float)({cl_expr(s['gr'])}), 0.1f, 10.0f);"
                            f" float gb = clamp((float)({cl_expr(s['gb'])}), 0.1f, 10.0f);"
                            "      float gu = sqrt(gb), gv = sqrt(gr);"
                            "      if (gu != 1.0f) c.y = eqg(c.y, gu); if (gv != 1.0f) c.z = eqg(c.z, gv); }")
        elif op == "glow":
            need("yuv")
            body.append("    { float g = read_imagef(glow, S_NRM, (float2)(sx / %d.0f, sy / %d.0f)).x * 255.0f;"
                        "      c.x = c.x + %.4ff * (g * (255.0f - c.x) / 255.0f); }" % (W, H, s["gop"]))
        elif op == "noise":
            need("yuv")
            sg = s["g"] / math.sqrt(3.0)
            sd = int(s.get("seed", 1)) & 0x7FFFFFFF
            # grain: luma per full-size pixel, colour per half-size pixel (like the noise filter on yuv420p).
            # The colour planes are made at block centres: the luma grain there averages out -> left off.
            lines = [f"    {{ uint sd = (uint){sd}u * 2654435761u ^ (uint)index * 40503u;"]
            if mode == "y":
                lines.append("      uint b0 = hsh(sd ^ hsh((uint)x * 73856093u ^ (uint)y * 19349663u));"
                             f"      c.x = clamp(c.x + trunc(fmax(-128.0f, fmin(127.0f, gss(b0) * {sg:.5f}f))), 0.0f, 255.0f);"
                             "      uint cx = (uint)x >> 1, cy = (uint)y >> 1;")
            else:
                lines.append("      uint cx = (uint)x, cy = (uint)y;")
            lines.append("      uint b1 = hsh(sd ^ 0x51ed270bu ^ hsh(cx * 83492791u ^ cy * 297121507u));"
                         "      uint b2 = hsh(b1 ^ 0x2545f491u);"
                         f"      c.y = clamp(c.y + trunc(fmax(-128.0f, fmin(127.0f, gss(b1) * {sg:.5f}f))), 0.0f, 255.0f);"
                         f"      c.z = clamp(c.z + trunc(fmax(-128.0f, fmin(127.0f, gss(b2) * {sg:.5f}f))), 0.0f, 255.0f); }}")
            body += lines
        elif op == "fade":
            need("yuv")
            parts = []
            if s.get("fi", 0) > 0:
                parts.append(f"clamp((T_ - {float(s.get('fi_st', 0)):.4f}f) / {float(s['fi']):.4f}f, 0.0f, 1.0f)")
            if s.get("fo", 0) > 0:
                parts.append(f"clamp(({float(s['fo_st']) + float(s['fo']):.4f}f - T_) / {float(s['fo']):.4f}f, 0.0f, 1.0f)")
            if parts:
                body.append(f"    {{ float f = {' * '.join(parts)};"
                            " c.x = 16.0f + (c.x - 16.0f) * f; c.y = 128.0f + (c.y - 128.0f) * f;"
                            " c.z = 128.0f + (c.z - 128.0f) * f; }")
        elif op == "dim":
            need("yuv")
            body.append(f"    {{ float k = {float(s['k']):.5f}f; c.x = 16.0f + (c.x - 16.0f) * k;"
                        " c.y = 128.0f + (c.y - 128.0f) * k; c.z = 128.0f + (c.z - 128.0f) * k; }")
        elif op == "mono":                       # black & white: colour planes set to one tone (lutyuv u=U:v=V)
            need("yuv")
            body.append(f"    c.y = {float(s['u']):.1f}f; c.z = {float(s['v']):.1f}f;")
        elif op == "lut":
            r = next(ri)
            need("rgb")
            body.append(f"    c = lut_tet({r['name']}, c / 255.0f, {int(s['n'])}) * 255.0f;")
        elif op == "vignette":
            need("yuv")
            body.append("    { float dx = ox - %.1ff, dy = oy - %.1ff;"
                        "      float dn = sqrt(dx * dx + dy * dy) / %.4ff; float f = 0.0f;"
                        "      if (dn <= 1.0f) { float q = cos(%.6ff * dn); f = q * q * q * q; }"
                        "      c.x = clamp(c.x * f, 0.0f, 255.0f); c.y = (c.y - 127.0f) * f + 127.0f;"
                        " c.z = (c.z - 127.0f) * f + 127.0f; }"
                        % (W / 2, H / 2, math.hypot(W / 2, H / 2), float(s["angle"])))
        elif op == "fx_alpha":
            r = next(ri)
            n = r["name"]
            need("rgb")
            am = float(s.get("amul", 1.0))
            if r["kind"] == "yuva":
                body.append(f"    {{ float3 e = {yuv_at(n)};"
                            f"      float a = read_imagef({n}_a, S_LIN, (float2)(ox, oy)).x * {am:.4f}f;"
                            "      c = c * (1.0f - a) + e * a; }")
            elif r["kind"] == "stack":       # Filmora overlay clip: colour top half, alpha (grey) bottom half
                body.append(f"    {{ float2 q = (float2)(ox / {W}.0f, oy / {H}.0f * 0.5f);"
                            f"      int2 sz = get_image_dim({n}_y); float2 fz = convert_float2(sz);"
                            f"      float3 e = to_rgb((float3)(read_imagef({n}_y, S_LIN, q * fz).x * 255.0f,"
                            f" read_imagef({n}_u, S_LIN, q * fz * 0.5f).x * 255.0f,"
                            f" read_imagef({n}_v, S_LIN, q * fz * 0.5f).x * 255.0f));"
                            f"      float ya = read_imagef({n}_y, S_LIN, (q + (float2)(0.0f, 0.5f)) * fz).x * 255.0f;"
                            f"      float a = clamp((ya - 16.0f) * 255.0f / 219.0f, 0.0f, 255.0f) / 255.0f * {am:.4f}f;"
                            "      c = c * (1.0f - a) + e * a; }")
            else:                            # rgba (own clip with alpha)
                body.append(f"    {{ float4 e = read_imagef({n}, S_LIN, (float2)(ox, oy));"
                            f"      float a = e.w * {am:.4f}f; c = c * (1.0f - a) + e.xyz * 255.0f * a; }}")
        elif op == "fx_blend":
            r = next(ri)
            n = r["name"]
            need("rgb")
            o = float(s["opacity"])
            g = float(s.get("gain", 1.0))
            gl = f" e = fmin(e * {g:.4f}f, (float3)(255.0f));" if g > 1.0001 else ""
            f_ = {"screen": "(255.0f - (255.0f - c) * (255.0f - e) / 255.0f)",
                  "lighten": "fmax(c, e)", "addition": "fmin((float3)(255.0f), c + e)",
                  "multiply": "(c * e / 255.0f)",
                  "overlay": "select(255.0f - 2.0f * (255.0f - c) * (255.0f - e) / 255.0f, 2.0f * c * e / 255.0f,"
                             " isless(c, (float3)(128.0f)))"}[s["mode"]]
            body.append(f"    {{ float3 e = {yuv_at(n)};{gl}"
                        f"      c = c + {o:.4f}f * ({f_} - c); }}")
        elif op in ("logo", "frame"):
            r = next(ri)
            n = r["name"]
            need("rgb")
            lw, lh = int(s["w"]), int(s["h"])
            if s.get("hop"):
                hp = s["hop"]
                pos = hp["pos"]
                sel_x = f"{pos[-1][0]}.0f"
                sel_y = f"{pos[-1][1]}.0f"
                for i_ in range(len(pos) - 2, -1, -1):
                    sel_x = f"(hi == {i_} ? {pos[i_][0]}.0f : {sel_x})"
                    sel_y = f"(hi == {i_} ? {pos[i_][1]}.0f : {sel_y})"
                body.append(f"    {{ int hi = (int)fmod(floor((T_ + {float(hp['off']):.3f}f) / {float(hp['I']):.2f}f)"
                            f" * {int(hp['step'])}.0f, {len(pos)}.0f);"
                            f"      float lx0 = {sel_x}, ly0 = {sel_y};")
            else:
                body.append(f"    {{ float lx0 = {int(s['x'])}.0f, ly0 = {int(s['y'])}.0f;")
            body.append(f"      float lx = ox - lx0, ly = oy - ly0;"
                        f"      if (lx > -1.0f && ly > -1.0f && lx < {lw + 1}.0f && ly < {lh + 1}.0f) {{"
                        f"        float4 e = read_imagef({n}, S_LINB, (float2)(lx, ly));"
                        "        c = c * (1.0f - e.w) + e.xyz * 255.0f * e.w; } }")
        else:
            raise ValueError("unknown gpu step " + op)
    need("yuv")
    out = {"y": "c.x", "u": "c.y", "v": "c.z"}[mode]
    first = {"y": ["mY", "mU", "mV"], "u": ["mU", "mY", "mV"], "v": ["mV", "mY", "mU"]}[mode]
    args = ["__write_only image2d_t dst", "unsigned int index"] + [f"__read_only image2d_t {p}" for p in first]
    for r in roles:
        args += [f"__read_only image2d_t {p}" for p in _role_planes(r)]
    ow, oh = (W, H) if mode == "y" else (W // 2, H // 2)
    return (f"/* {KERNEL_VERSION} {mode} */\n" + _HEAD +
            "__constant sampler_t S_LINB = CLK_NORMALIZED_COORDS_FALSE | CLK_ADDRESS_CLAMP | CLK_FILTER_LINEAR;\n"
            f"\n__kernel void avm({', '.join(args)})\n{{\n"
            "    int x = get_global_id(0), y = get_global_id(1);\n"
            f"    if (x >= {ow} || y >= {oh}) return;\n"
            f"    float N_ = (float)index; float T_ = N_ / {float(F):.6f}f;\n" +
            "\n".join(geo) + "\n" + "\n".join(body) + "\n"
            f"    write_imagef(dst, (int2)(x, y), (float4)(clamp({out}, 0.0f, 255.0f) / 255.0f, 0.0f, 0.0f, 1.0f));\n}}\n")


def write_kernel(src: str, out_dir: Path) -> str:
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / f"k_{hashlib.sha1(src.encode()).hexdigest()[:16]}.cl"
    if not p.exists():
        tmp = p.with_suffix(".tmp")
        tmp.write_text(src, encoding="utf-8")
        os.replace(tmp, p)
    return str(p)


DEVICES = ["opencl=avmcl:,device_vendor=NVIDIA", "opencl=avmcl:,device_vendor=Advanced Micro Devices"]
if os.environ.get("AVM_GPU_ANY"):                    # test machines: any OpenCL device
    DEVICES.append("opencl=avmcl")


def self_test(ffmpeg: str, work: Path) -> tuple[Optional[str], str]:
    """Which OpenCL device works with a real kernel (3 picture planes + an effect, all three output planes)."""
    work.mkdir(parents=True, exist_ok=True)
    spec = [{"op": "persp", "x0": "10+2*sin(in/7)", "y0": "8", "x1": "630", "y1": "8+cos(in/9)", "x2": "10", "y2": "352"},
            {"op": "eq", "bri": "0.01*sin(2*PI*t/5)"}, {"op": "noise", "g": 4, "seed": 7},
            {"op": "fx_alpha", "src": "rgba"}]
    kps = []
    for mode in ("y", "u", "v"):
        kps.append(write_kernel(build_kernel(spec, 640, 360, 30, mode), work).replace("\\", "/").replace(":", "\\:"))
    kw = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": 120}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000
    notes = []
    for dev in DEVICES:
        fc = ("[0:v]format=yuv420p,settb=1/30,setpts=N,extractplanes=y+u+v[a][b][c];"
              "[a]hwupload,split=3[a0][a1][a2];[b]hwupload,split=3[b0][b1][b2];[c]hwupload,split=3[c0][c1][c2];"
              "[1:v]format=rgba,settb=1/30,setpts=N,hwupload,split=3[e0][e1][e2];"
              f"[a0][b0][c0][e0]program_opencl=source='{kps[0]}':kernel=avm:inputs=4,hwdownload,format=gray[y];"
              f"[b1][a1][c1][e1]program_opencl=source='{kps[1]}':kernel=avm:inputs=4,hwdownload,format=gray[u];"
              f"[c2][a2][b2][e2]program_opencl=source='{kps[2]}':kernel=avm:inputs=4,hwdownload,format=gray[v];"
              "[y][u][v]mergeplanes=0x001020:yuv420p")
        cmd = [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-init_hw_device", dev, "-filter_hw_device", "avmcl",
               "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=2", "-f", "lavfi", "-t", "2", "-i", "color=white@0.3:s=640x360:r=30",
               "-filter_complex", fc, "-f", "null", "-"]
        p = subprocess.run(cmd, **kw)
        if p.returncode == 0:
            return dev, "ok"
        notes.append(f"{dev}: {(p.stderr or '').strip()[-200:]}")
    return None, " | ".join(notes)[-700:]
