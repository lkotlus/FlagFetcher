"""Deterministic tools!

Each one replaces a sequence that v0 could do, but that typically ended up being
inconsistent or wasting tokens. What we have:
    1. triage: throw some preliminary stuff at the wall (strings, b64, etc.)
    2. disk_files: open a disk file without mount privileges
    3. decompile: get source code from a binary
    4. transform: cyberchef style decoding
    5. edit_file: read the name buddy
"""
from __future__ import annotations

import base64
import bz2
import gzip
import io
import lzma
import re
import shlex
import string
import tarfile
import time
import urllib.parse
import zlib
from collections import Counter
from pathlib import PurePosixPath
from typing import Callable

from harness.tools import Tool, ToolContext, show_output

MAX_READ = 50 * 1024 * 1024  # Largest allowed file transform/edit
WORK = PurePosixPath("/work")


def _abs(path: str) -> str:
    p = PurePosixPath(path)
    return str(p if p.is_absolute() else WORK / p)


def _q(s: str) -> str:
    return shlex.quote(s)


def _sh(ctx: ToolContext, cmd: str, timeout: int) -> str:
    return ctx.env.sandbox.exec(cmd, timeout=timeout).output


def _read_file(ctx: ToolContext, path: str) -> tuple[bytes, int]:
    """Read a file out of the sandbox (returns data and mode)"""
    stream, stat = ctx.env.sandbox.container.get_archive(_abs(path)) #type: ignore
    if stat["size"] > MAX_READ:
        raise ValueError(f"{path} is {stat['size']} bytes; the limit is {MAX_READ}")
    with tarfile.open(fileobj=io.BytesIO(b"".join(stream))) as tar:
        member = tar.next()
        if member is None or not member.isfile():
            raise ValueError(f"{path} is not a regular file")
        return tar.extractfile(member).read(), member.mode #type: ignore


def _write_file(ctx: ToolContext, path: str, data: bytes, mode: int = 0o644) -> str:
    """Write a file into the sandbox (creates parents)."""
    p = PurePosixPath(_abs(path))
    ctx.env.sandbox.exec(f"mkdir -p {_q(str(p.parent))}", timeout=30)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        info = tarfile.TarInfo(p.name)
        info.size, info.mode, info.mtime = len(data), mode, int(time.time())
        tar.addfile(info, io.BytesIO(data))
    ctx.env.sandbox.container.put_archive(str(p.parent), buf.getvalue()) #type: ignore
    return str(p)


def _shown(ctx: ToolContext, source: str, text: str) -> str:
    oid, view = show_output(ctx, source, text)
    return f"[output #{oid}]\n{view if view.strip() else '(no output)'}"


