"""
Blender 4.5.17 LTS script: render a painted character (extracted from a Tabletop Simulator .unity3d by
tts_extract.py) as one seamless looping video per starting heading (default 4: 0, 90, 180, 270 degrees).
Each video starts at its heading, turns to -60, then to +60, then back to the start, easing to a stop
at both direction changes. All the videos move in step with each other.

  blender -b --factory-startup -P render_swing.py -- --input-dir extracted/Character --output Character.mp4

Options (after the "--"):
  --input-dir DIR     folder with model.obj (+ model_1.obj ...) and diffuse/normal/occlusion/metal/emissive.png
  --output PATH       base .mp4 name: X.mp4 gives X_000.mp4, X_090.mp4, X_180.mp4, X_270.mp4, each with a
                      .png poster of its starting view
  --headings LIST     starting headings in degrees (default 0,90,180,270). 0 = front, 90 = the character's
                      right side, 180 = back, 270 = its left side
  --front AXIS        which way the character faces in the file: -X (default, HeroForge/TTS), -Y, +X, +Y
  --swing DEG         swing amplitude either side of the heading (default 60)
  --seconds S         one full cycle 0 -> -60 -> +60 -> 0 (default 8); --fps F (default 30)
  --res N             square size (default 1024)
  --samples N         Eevee samples (default 32)
  --self-light X      self-illumination so dark paint stays visible on the fan (default 0.15; 0 = off)
  --exposure X        overall brightness in stops (default 0.3)
  --thumb PATH        front-view JPEG thumbnail; --thumb-size N (default 256)
  --still-only        only the poster + thumbnail; --angles=-60,60 adds stills at those swing angles
  --require-gpu       stop if Eevee is running in software instead of on the GPU
"""
import argparse, glob, json, math, os, sys, time

import bpy
import mathutils
import numpy as np

REQUIRED_VERSION = (4, 5, 17)
_T0 = time.time()


def say(msg):
    print(f"[mini] +{time.time() - _T0:6.1f}s  {msg}", flush=True)


def die(msg):
    print("RENDER_MINI_ERROR:", msg, flush=True)
    sys.exit(2)


if tuple(bpy.app.version) != REQUIRED_VERSION and os.environ.get("SWING_ALLOW_ANY_BLENDER") != "1":
    die(f"pinned to Blender {'.'.join(map(str, REQUIRED_VERSION))} LTS, but this is {bpy.app.version_string}")


def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--front", default="-X", choices=["-X", "-Y", "+X", "+Y"])
    ap.add_argument("--headings", default="0,90,180,270")
    ap.add_argument("--swing", type=float, default=60.0)
    ap.add_argument("--seconds", type=float, default=8.0)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--res", type=int, default=1024)
    ap.add_argument("--samples", type=int, default=32)
    ap.add_argument("--self-light", type=float, default=0.15)
    ap.add_argument("--exposure", type=float, default=0.3)
    ap.add_argument("--thumb", default="")
    ap.add_argument("--thumb-size", type=int, default=256)
    ap.add_argument("--still-only", action="store_true")
    ap.add_argument("--angles", default="")
    ap.add_argument("--require-gpu", action="store_true")
    return ap.parse_args(argv)


# ------------------------------------------------------------------ model
def load_model(d):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    objs = sorted(glob.glob(os.path.join(d, "model*.obj")))
    if not objs:
        die(f"no model.obj in {d} (run tts_extract.py first)")
    for f in objs:
        # the extracted mesh is already Z-up: import without any axis conversion
        bpy.ops.wm.obj_import(filepath=f, forward_axis="Y", up_axis="Z")
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    if len(meshes) > 1:
        bpy.ops.object.join()
    ob = bpy.context.view_layer.objects.active
    for p in ob.data.polygons:
        p.use_smooth = True
    return ob


