#!/usr/bin/env python3
"""
Extract the painted model from a Tabletop Simulator asset bundle (.unity3d), e.g. a HeroForge
"..._TTS_assetBundle.unity3d" export: the mesh as model.obj (with its texture mapping) and the
texture maps as diffuse.png, normal.png, occlusion.png, metal.png, emissive.png.

  python3 tts_extract.py Character_TTS_assetBundle.unity3d out_folder/

Needs the UnityPy package:  python3 -m pip install UnityPy
(setup_runpod.sh installs it on the pod).
"""
import json, os, sys
from pathlib import Path

ROLES = ("diffuse", "normal", "occlusion", "metal", "emissive")


def extract(bundle, out_dir):
    try:
        import UnityPy
    except ImportError:
        raise SystemExit("UnityPy is not installed: python3 -m pip install UnityPy")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    env = UnityPy.load(str(bundle))
    meshes, textures = [], {}
    for o in env.objects:
        t = o.type.name
        if t == "Mesh":
            m = o.read()
            obj = m.export()
            if obj and obj.count("\nf ") + obj.startswith("f ") > 0:
                meshes.append((getattr(m, "m_Name", "mesh"), obj))
        elif t == "Texture2D":
            d = o.read()
            name = (getattr(d, "m_Name", "") or "").lower()
            role = next((r for r in ROLES if r in name), None)
            if role is None and ("albedo" in name or "maintex" in name or "color" in name):
                role = "diffuse"
            if role and role not in textures:
                d.image.save(out / f"{role}.png")
                textures[role] = f"{d.m_Width}x{d.m_Height}"
    if not meshes:
        raise RuntimeError("no mesh found in the bundle")
    files = []
    for i, (name, obj) in enumerate(meshes):
        fn = "model.obj" if i == 0 else f"model_{i}.obj"
        (out / fn).write_text(obj)
        files.append(fn)
    info = {"meshes": files, "textures": textures}
    (out / "extract_info.json").write_text(json.dumps(info, indent=1))
    return info


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    print(json.dumps(extract(sys.argv[1], sys.argv[2]), indent=1))