# Triage (immediately try a couple basic things to figure stuff out)
TRIAGE_SH = r"""
p=__PATH__
if [ ! -e "$p" ]; then echo "no such file or directory: $p"; exit 1; fi
if [ -d "$p" ]; then
  echo "== directory: $(find "$p" -type f | wc -l) files (type of each, first 100)"
  find "$p" -type f | sort | head -100 | while IFS= read -r f; do printf '%s: %s\n' "$f" "$(file -b "$f" | cut -c1-110)"; done
  exit 0
fi
mime=$(file -b --mime-type "$p")
echo "== type";    file -b "$p"; echo "mime: $mime"; stat -c 'size: %s bytes' "$p"
echo "== first 64 bytes"; xxd -l 64 "$p"
echo "== entropy"
python3 - "$p" <<'PY'
import math, sys
from collections import Counter
d = open(sys.argv[1], "rb").read(32 * 1024 * 1024)
if d:
    n = len(d)
    e = -sum(c / n * math.log2(c / n) for c in Counter(d).values())
    print(f"{e:.3f} bits/byte over {n} bytes" + ("  (near random: compressed or encrypted)" if e > 7.5 else ""))
PY
echo "== metadata"
timeout 20 exiftool -a -u -g1 "$p" 2>/dev/null | grep -vE '^(ExifTool Version|File Name|Directory|File Permissions|File Access|File Inode|File Modification|File Size|---- ExifTool)' | head -60
echo "== embedded data (binwalk)"; timeout 30 binwalk "$p" 2>&1 | head -40
case "$mime" in
  application/zip|application/x-7z-compressed|application/x-rar*|application/x-tar|application/gzip|application/x-bzip2|application/x-xz|application/java-archive|application/vnd.android.package-archive)
    echo "== archive contents"; timeout 20 7z l "$p" 2>&1 | sed -n '/^---/,$p' | head -60 ;;
  image/png) echo "== pngcheck"; timeout 20 pngcheck -v "$p" 2>&1 | head -40 ;;
  application/vnd.tcpdump.pcap|application/x-pcapng)
    echo "== capture summary"; timeout 30 capinfos "$p" 2>&1 | head -20
    echo "== protocol hierarchy"; timeout 60 tshark -qr "$p" -z io,phs 2>&1 | head -40 ;;
esac
if timeout 10 mmls "$p" >/dev/null 2>&1 || timeout 10 fsstat "$p" >/dev/null 2>&1; then
  echo "== this looks like a disk or filesystem image: use disk_files to list and extract its files"
fi
echo "== flag-format matches"
{ grep -aoP __FMT__ "$p"; strings -a -n 6 "$p" | grep -aoP __FMT__; strings -a -el -n 6 "$p" | grep -aoP __FMT__; } 2>/dev/null | sort -u | head -20
echo "== strings: $(strings -a -n 6 "$p" | wc -l) of length 6+; first 40 of length 8+"
strings -a -n 8 "$p" | head -40
"""


def _triage(ctx: ToolContext, path: str) -> str:
    script = TRIAGE_SH.replace("__PATH__", _q(_abs(path))).replace("__FMT__", _q(ctx.env.challenge.flag_format))
    return _shown(ctx, f"triage {path}", _sh(ctx, script, timeout=180))


# Disk file mounting
MMLS_ROW = re.compile(r"^\s*\d+:\s+\S+\s+(\d+)\s+(\d+)\s+(\d+)\s+(.+?)\s*$")
NOT_A_FS = re.compile(r"unallocated|primary table|extended|safety table|gpt header|partition table", re.I)


def _partitions(ctx: ToolContext, image: str) -> tuple[str, list[tuple[int, str]]]:
    r = ctx.env.sandbox.exec(f"mmls {_q(image)}", timeout=60)
    parts = []
    if r.exit_code == 0:
        for line in r.output.splitlines():
            m = MMLS_ROW.match(line)
            if m and not NOT_A_FS.search(m.group(4)):
                parts.append((int(m.group(1)), m.group(4)))
    if not parts:
        return "no partition table; treating the image as a single filesystem at offset 0", [(0, "whole image")]
    return r.output.strip(), parts