def place(ob, front):
    """Turn the character so its front faces the camera (-Y), stand it at z=0, centre it on its base."""
    me = ob.data
    turn = {"-Y": 0.0, "-X": 90.0, "+Y": 180.0, "+X": -90.0}[front]
    if turn:
        me.transform(mathutils.Matrix.Rotation(math.radians(turn), 4, "Z"))
    co = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    co[:, 2] -= co[:, 2].min()
    foot = co[co[:, 2] < co[:, 2].max() * 0.03 + 1e-6]
    foot = foot if len(foot) >= 8 else co
    co[:, 0] -= (foot[:, 0].min() + foot[:, 0].max()) / 2
    co[:, 1] -= (foot[:, 1].min() + foot[:, 1].max()) / 2
    me.vertices.foreach_set("co", co.ravel())
    me.update()
    return co


def build_material(d, self_light):
    m = bpy.data.materials.new("painted")
    m.use_nodes = True
    nt = m.node_tree
    N, L = nt.nodes, nt.links
    bsdf = N["Principled BSDF"]

    def tex(role, noncolor=False, x=-900, y=0):
        p = os.path.join(d, f"{role}.png")
        if not os.path.exists(p):
            return None
        n = N.new("ShaderNodeTexImage")
        n.location = (x, y)
        n.image = bpy.data.images.load(p)
        if noncolor:
            n.image.colorspace_settings.name = "Non-Color"
        return n

    dif = tex("diffuse", y=300)
    occ = tex("occlusion", True, y=0)
    met = tex("metal", True, y=-300)
    nrm = tex("normal", True, y=-600)
    emi = tex("emissive", y=-900)
    if dif is None:
        die("diffuse.png missing: the bundle had no color texture")
    color = dif.outputs["Color"]
    if occ:   # baked shading darkens crevices
        mix = N.new("ShaderNodeMix"); mix.data_type = "RGBA"; mix.blend_type = "MULTIPLY"; mix.location = (-500, 250)
        mix.inputs[0].default_value = 0.8
        L.new(color, mix.inputs[6]); L.new(occ.outputs["Color"], mix.inputs[7])
        color = mix.outputs[2]
    L.new(color, bsdf.inputs["Base Color"])
    if met:   # Unity layout: metalness in RGB, smoothness in alpha
        L.new(met.outputs["Color"], bsdf.inputs["Metallic"])
        inv = N.new("ShaderNodeMath"); inv.operation = "SUBTRACT"; inv.location = (-500, -350)
        inv.inputs[0].default_value = 1.0
        L.new(met.outputs["Alpha"], inv.inputs[1])
        L.new(inv.outputs[0], bsdf.inputs["Roughness"])
    else:
        bsdf.inputs["Roughness"].default_value = 0.5
    if nrm:
        nm = N.new("ShaderNodeNormalMap"); nm.location = (-500, -600)
        L.new(nrm.outputs["Color"], nm.inputs["Color"])
        L.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    # emission: the glow map (eyes, gems) strongly, plus a little of the paint itself so dark clothes
    # don't vanish on the fan (black = LED off)
    add = N.new("ShaderNodeMix"); add.data_type = "RGBA"; add.blend_type = "ADD"; add.location = (-250, -850)
    add.inputs[0].default_value = 1.0
    sl = N.new("ShaderNodeMix"); sl.data_type = "RGBA"; sl.blend_type = "MULTIPLY"; sl.location = (-500, -850)
    sl.inputs[0].default_value = 1.0
    L.new(color, sl.inputs[6]); sl.inputs[7].default_value = (self_light,) * 3 + (1,)
    L.new(sl.outputs[2], add.inputs[6])
    if emi:
        boost = N.new("ShaderNodeMix"); boost.data_type = "RGBA"; boost.blend_type = "MULTIPLY"; boost.location = (-500, -1100)
        boost.inputs[0].default_value = 1.0
        L.new(emi.outputs["Color"], boost.inputs[6]); boost.inputs[7].default_value = (4, 4, 4, 1)
        L.new(boost.outputs[2], add.inputs[7])
    else:
        add.inputs[7].default_value = (0, 0, 0, 1)
    L.new(add.outputs[2], bsdf.inputs["Emission Color"])
    bsdf.inputs["Emission Strength"].default_value = 1.0
    # rim glow so the silhouette reads on the fan
    lw = N.new("ShaderNodeLayerWeight"); lw.location = (0, -700); lw.inputs["Blend"].default_value = 0.3
    pw = N.new("ShaderNodeMath"); pw.operation = "POWER"; pw.location = (200, -700); pw.inputs[1].default_value = 2.5
    L.new(lw.outputs["Facing"], pw.inputs[0])
    rim = N.new("ShaderNodeEmission"); rim.location = (400, -700); rim.inputs["Color"].default_value = (0.75, 0.88, 1.0, 1)
    mul = N.new("ShaderNodeMath"); mul.operation = "MULTIPLY"; mul.location = (300, -850); mul.inputs[1].default_value = 0.6
    L.new(pw.outputs[0], mul.inputs[0]); L.new(mul.outputs[0], rim.inputs["Strength"])
    sh = N.new("ShaderNodeAddShader"); sh.location = (600, 0)
    out = N["Material Output"]
    L.new(bsdf.outputs[0], sh.inputs[0]); L.new(rim.outputs[0], sh.inputs[1]); L.new(sh.outputs[0], out.inputs["Surface"])
    return m


