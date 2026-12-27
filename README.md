# unity3d_to_mp4

Turns painted character models (`.unity3d` asset bundles exported from HeroForge for Tabletop Simulator) into
looping MP4s of the character rotating back and forth on a black background. Rendering uses Blender's Eevee
engine, normally on a rented RunPod GPU.

Each character gets four 1024x1024 videos, starting 90 degrees apart:

| File | Starts facing |
|---|---|
| `<Name>_000.mp4` | front |
| `<Name>_090.mp4` | the character's right side |
| `<Name>_180.mp4` | back |
| `<Name>_270.mp4` | the character's left side |

Every video turns from its start to -60 degrees, across to +60 degrees and back to the start, slowing to a stop at
both direction changes. It is an 8 second seamless loop, and the four videos move in step with each other. Each video
also gets a PNG of its starting view, and each character one front-view JPEG thumbnail.

The bundle holds the model and its paint textures, so the video shows the real paint job. STL files carry no color
and aren't used.

## Render on RunPod

### 1. Create the pod

In the RunPod console, choose Pods, then Deploy:

- **GPU:** RTX 4090.
- **Template:** Runpod PyTorch (Ubuntu with SSH), on a machine with a **public IP**. `scp` and `rsync` need it.
- **Disk:** 30 GB container disk, plus a volume mounted at `/workspace`.
- **Environment variable:** `NVIDIA_DRIVER_CAPABILITIES` = `all`.
- **SSH key:** add your public key (`cat ~/.ssh/id_ed25519.pub`) in the RunPod settings *before* starting the pod.

### 2. Upload (on your computer)

Take the IP and port from the pod's Connect tab, under "SSH over exposed TCP". The `ssh.runpod.io` address doesn't
support file copies.

Name each bundle after its character first (`Name.unity3d`); that becomes the video name. A trailing
`_TTS_assetBundle` is removed automatically.

```bash
export POD=root@IP
export PORT=12345

ssh -p $PORT $POD "mkdir -p /workspace/unity3d_to_mp4 /workspace/Characters"
cd /path/to/unity3d_to_mp4
scp -P $PORT -r *.py requirements.txt runpod $POD:/workspace/unity3d_to_mp4/
scp -P $PORT /path/to/characters/*.unity3d $POD:/workspace/Characters/
```

### 3. Set up the pod (on the pod)

```bash
ssh -p $PORT $POD
bash /workspace/unity3d_to_mp4/runpod/setup_runpod.sh
```

This installs Blender 4.5.17 LTS and UnityPy, then checks that Blender really renders on the GPU. It takes about
5 minutes and is safe to re-run. It worked if it says **`Eevee renders on the GPU`** and then `Ready`.

### 4. Render (on the pod)

```bash
tmux new -s swing                      # keeps going if you disconnect; reattach with: tmux attach -t swing
source /workspace/unity3d_env.sh
cd /workspace/unity3d_to_mp4
python3 run_swing.py /workspace/Characters --still-only --limit 5      # optional quick look
python3 run_swing.py /workspace/Characters --require-gpu --workers 2   # everything
```

You can stop and re-run at any time: finished characters are skipped. Progress is in `swing/swing_manifest.csv`, and
Blender's output is in `swing/_logs/`.

### 5. Download and shut down (on your computer)

```bash
rsync -avP --exclude _extracted --exclude _logs -e "ssh -p $PORT" $POD:/workspace/unity3d_to_mp4/swing/ ~/Swing/
```

Then **terminate** the pod. A stopped pod still charges for its volume.

## Render on a Mac

This works but is much slower. Install Blender 4.5.17 LTS in `/Applications`, then:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python run_swing.py /path/to/characters
```

## Options

| Option | Default | Meaning |
|---|---|---|
| `--headings 0,180` | `0,90,180,270` | starting angles, one video each |
| `--swing 45` | `60` | degrees either side of the start |
| `--seconds 6` | `8` | length of one loop |
| `--fps`, `--res`, `--samples` | `30`, `1024`, `32` | frame rate, square size, render quality |
| `--front -Y` | `-X` | which way the model faces in the file |
| `--exposure 0.6` | `0.3` | overall brightness |
| `--self-light 0` | `0.15` | glow that keeps dark paint visible |
| `--only NAME`, `--limit N` | | render only some characters |
| `--still-only` | | pictures only, no video |
| `--retry-failed`, `--redo` | | render failures again, or everything again |
| `--out DIR` | `swing` | output folder |

Run `python3 run_swing.py --help` for the rest.

## Troubleshooting

- **`Permission denied (publickey)`:** the pod started before your key was added. Add the key to
  `~/.ssh/authorized_keys` from the pod's web terminal, or redeploy.
- **`Permission denied` running `./setup_runpod.sh`, or `chmod: Operation not permitted`:** RunPod network volumes
  (`/workspace`) refuse permission changes. Don't use `chmod` or `./`; start it with `bash`:
  `bash /workspace/unity3d_to_mp4/runpod/setup_runpod.sh`.
- **`git clone` fails with a permission error under `/workspace`:** clone to the pod's own disk and run it from there:
  `git clone https://github.com/tomboulay/unity3d_to_mp4.git /root/unity3d_to_mp4 && bash /root/unity3d_to_mp4/runpod/setup_runpod.sh`.
  Keep your models and the output under `/workspace` (`--out /workspace/swing`), because `/root` is erased when the pod restarts.
- **Setup says it's using the pod's own disk:** the volume doesn't allow running programs, so Blender went into
  `/root/blender`. Everything works as usual, but run the setup again if the pod restarts.
- **`Eevee still can't reach the GPU`:** terminate the pod and deploy one with `NVIDIA_DRIVER_CAPABILITIES=all`, or
  try another region.

## Files

- `run_swing.py`: finds the bundles, runs each step and tracks progress
- `tts_extract.py`: extracts the mesh and paint textures from a bundle
- `render_swing.py`: the Blender script that lights, animates and renders the character
- `common.py`: shared helpers
- `runpod/setup_runpod.sh`, `runpod/gpu_check.py`: pod setup and GPU check