def _disk_files(ctx: ToolContext, image: str, mode: str = "list", path: str | None = None,
                inode: str | None = None, offset: int | None = None) -> str:
    img = _abs(image)
    table, parts = _partitions(ctx, img)

    if mode == "list":
        sections = [f"== partition table\n{table}"]
        for start, desc in parts:
            fs = _sh(ctx, f"fsstat -o {start} {_q(img)} 2>&1 | head -12", 60)
            if "Cannot determine file system type" in fs or "Invalid" in fs:
                sections.append(f"== offset {start} ({desc}): no filesystem sleuthkit can read")
                continue
            listing = _sh(ctx, f"fls -r -p -o {start} {_q(img)} 2>&1", 300)
            lines = listing.splitlines()
            deleted = [ln for ln in lines if re.match(r"^\S+\s+\*", ln)]
            sections.append(
                f"== offset {start} ({desc})\n{fs.strip()}\n"
                f"-- {len(lines)} entries, {len(deleted)} deleted (marked *). Deleted entries first:\n"
                + ("\n".join(deleted[:300]) or "(none)")
                + "\n-- all entries (type inode: path):\n" + listing
            )
        sections.append("Extract a file with disk_files(mode='extract', path=... or inode=..., offset=<start sector>).")
        return _shown(ctx, f"disk_files list {image}", "\n\n".join(sections))

    if mode != "extract":
        return "[error] mode must be 'list' or 'extract'"
    if not path and not inode:
        return "[error] extract needs path or inode (inodes are in the list output, e.g. 'r/r 1234:')"
    if offset is None:
        if len(parts) > 1:
            return "[error] the image has several partitions; pass offset (start sector):\n" + table
        offset = parts[0][0]
    if not inode:
        inode = _sh(ctx, f"ifind -o {offset} -n {_q(path)} {_q(img)} 2>&1", 120).strip() #type: ignore
        if not re.fullmatch(r"[\d-]+", inode):
            return f"[error] could not find {path!r} by name ({inode}); use the inode from the list output"
    name = PurePosixPath(path).name if path else f"inode_{inode}"
    out = f"/work/extracted/{name}"
    r = ctx.env.sandbox.exec(
        f"mkdir -p /work/extracted && icat -r -o {offset} {_q(img)} {_q(inode)} > {_q(out)} 2>/tmp/icat.err; "
        f"cat /tmp/icat.err; stat -c 'size: %s bytes' {_q(out)}; file -b {_q(out)}",
        timeout=300,
    )
    return f"extracted inode {inode} (offset {offset}) to {out}\n{r.output.strip()}"


# Decompile stuff
GHIDRA_SCRIPT = r"""
import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.program.model.listing.Function;
import java.io.PrintWriter;
import java.util.ArrayList;
import java.util.List;

public class FFDecompile extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        String only = args.length > 0 ? args[0] : "-";
        String outPath = args.length > 1 ? args[1] : "/tmp/ff_ghidra/out.c";
        int limit = 150;
        List<Function> funcs = new ArrayList<>();
        List<String> skipped = new ArrayList<>();
        for (Function f : currentProgram.getFunctionManager().getFunctions(true)) {
            if (f.isExternal() || f.isThunk()) continue;
            String n = f.getName();
            if (!only.equals("-")) { if (n.equals(only)) funcs.add(f); continue; }
            if (n.startsWith("_") && !n.equals("main")) { skipped.add(n); continue; }
            if (n.equals("main")) funcs.add(0, f); else funcs.add(f);
        }
        DecompInterface ifc = new DecompInterface();
        ifc.openProgram(currentProgram);
        try (PrintWriter w = new PrintWriter(outPath)) {
            w.println("// " + currentProgram.getName() + " (" + currentProgram.getLanguageID() + "): "
                      + funcs.size() + " functions selected, " + skipped.size() + " underscore-prefixed skipped");
            int done = 0;
            for (Function f : funcs) {
                if (monitor.isCancelled()) break;
                if (done++ >= limit) { w.println("// ... stopped after " + limit + " functions; pass function=<name> for others"); break; }
                DecompileResults r = ifc.decompileFunction(f, 30, monitor);
                w.println("// ---- " + f.getName() + " @ " + f.getEntryPoint());
                w.println(r != null && r.decompileCompleted() ? r.getDecompiledFunction().getC() : "// decompilation failed");
            }
            if (!skipped.isEmpty()) w.println("// skipped: " + String.join(", ", skipped.subList(0, Math.min(80, skipped.size()))));
        }
        ifc.dispose();
    }
}
"""

LIBRARY_DIRS = r"/(android|androidx|kotlin|kotlinx|com/google|org/intellij|org/jetbrains)/"


def _ghidra(ctx: ToolContext, p: str, function: str | None) -> str:
    _write_file(ctx, "/tmp/ff_ghidra/FFDecompile.java", GHIDRA_SCRIPT.encode())
    out = "/tmp/ff_ghidra/out.c"
    cmd = (
        f"rm -f {out}; mkdir -p /tmp/ff_ghidra/proj && /opt/ghidra/support/analyzeHeadless /tmp/ff_ghidra/proj ff "
        f"-import {_q(p)} -overwrite -deleteProject -analysisTimeoutPerFile 300 "
        f"-scriptPath /tmp/ff_ghidra -postScript FFDecompile.java {_q(function or '-')} {out} "
        f"> /tmp/ff_ghidra/log 2>&1; "
        f"if [ -s {out} ]; then cat {out}; else echo 'Ghidra produced no output; last log lines:'; tail -25 /tmp/ff_ghidra/log; fi"
    )
    return _sh(ctx, cmd, timeout=540)


