"""Small helpers shared by the scripts: logging, file names, and finding the pinned Blender version."""
import os, re, shutil, subprocess, sys, time

REQUIRED = "4.5.17"
MAC_CANDIDATES = ["/Applications/Blender 4.5.17.app/Contents/MacOS/Blender",
                  "/Applications/Blender 4.5.app/Contents/MacOS/Blender",
                  "/Applications/Blender.app/Contents/MacOS/Blender"]


def say(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def find_blender(explicit):
    cands = [explicit] if explicit else []
    if os.environ.get("BLENDER"):
        cands.append(os.environ["BLENDER"])
    cands += MAC_CANDIDATES + [shutil.which("blender") or ""]
    tried = []
    for c in cands:
        if not c or not os.path.exists(c):
            continue
        try:
            out = subprocess.run([c, "-b", "--factory-startup", "--version"], capture_output=True,
                                 text=True, timeout=120).stdout
        except Exception as ex:
            tried.append(f"{c}: {ex}")
            continue
        m = re.search(r"Blender (\d+\.\d+\.\d+)", out)
        ver = m.group(1) if m else "unknown"
        if ver == REQUIRED:
            return c, ver
        tried.append(f"{c}: version {ver}")
        if explicit:
            break
    sys.exit(f"Blender {REQUIRED} LTS not found.\n  Tried: " + ("\n  ".join(tried) or "nothing found") +
             f"\nInstall {REQUIRED} from https://download.blender.org/release/Blender4.5/ "
             f"(it can sit next to other versions, e.g. as 'Blender 4.5.17.app') or pass --blender PATH.")


def safe_name(s):
    s = re.sub(r"[^\w .\-]+", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip() or "character"