# ------------------------------------------------------------------ scene
def add_light(name, energy, loc, target, color=(1, 1, 1), size=1.0):
    ld = bpy.data.lights.new(name, "AREA"); ld.energy = energy; ld.color = color; ld.size = size
    ob = bpy.data.objects.new(name, ld); bpy.context.scene.collection.objects.link(ob)
    ob.location = loc
    ob.rotation_euler = (mathutils.Vector(target) - ob.location).to_track_quat("-Z", "Y").to_euler()


def setup_scene(a, frame, cz):
    s = bpy.context.scene
    s.world = bpy.data.worlds.new("black"); s.world.use_nodes = True
    bg = s.world.node_tree.nodes["Background"]; bg.inputs["Color"].default_value = (0, 0, 0, 1)
    bg.inputs["Strength"].default_value = 0.0
    r = s.render
    r.resolution_x = r.resolution_y = a.res; r.resolution_percentage = 100; r.fps = a.fps
    r.engine = "BLENDER_EEVEE_NEXT"
    if r.engine != "BLENDER_EEVEE_NEXT":
        die("could not switch to Eevee")
    s.eevee.taa_render_samples = a.samples
    s.eevee.use_raytracing = False
    s.view_settings.view_transform = "Standard"; s.view_settings.look = "None"
    s.view_settings.exposure = a.exposure
    cam_d = bpy.data.cameras.new("cam"); cam_d.type = "ORTHO"; cam_d.ortho_scale = frame
    cam = bpy.data.objects.new("cam", cam_d); s.collection.objects.link(cam); s.camera = cam
    elev = math.radians(10); dist = frame * 4
    cam.location = (0, -dist * math.cos(elev), cz + dist * math.sin(elev))
    cam.rotation_euler = (math.radians(90) - elev, 0, 0); cam_d.clip_end = dist * 3
    t = (0, 0, cz); f = frame
    add_light("key", 22 * f * f, (-f * 1.2, -f * 1.5, cz + f * 1.5), t, size=f)
    add_light("fill", 8 * f * f, (f * 1.6, -f * 1.0, cz + f * 0.4), t, size=f)
    add_light("rimL", 35 * f * f, (-f * 1.4, f * 1.6, cz + f * 0.8), t, (0.85, 0.92, 1.0), f * 0.6)
    add_light("rimR", 35 * f * f, (f * 1.4, f * 1.6, cz + f * 0.8), t, (0.85, 0.92, 1.0), f * 0.6)
    add_light("top", 10 * f * f, (0, 0, cz + f * 2.0), t, size=f)
    try:   # gentle bloom so the glowing eyes and highlights pop
        s.use_nodes = True
        nt = s.node_tree
        rl = nt.nodes.get("Render Layers") or nt.nodes.new("CompositorNodeRLayers")
        comp = nt.nodes.get("Composite") or nt.nodes.new("CompositorNodeComposite")
        gl = nt.nodes.new("CompositorNodeGlare")
        kinds = [i.identifier for i in gl.bl_rna.properties["glare_type"].enum_items]
        gl.glare_type = "BLOOM" if "BLOOM" in kinds else "FOG_GLOW"
        for k, v in (("Threshold", 0.85), ("Strength", 0.3), ("Size", 0.5)):
            if k in gl.inputs:
                gl.inputs[k].default_value = v
        nt.links.new(rl.outputs["Image"], gl.inputs["Image"]); nt.links.new(gl.outputs["Image"], comp.inputs["Image"])
    except Exception as ex:
        say(f"glow skipped: {ex}")