def _decompile(ctx: ToolContext, path: str, function: str | None = None) -> str:
    p = _abs(path)
    desc = _sh(ctx, f"file -b {_q(p)}", 30).strip()
    low, name = desc.lower(), PurePosixPath(p).name
    out_dir = f"/work/decompiled/{name}"
    head = f"file: {desc}\n"

    if "android package" in low or name.endswith(".apk"):
        text = _sh(ctx, (
            f"rm -rf {_q(out_dir)} && apktool d -f -o {_q(out_dir)} {_q(p)} >/tmp/apktool.log 2>&1 || tail -20 /tmp/apktool.log; "
            f"echo '== AndroidManifest.xml'; head -80 {_q(out_dir)}/AndroidManifest.xml 2>/dev/null; "
            f"echo '== res/values/strings.xml'; head -200 {_q(out_dir)}/res/values/strings.xml 2>/dev/null; "
            f"echo '== app smali files (library packages hidden)'; "
            f"find {_q(out_dir)} -name '*.smali' | grep -vE {_q(LIBRARY_DIRS)} | head -150"
        ), 360)
        tool = f"apktool, output in {out_dir}. There is no dex-to-Java decompiler: read app logic in the smali files listed."
    elif "java archive" in low or name.endswith(".jar") or "compiled java class" in low:
        text = _sh(ctx, (
            f"rm -rf {_q(out_dir)} && mkdir -p {_q(out_dir)} && "
            + (f"procyon -jar {_q(p)} -o {_q(out_dir)}" if not name.endswith(".class") else f"procyon {_q(p)} -o {_q(out_dir)}")
            + f" >/tmp/procyon.log 2>&1 || tail -20 /tmp/procyon.log; "
            f"find {_q(out_dir)} -name '*.java' | grep -vE {_q(LIBRARY_DIRS)} | sort | while IFS= read -r f; do echo \"// ==== $f\"; cat \"$f\"; done"
        ), 360)
        tool = f"procyon, output in {out_dir}"
    elif "mono/.net assembly" in low:
        text = _sh(ctx, f"ilspycmd {_q(p)} 2>&1", 300)
        tool = "ilspycmd"
    elif "byte-compiled" in low or name.endswith(".pyc"):
        text = _sh(ctx, f"pycdc {_q(p)} 2>&1", 120)
        tool = "pycdc"
    elif "webassembly" in low or name.endswith(".wasm"):
        text = _sh(ctx, f"wasm-decompile {_q(p)} 2>&1", 120)
        tool = "wasm-decompile"
    elif any(k in low for k in ("elf", "pe32", "mach-o")):
        is_pyinstaller = _sh(ctx, f"grep -c -aE 'PyInstaller|_MEIPASS|pyi-runtime' {_q(p)}", 60).strip()
        if is_pyinstaller not in ("", "0") and not function:
            text = _sh(ctx, (
                f"mkdir -p /work/decompiled && cd /work/decompiled && python3 /usr/local/bin/pyinstxtractor.py {_q(p)} 2>&1 | tail -15; "
                f"for e in $(python3 /usr/local/bin/pyinstxtractor.py {_q(p)} 2>/dev/null | grep -oP 'Possible entry point: \\K\\S+'); do "
                f"f=$(find /work/decompiled/{_q(name)}_extracted -maxdepth 1 -name \"$e\" | head -1); "
                f"[ -n \"$f\" ] && echo \"// ==== $f\" && pycdc \"$f\" 2>&1; done"
            ), 300)
            tool = f"pyinstxtractor + pycdc (PyInstaller bundle), extracted to /work/decompiled/{name}_extracted"
        else:
            text = _ghidra(ctx, p, function)
            tool = "Ghidra headless" + (f", function {function}" if function else "")
    else:
        return head + "[error] not a format decompile handles (native ELF/PE/Mach-O, .NET, APK, JAR/class, .pyc, PyInstaller, WebAssembly)"
    return _shown(ctx, f"decompile {path}", f"{head}decompiler: {tool}\n\n{text}")


