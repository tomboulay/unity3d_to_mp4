# Renders one tiny Eevee frame and prints the device Blender actually used.
# Run: blender -b --factory-startup [--gpu-backend vulkan] -P gpu_check.py
import bpy, gpu, sys, tempfile, os
bpy.ops.wm.read_factory_settings(use_empty=True)
s = bpy.context.scene
bpy.ops.mesh.primitive_monkey_add()
cam = bpy.data.objects.new("c", bpy.data.cameras.new("c")); s.collection.objects.link(cam); s.camera = cam
cam.location = (0, -4, 0); cam.rotation_euler = (1.5708, 0, 0)
s.render.engine = "BLENDER_EEVEE_NEXT"
s.render.resolution_x = s.render.resolution_y = 64
s.render.filepath = os.path.join(tempfile.gettempdir(), "gpu_check.png")
bpy.ops.render.render(write_still=True)
name = f"{gpu.platform.vendor_get()} | {gpu.platform.renderer_get()} | {gpu.platform.backend_type_get()}"
soft = any(w in name.lower() for w in ("llvmpipe", "softpipe", "software", "swrast", "lavapipe"))
print(("GPU_CHECK_SOFTWARE " if soft else "GPU_CHECK_OK ") + name, flush=True)