def animate_swing(ob, a, heading):
    """angle(t) = heading - A*sin(2*pi*t/T): starts at the heading, eases to a stop at -A (T/4), swings
    through to +A (3T/4), and returns to the heading. Position and speed match at the loop point."""
    ob.animation_data_clear()
    base = math.radians(heading)
    n = max(4, int(round(a.seconds * a.fps)))
    s = bpy.context.scene
    s.frame_start, s.frame_end = 1, n
    amp = math.radians(a.swing)
    for f in range(1, n + 1):
        ob.rotation_euler = (0, 0, base - amp * math.sin(2 * math.pi * (f - 1) / n))
        ob.keyframe_insert("rotation_euler", index=2, frame=f)
    act = ob.animation_data.action
    curves = []
    for layer in getattr(act, "layers", []):
        for strip in layer.strips:
            for bag in getattr(strip, "channelbags", []):
                curves += list(bag.fcurves)
    if not curves and hasattr(act, "fcurves"):
        curves = list(act.fcurves)
    for fc in curves:   # the motion is in the keys themselves; straight lines between them
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"
        fc.update()
    return n


def frame_for_angle(deg, n, amp):
    """Frame number where the swing is `deg` away from the heading (0 = first frame)."""
    c = max(-1.0, min(1.0, -deg / amp)) if amp else 0.0
    return 1 + int(round(math.asin(c) / (2 * math.pi) * n)) % n


def gpu_name():
    try:
        import gpu
        return f"{gpu.platform.vendor_get()} | {gpu.platform.renderer_get()} | {gpu.platform.backend_type_get()}"
    except Exception as ex:
        return f"unknown ({ex})"


def save_thumb(png, jpg, size):
    os.makedirs(os.path.dirname(jpg), exist_ok=True)
    img = bpy.data.images.load(png); img.scale(size, size)
    s = bpy.context.scene
    s.render.image_settings.file_format = "JPEG"; s.render.image_settings.quality = 88
    s.render.image_settings.color_mode = "RGB"
    img.save_render(jpg, scene=s); bpy.data.images.remove(img)