# A bunch of transformation stuff
def _rot(d: bytes, n: int) -> bytes:
    return bytes((b - 65 + n) % 26 + 65 if 65 <= b <= 90 else (b - 97 + n) % 26 + 97 if 97 <= b <= 122 else b for b in d)


def _key(arg: str) -> bytes:
    a = arg.strip()
    if re.fullmatch(r"0x[0-9a-fA-F]+", a):
        h = a[2:]
        return bytes.fromhex(h if len(h) % 2 == 0 else "0" + h)
    if re.fullmatch(r"\d{1,3}", a) and int(a) < 256:
        return bytes([int(a)])
    return a.encode()


def _xor(d: bytes, key: bytes) -> bytes:
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(d))


def _b64(d: bytes) -> bytes:
    s = re.sub(rb"\s", b"", d)
    if b"-" in s or b"_" in s:
        s = s.replace(b"-", b"+").replace(b"_", b"/")
    return base64.b64decode(s + b"=" * (-len(s) % 4))


def _b32(d: bytes) -> bytes:
    s = re.sub(rb"\s", b"", d).upper()
    return base64.b32decode(s + b"=" * (-len(s) % 8))


def _from_hex(d: bytes) -> bytes:
    s = re.sub(rb"0x|\\x|[\s:,]", b"", d)
    return bytes.fromhex(s.decode())


def _from_binary(d: bytes) -> bytes:
    bits = re.sub(rb"[^01]", b"", d)
    if not bits or len(bits) % 8:
        raise ValueError("bit count is not a multiple of 8")
    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def _from_numbers(d: bytes, base: int) -> bytes:
    nums = [int(x, base) for x in re.findall(rb"[0-9a-fA-F]+", d)]
    if not nums or max(nums) > 255:
        raise ValueError("values must be 0-255")
    return bytes(nums)


