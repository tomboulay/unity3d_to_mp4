#!/usr/bin/env python3
"""
Swing videos for painted characters exported from HeroForge / Tabletop Simulator (.unity3d bundles).

For every *.unity3d under the input folder (all subfolders), this:
  1. extracts the painted model + texture maps (tts_extract.py, cached in <out>/_extracted/),
  2. renders four 1024x1024 MP4s, <Name>_000 / _090 / _180 / _270.mp4, starting at 90 degree steps
     around the character. Each turns start -> -60 -> +60 -> start, slowing to a stop at both direction
     changes; 8 s seamless loop, painted base kept (render_swing.py),
  3. writes a PNG poster of each starting view and one front-view JPEG thumbnail in <out>/thumbnails/.

  python3 run_swing.py /workspace/Characters                    # -> ./swing
  python3 run_swing.py /workspace/Characters --limit 3          # try a few first
  python3 run_swing.py /workspace/Characters --still-only       # posters + thumbnails only (fast check)

Progress is kept in <out>/swing_manifest.csv after every character, so you can stop (Ctrl-C) and
re-run: finished characters are skipped (unless one of their videos is missing from <out>). 
--retry-failed retries failures, --redo renders everything again.
Blender is pinned to 4.5.17 LTS. Lookup order: --blender, $BLENDER, /Applications (Mac), then the PATH.
Needs UnityPy:  python3 -m pip install -r requirements.txt
"""
import argparse, csv, json, os, re, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import find_blender, safe_name, say   # noqa: E402
import tts_extract                                    # noqa: E402

FIELDS = ["file", "name", "status", "seconds", "faces", "mp4", "thumbnail", "error"]


def clean_name(stem):
    """'Unnamed_TTS_assetBundle' -> 'Unnamed'."""
    s = re.sub(r"[_\- ]*(tts)?[_\- ]*asset[_\- ]*bundle$", "", stem, flags=re.I)
    return safe_name(s or stem)


def load_manifest(path):
    if not path.exists():
        return {}
    with open(path, newline="", encoding="utf-8") as f:
        return {r["file"]: r for r in csv.DictReader(f)}