def main():
    a = parse_args()
    headings = [int(x) for x in a.headings.split(",") if x.strip()]
    if not headings:
        die("--headings is empty")
    t0 = time.time()
    say(f"Blender {bpy.app.version_string} | swing render of {os.path.basename(os.path.normpath(a.input_dir))}")
    ob = load_model(a.input_dir)
    say(f"model: {len(ob.data.vertices):,} vertices, {len(ob.data.polygons):,} faces")
    co = place(ob, a.front)
    ob.data.materials.clear()
    ob.data.materials.append(build_material(a.input_dir, a.self_light))
    maps = [r for r in ("diffuse", "normal", "occlusion", "metal", "emissive")
            if os.path.exists(os.path.join(a.input_dir, f"{r}.png"))]
    say(f"front {a.front} turned toward the camera; paint maps: {', '.join(maps)}")
    h = float(co[:, 2].max())
    cz = h / 2
    dist = np.sqrt(co[:, 0] ** 2 + co[:, 1] ** 2 + (co[:, 2] - cz) ** 2)
    frame = 2 * float(np.percentile(dist, 99.95)) / 0.94
    setup_scene(a, frame, cz)
    n = max(4, int(round(a.seconds * a.fps)))
    say(f"{len(headings)} video(s) starting at {', '.join(map(str, headings))} degrees; "
        f"swing +/-{a.swing:g} degrees, {a.seconds:g}s cycle at {a.fps} fps = {n} frames, {a.res}x{a.res}, "
        f"{a.samples} samples")

    out = os.path.abspath(a.output)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    stem = os.path.splitext(out)[0]
    s = bpy.context.scene
    r = s.render
    r.image_settings.file_format = "PNG"
    for i, hd in enumerate(headings):                # posters: the starting view of each video
        animate_swing(ob, a, hd)
        s.frame_set(1)
        r.filepath = f"{stem}_{hd:03d}.png"
        ts = time.time(); bpy.ops.render.render(write_still=True)
        say(f"poster {hd:03d} rendered in {time.time() - ts:.1f}s")
        if i == 0:
            g = gpu_name()
            soft = any(w in g.lower() for w in ("llvmpipe", "softpipe", "software", "swrast", "lavapipe"))
            say(f"GPU used: {g}" + ("   <-- WARNING: software rendering (CPU), very slow" if soft else ""))
            if soft and a.require_gpu:
                die(f"Eevee is rendering in software ({g}), not on the GPU (--require-gpu is set)")
        if a.still_only:
            for ang in [float(x) for x in a.angles.split(",") if x.strip()]:
                s.frame_set(frame_for_angle(ang, n, a.swing))
                r.filepath = f"{stem}_{hd:03d}_s{int(ang):+04d}.png"
                bpy.ops.render.render(write_still=True)
    if a.thumb:
        save_thumb(f"{stem}_{headings[0]:03d}.png", os.path.abspath(a.thumb), a.thumb_size)
        say(f"thumbnail {a.thumb_size}px -> {a.thumb}")
    if not a.still_only:
        r.image_settings.file_format = "FFMPEG"
        r.ffmpeg.format = "MPEG4"; r.ffmpeg.codec = "H264"; r.ffmpeg.constant_rate_factor = "HIGH"
        r.ffmpeg.ffmpeg_preset = "GOOD"; r.ffmpeg.gopsize = a.fps; r.ffmpeg.audio_codec = "NONE"
        r.use_file_extension = False
        for i, hd in enumerate(headings, 1):
            animate_swing(ob, a, hd)
            s.frame_set(1)
            r.filepath = path = f"{stem}_{hd:03d}.mp4"
            say(f"video {i}/{len(headings)}: rendering {n} frames -> {os.path.basename(path)}")
            tr, step, seen = time.time(), max(1, n // 10), [0]

            def progress(*_):
                seen[0] += 1
                k = seen[0]
                if k % step == 0 or k == n:
                    el = time.time() - tr
                    say(f"  frame {k}/{n} ({100 * k // n}%), {el / k:.2f}s/frame, ~{el / k * (n - k):.0f}s left")
            bpy.app.handlers.render_post.append(progress)
            bpy.ops.render.render(animation=True)
            bpy.app.handlers.render_post.remove(progress)
            say(f"video written: {os.path.getsize(path) / 1e6:.2f} MB")
    print("RENDER_MINI_OK " + json.dumps({"frames": 0 if a.still_only else n * len(headings), "faces": len(ob.data.polygons),
                                         "seconds": round(time.time() - t0, 1)}), flush=True)


try:
    main()
except SystemExit:
    raise
except Exception as ex:
    import traceback
    traceback.print_exc()
    die(str(ex))