def _from_long(d: bytes) -> bytes:
    n = int(d.strip())
    return n.to_bytes(max(1, (n.bit_length() + 7) // 8), "big")


def _zlib(d: bytes) -> bytes:
    for wbits in (15, -15, 31):
        try:
            return zlib.decompress(d, wbits)
        except zlib.error:
            continue
    raise ValueError("not zlib/deflate data")


def _unwrap(d: bytes) -> bytes:
    m = re.fullmatch(rb"\s*b?(['\"])(.*)\1\s*", d, re.S)
    if not m:
        raise ValueError("not a quoted or b'...' literal")
    return m.group(2)


OPS: dict[str, Callable[[bytes, str], bytes]] = {
    "from_base64": lambda d, a: _b64(d),
    "to_base64": lambda d, a: base64.b64encode(d),
    "from_base32": lambda d, a: _b32(d),
    "from_base85": lambda d, a: base64.b85decode(re.sub(rb"\s", b"", d)),
    "from_ascii85": lambda d, a: base64.a85decode(re.sub(rb"\s", b"", d), adobe=d.strip().startswith(b"<~")),
    "from_hex": lambda d, a: _from_hex(d),
    "to_hex": lambda d, a: d.hex().encode(),
    "from_binary": lambda d, a: _from_binary(d),
    "from_decimal": lambda d, a: _from_numbers(d, 10),
    "from_octal": lambda d, a: _from_numbers(d, 8),
    "from_long": lambda d, a: _from_long(d),
    "to_long": lambda d, a: str(int.from_bytes(d, "big")).encode(),
    "url_decode": lambda d, a: urllib.parse.unquote_to_bytes(d),
    "rot": lambda d, a: _rot(d, int(a or 13)),
    "rot13": lambda d, a: _rot(d, 13),
    "atbash": lambda d, a: bytes(155 - b if 65 <= b <= 90 else 219 - b if 97 <= b <= 122 else b for b in d),
    "reverse": lambda d, a: d[::-1],
    "xor": lambda d, a: _xor(d, _key(a)),
    "gunzip": lambda d, a: gzip.decompress(d),
    "zlib": lambda d, a: _zlib(d),
    "bunzip2": lambda d, a: bz2.decompress(d),
    "unxz": lambda d, a: lzma.decompress(d),
    "strip": lambda d, a: d.strip(),
    "unwrap": lambda d, a: _unwrap(d),
}

# Shape checks for magic
SHAPES: dict[str, Callable[[bytes], bool]] = {
    "from_base64": lambda d: len(re.sub(rb"\s", b"", d)) >= 8 and re.fullmatch(rb"[A-Za-z0-9+/\-_=\s]+", d) is not None,
    "from_base32": lambda d: len(re.sub(rb"\s", b"", d)) >= 8 and re.fullmatch(rb"[A-Z2-7=\s]+", d) is not None,
    "from_base85": lambda d: len(d.strip()) >= 10 and re.fullmatch(rb"[0-9A-Za-z!#$%&()*+\-;<=>?@^_`{|}~\s]+", d) is not None,
    "from_hex": lambda d: len(re.sub(rb"0x|\\x|[\s:,]", b"", d)) >= 4 and re.fullmatch(rb"(0x|\\x|[0-9a-fA-F\s:,])+", d) is not None,
    "from_binary": lambda d: re.fullmatch(rb"[01\s]+", d) is not None and len(re.sub(rb"\s", b"", d)) >= 8,
    "from_decimal": lambda d: re.fullmatch(rb"\d{1,3}([\s,]+\d{1,3})+\s*", d) is not None,
    "from_long": lambda d: re.fullmatch(rb"\s*\d{12,}\s*", d) is not None,
    "url_decode": lambda d: re.search(rb"%[0-9a-fA-F]{2}", d) is not None,
    "gunzip": lambda d: d[:2] == b"\x1f\x8b",
    "zlib": lambda d: d[:1] == b"\x78",
    "bunzip2": lambda d: d[:3] == b"BZh",
    "unxz": lambda d: d[:6] == b"\xfd7zXZ\x00",
    "unwrap": lambda d: re.fullmatch(rb"\s*b?(['\"]).*\1\s*", d, re.S) is not None,
    "reverse": lambda d: True,
}
PRINTABLE = set(string.printable.encode())


def _printable_ratio(d: bytes) -> float:
    return sum(b in PRINTABLE for b in d) / len(d) if d else 0.0


BIGRAMS = (b"th", b"he", b"in", b"er", b"an", b"re", b"on", b"at", b"en", b"nd", b"ti", b"es", b"or", b"te", b"of")


def _score(d: bytes, flag_rx: re.Pattern) -> float:
    if not d:
        return -1
    if flag_rx.search(d.decode("latin-1")):
        return 1000
    low = d[:8192].lower()
    bigrams = sum(low.count(b) for b in BIGRAMS) / max(1, len(low))
    spaces = low.count(b" ") / max(1, len(low))
    return 10 * _printable_ratio(d) + 40 * bigrams + 20 * min(spaces, 0.2)


def _magic(data: bytes, flag_rx: re.Pattern, depth: int = 4) -> list[tuple[float, list[str], bytes]]:
    """BFS over decoders that fit the shape of the data (kinda overkill)."""
    seen = {data}
    frontier = [([], data)]
    results: list[tuple[float, list[str], bytes]] = []

    def consider(chain: list[str], d: bytes) -> None:
        base = _score(d, flag_rx)
        results.append((base, chain, d))
        if base >= 1000:
            return
        if _printable_ratio(d) > 0.9 and any(chr(b).isalpha() for b in d[:4096]):
            variants = [(f"rot:{n}", _rot(d, n)) for n in range(1, 26)] + [("atbash", OPS["atbash"](d, ""))]
            for label, v in variants:
                sc = _score(v, flag_rx)
                if sc > base + 1:
                    results.append((sc, chain + [label], v))
        if len(d) <= 8192:
            for k in range(1, 256):
                x = _xor(d, bytes([k]))
                if _printable_ratio(x) > 0.95:
                    sc = _score(x, flag_rx)
                    if sc > base + 1:
                        results.append((sc, chain + [f"xor:{k}"], x))

    consider([], data)
    for _ in range(depth):
        nxt = []
        for chain, d in frontier:
            for op, fits in SHAPES.items():
                if op == "reverse" and chain[-1:] == ["reverse"]:
                    continue
                if not fits(d):
                    continue
                try:
                    out = OPS[op](d, "")
                except Exception:
                    continue
                if not out or out in seen:
                    continue
                seen.add(out)
                if op == "reverse" and _score(out, flag_rx) < 1000:
                    continue
                consider(chain + [op], out)
                nxt.append((chain + [op], out))
        frontier = nxt[:200]
    results.sort(key=lambda r: -r[0])
    best, shown = [], set()
    for r in results:
        if r[2] not in shown:
            shown.add(r[2])
            best.append(r)
        if len(best) == 6:
            break
    return best


def _render(d: bytes, limit: int = 20000) -> str:
    if _printable_ratio(d[:limit]) > 0.95:
        return d[:limit].decode("utf-8", errors="replace") + ("\n...[cut]" if len(d) > limit else "")
    lines = []
    for i in range(0, min(len(d), 1024), 16):
        chunk = d[i:i + 16]
        hx = " ".join(f"{b:02x}" for b in chunk)
        lines.append(f"{i:08x}  {hx:<47}  {''.join(chr(b) if 32 <= b < 127 else '.' for b in chunk)}")
    return "(binary, hex dump of the first 1024 bytes)\n" + "\n".join(lines)


def _transform(ctx: ToolContext, recipe: str, input: str | None = None, file: str | None = None,
               output_id: int | None = None, save_as: str | None = None) -> str:
    sources = [s for s in (input, file, output_id) if s is not None]
    if len(sources) != 1:
        return "[error] give exactly one of input (literal text), file (path) or output_id"
    if file is not None:
        data, _ = _read_file(ctx, file)
    elif output_id is not None:
        if output_id not in ctx.store.outputs:
            return f"[error] no output #{output_id}"
        data = ctx.store.outputs[output_id][1].encode("utf-8", errors="surrogateescape")
        data = re.sub(rb"^\[output #\d+[^\]]*\]\n", b"", data)
    else:
        data = input.encode() #type: ignore
    flag_rx = re.compile(ctx.env.challenge.flag_format)

    if recipe.strip().lower() == "magic":
        best = _magic(data, flag_rx)
        body = []
        for score, chain, d in best:
            tag = "  <-- matches flag format" if score >= 1000 else ""
            body.append(f"-- {' | '.join(chain) or '(input unchanged)'}  [score {score:.1f}]{tag}\n{_render(d, 400)}")
        return _shown(ctx, "transform magic", f"top candidates from {len(data)} input bytes:\n\n" + "\n\n".join(body))

    d = data
    steps = [s.strip() for s in recipe.split("|") if s.strip()]
    for i, step in enumerate(steps, 1):
        op, _, arg = step.partition(":")
        op = op.strip().lower()
        if op not in OPS:
            return f"[error] step {i}: unknown operation {op!r}; available: {', '.join(OPS)}, or the recipe 'magic'"
        try:
            d = OPS[op](d, arg)
        except Exception as e:
            return f"[error] step {i} ({step}) failed: {type(e).__name__}: {e}"
    saved = f"\nsaved {len(d)} bytes to {_write_file(ctx, save_as, d)}" if save_as else ""
    flags = sorted(set(flag_rx.findall(d.decode("latin-1"))))
    hit = f"\nflag-format matches: {flags}" if flags else ""
    return _shown(ctx, f"transform {recipe}", f"{len(data)} bytes -> {len(d)} bytes{saved}{hit}\n{_render(d)}")


# Edit file
def _edit_file(ctx: ToolContext, path: str, old: str, new: str, replace_all: bool = False) -> str:
    raw, mode = _read_file(ctx, path)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return f"[error] {path} is not UTF-8 text; edit_file only edits text files"
    n = text.count(old)
    if n == 0:
        return f"[error] the old text was not found in {path}; it must match exactly, including whitespace"
    if n > 1 and not replace_all:
        return f"[error] the old text occurs {n} times in {path}; add surrounding lines to make it unique, or set replace_all"
    first = text.index(old)
    text = text.replace(old, new) if replace_all else text.replace(old, new, 1)
    _write_file(ctx, path, text.encode(), mode & 0o777)
    start = text.count("\n", 0, first)
    lines = text.splitlines()
    lo, hi = max(0, start - 3), min(len(lines), start + new.count("\n") + 4)
    snippet = "\n".join(f"{i + 1:>5}  {lines[i]}" for i in range(lo, hi))
    return f"replaced {n if replace_all else 1} occurrence(s) in {_abs(path)}; lines {lo + 1}-{hi} now:\n{snippet}"


# The actual tools:
TRIAGE = Tool(
    "triage",
    "One-call overview of a file: type, header bytes, entropy, metadata, embedded data, archive/PNG/pcap "
    "details, flag-format matches and strings. Given a directory, lists every file with its type.",
    {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    _triage,
)
DISK_FILES = Tool(
    "disk_files",
    "Disk and filesystem images. mode='list' shows the partition table and every file in every partition, "
    "deleted files first. mode='extract' recovers one file (by path or inode) into /work/extracted.",
    {"type": "object", "properties": {
        "image": {"type": "string"},
        "mode": {"type": "string", "enum": ["list", "extract"]},
        "path": {"type": "string", "description": "file path inside the image (extract)"},
        "inode": {"type": "string", "description": "inode from the list output (extract; works for deleted files)"},
        "offset": {"type": "integer", "description": "partition start sector, required if there are several"},
    }, "required": ["image"]},
    _disk_files,
)
DECOMPILE = Tool(
    "decompile",
    "Decompile a program to source, picking the decompiler from the file type: native ELF/PE/Mach-O "
    "(Ghidra), .NET (ilspycmd), APK (apktool), JAR/class (procyon), .pyc (pycdc), PyInstaller bundles, "
    "WebAssembly. Optionally decompile only one named function.",
    {"type": "object", "properties": {
        "path": {"type": "string"},
        "function": {"type": "string", "description": "only this function (native binaries)"},
    }, "required": ["path"]},
    _decompile,
)
TRANSFORM = Tool(
    "transform",
    "Apply a chain of decoding steps to a file, an earlier output id, or literal text, without retyping it. "
    "recipe is steps separated by '|', e.g. 'from_base64 | rot:13 | xor:0x20'. Steps: " + ", ".join(OPS)
    + ". The recipe 'magic' searches common decoding chains and ranks the results.",
    {"type": "object", "properties": {
        "recipe": {"type": "string"},
        "input": {"type": "string", "description": "literal text to transform"},
        "file": {"type": "string", "description": "path of a file to transform"},
        "output_id": {"type": "integer", "description": "id of an earlier output to transform"},
        "save_as": {"type": "string", "description": "write the result to this path"},
    }, "required": ["recipe"]},
    _transform,
)
EDIT_FILE = Tool(
    "edit_file",
    "Replace an exact snippet of a text file (for example a script you wrote) without rewriting the whole file. "
    "old must match exactly and be unique unless replace_all is true.",
    {"type": "object", "properties": {
        "path": {"type": "string"},
        "old": {"type": "string"},
        "new": {"type": "string"},
        "replace_all": {"type": "boolean"},
    }, "required": ["path", "old", "new"]},
    _edit_file,
)
STRUCTURED_TOOLS = [TRIAGE, DISK_FILES, DECOMPILE, TRANSFORM, EDIT_FILE]