def save_manifest(path, rows):
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        for k in sorted(rows):
            w.writerow(rows[k])
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="folder with the .unity3d files (searched recursively)")
    ap.add_argument("--out", default="swing", help="output folder (default ./swing)")
    ap.add_argument("--blender", default="")
    ap.add_argument("--front", default="-X", choices=["-X", "-Y", "+X", "+Y"],
                    help="which way the characters face in the file (HeroForge/TTS: -X)")
    ap.add_argument("--headings", default="0,90,180,270",
                    help="starting angles, one video each (default 0,90,180,270; 0 = front)")
    ap.add_argument("--swing", type=float, default=60.0, help="degrees either side of the start (default 60)")
    ap.add_argument("--seconds", type=float, default=8.0, help="one full start -> -60 -> +60 -> start cycle (default 8)")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--res", type=int, default=1024)
    ap.add_argument("--samples", type=int, default=32)
    ap.add_argument("--self-light", type=float, default=0.15)
    ap.add_argument("--exposure", type=float, default=0.3)
    ap.add_argument("--thumb-size", type=int, default=256)
    ap.add_argument("--still-only", action="store_true", help="posters + thumbnails only, no video")
    ap.add_argument("--only", default="", help="only files whose path contains this text")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--redo", action="store_true", help="render everything again")
    ap.add_argument("--retry-failed", action="store_true")
    ap.add_argument("--workers", type=int, default=1, help="characters rendered at once (2 suits a 4090)")
    ap.add_argument("--require-gpu", action="store_true")
    ap.add_argument("--gpu-backend", choices=["opengl", "vulkan"], default=os.environ.get("SWING_GPU_BACKEND"))
    ap.add_argument("--timeout-min", type=float, default=120, help="per character (all its videos)")
    ap.add_argument("-q", "--quiet", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    try:
        headings = [int(x) for x in a.headings.split(",") if x.strip()]
    except ValueError:
        headings = []
    if not headings or len(set(headings)) != len(headings) or not all(0 <= x < 360 for x in headings):
        ap.error("--headings needs different whole degrees from 0 to 359, e.g. 0,90,180,270")

    root = Path(a.input).expanduser().resolve()
    out = Path(a.out).expanduser().resolve()
    if not root.is_dir():
        sys.exit(f"not a folder: {root}")
    out.mkdir(parents=True, exist_ok=True)
    blender, ver = find_blender(a.blender)
    say(f"Blender {ver}: {blender}")
    script = HERE / "render_swing.py"
    man_path = out / "swing_manifest.csv"
    rows = load_manifest(man_path)

    files = sorted(p for p in root.rglob("*.unity3d")
                   if not any(part.startswith(".") for part in p.relative_to(root).parts))
    say(f"found {len(files)} .unity3d file(s) under {root}")
    for p in files:
        rel = str(p.relative_to(root))
        rows.setdefault(rel, {"file": rel, "name": clean_name(p.stem), "status": "todo"})

    def videos(r):
        return [Path(r["file"]).parent / f"{r['name']}_{hd:03d}.mp4" for hd in headings]

    for p in files:   # e.g. finished by the older one-video version, or with fewer --headings
        r = rows[str(p.relative_to(root))]
        if r["status"] == "done" and not all((out / v).exists() for v in videos(r)):
            r["status"] = "todo"
    want = {"todo", "preview"} | ({"failed"} if a.retry_failed else set()) | ({"done", "failed"} if a.redo else set())
    todo = [rows[str(p.relative_to(root))] for p in files
            if rows[str(p.relative_to(root))]["status"] in want and (a.only.lower() in str(p).lower())]
    if a.still_only:   # stills for everything selected, videos untouched
        todo = [rows[str(p.relative_to(root))] for p in files if a.only.lower() in str(p).lower()]
    if a.limit:
        todo = todo[:a.limit]
    done_before = sum(r["status"] == "done" for r in rows.values())
    say(f"{len(todo)} to render ({done_before} already done) -> {out}")
    save_manifest(man_path, rows)
    if not todo:
        return

    lock = threading.Lock()
    t_start = time.time()
    counter = {"started": 0, "finished": 0, "ok": 0, "failed": 0}

    def one(r):
        rel = Path(r["file"])
        sub = rel.parent
        name = r["name"]
        with lock:
            counter["started"] += 1
            tag = f"[{counter['started']}/{len(todo)}]"
        say(f"{tag} START {r['file']}")
        t = time.time()
        ex_dir = out / "_extracted" / sub / name
        try:   # 1. extract (cached)
            if not (ex_dir / "extract_info.json").exists():
                info = tts_extract.extract(root / rel, ex_dir)
                if not a.quiet:
                    say(f"   extracted {', '.join(info['meshes'])} + maps: {', '.join(info['textures'])}")
            elif not a.quiet:
                say("   using cached extraction")
        except Exception as ex:
            return r, None, f"extract failed: {ex}", "", t
        dst = out / sub / f"{name}.mp4"
        thumb = out / "thumbnails" / sub / f"{name}.jpg"
        cmd = [blender, "-b", "--factory-startup", "-noaudio"] + \
              (["--gpu-backend", a.gpu_backend] if a.gpu_backend else []) + \
              ["-P", str(script), "--", "--input-dir", str(ex_dir), "--output", str(dst),
               f"--front={a.front}", f"--headings={','.join(map(str, headings))}", f"--swing={a.swing}", "--seconds", str(a.seconds), "--fps", str(a.fps),
               "--res", str(a.res), "--samples", str(a.samples), "--self-light", str(a.self_light),
               f"--exposure={a.exposure}", "--thumb", str(thumb), "--thumb-size", str(a.thumb_size)]
        if a.still_only:
            cmd.append("--still-only")
        if a.require_gpu:
            cmd.append("--require-gpu")
        if a.verbose:
            say("   command: " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
        prefix = f"   {name[:24]:24} " if a.workers > 1 else "   "
        lines = []
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                errors="replace", bufsize=1)
        timer = threading.Timer(a.timeout_min * 60, proc.kill)
        timer.start()
        try:
            for line in proc.stdout:
                lines.append(line)
                if a.verbose or (not a.quiet and line.startswith("[mini]")):
                    print(prefix + line.rstrip().replace("[mini] ", ""), flush=True)
            proc.wait()
        finally:
            timer.cancel()
        text = "".join(lines)
        log = out / "_logs" / sub / f"{name}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(text, encoding="utf-8", errors="replace")
        ok = re.search(r"RENDER_MINI_OK (\{.*\})", text)
        err = re.search(r"RENDER_MINI_ERROR: (.*)", text)
        if ok:
            return r, json.loads(ok.group(1)), "", str(log), t
        msg = err.group(1) if err else ("timeout" if time.time() - t >= a.timeout_min * 60 - 1
                                        else f"blender exit {proc.returncode}")
        return r, None, msg, str(log), t

    with ThreadPoolExecutor(max_workers=max(1, a.workers)) as pool:
        futs = [pool.submit(one, r) for r in todo]
        for fut in as_completed(futs):
            r, info, msg, log, t = fut.result()
            name, sub = r["name"], Path(r["file"]).parent
            with lock:
                counter["finished"] += 1
                if info:
                    counter["ok"] += 1
                    if not (a.still_only and r["status"] == "done"):
                        r["status"] = "preview" if a.still_only else "done"
                    r.update(seconds=str(info["seconds"]), faces=str(info["faces"]), error="",
                             thumbnail=str(Path("thumbnails") / sub / f"{name}.jpg"))
                    if not a.still_only:
                        r["mp4"] = ";".join(str(v) for v in videos(r))
                    say(f"   DONE {r['file']} in {time.time() - t:.0f}s")
                else:
                    counter["failed"] += 1
                    r.update(status="failed", error=msg)
                    say(f"   FAILED {r['file']}: {msg}" + (f"  (log: {log})" if log else ""))
                save_manifest(man_path, rows)
                k = counter["finished"]
                el = time.time() - t_start
                say(f"   progress {k}/{len(todo)} | ok {counter['ok']} failed {counter['failed']} | "
                    f"elapsed {el / 60:.1f} min, ~{el / k * (len(todo) - k) / 60:.1f} min left")
    say(f"finished: {counter['ok']} ok, {counter['failed']} failed. Manifest: {man_path}")


if __name__ == "__main__":
    main()
