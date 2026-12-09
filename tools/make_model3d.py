"""Generate the interview's full 360° 3D doctor (static/model3d/doctor.glb) from a photo.

    /tmp/portrait-venv/bin/pip install -r tools/requirements-portrait.txt gradio_client
    /tmp/portrait-venv/bin/python tools/make_model3d.py static/model3d/photo.jpg

Uses Microsoft TRELLIS (MIT licence) through the public trellis-community/TRELLIS Hugging Face Space
(free GPU queue; set HF_TOKEN for a bigger quota), then re-encodes the 2048px texture as JPEG so the
model is ~2 MB instead of ~6 MB. Run tools/make_portrait.py first: it upscales the photo and finds the
face. After a new model, the face points in static/model3d/model.json (mouth, eyes, photo alignment)
must be re-measured: render the model from the front, run MediaPipe Face Landmarker on that render, and
ray-cast the points onto the model; then fit the render-to-photo affine from the shared face points.
"""

from __future__ import annotations

import io
import json
import shutil
import struct
import sys
from pathlib import Path

from PIL import Image

OUT = Path(__file__).resolve().parent.parent / "static" / "model3d"


def generate(photo: str, target: Path) -> None:
    from gradio_client import Client, handle_file

    client = Client("trellis-community/TRELLIS", verbose=False)
    prepared = client.predict(handle_file(photo), api_name="/preprocess_image")
    # seed, sparse-structure guidance/steps, latent guidance/steps, algorithm, mesh simplify, texture size
    _video, _preview, glb = client.predict(handle_file(prepared), [], 0, 7.5, 12, 3.0, 12, "stochastic", 0.9, 2048,
                                           api_name="/generate_and_extract_glb")
    shutil.copy(glb, target)


def jpeg_texture(glb_path: Path, quality: int = 90) -> None:
    """Re-encode embedded PNG textures as JPEG (the model's size is almost all texture)."""
    data = glb_path.read_bytes()
    jlen = struct.unpack("<I", data[12:16])[0]
    gltf = json.loads(data[20:20 + jlen])
    blob = data[20 + jlen + 8:]
    views = gltf["bufferViews"]
    parts = [blob[v.get("byteOffset", 0): v.get("byteOffset", 0) + v["byteLength"]] for v in views]
    for image in gltf.get("images", []):
        if image.get("mimeType") == "image/png":
            buf = io.BytesIO()
            Image.open(io.BytesIO(parts[image["bufferView"]])).convert("RGB").save(buf, "JPEG", quality=quality)
            parts[image["bufferView"]] = buf.getvalue()
            image["mimeType"] = "image/jpeg"
    body = bytearray()
    for view, part in zip(views, parts, strict=True):
        while len(body) % 4:
            body.append(0)
        view["byteOffset"], view["byteLength"] = len(body), len(part)
        body += part
    while len(body) % 4:
        body.append(0)
    gltf["buffers"][0]["byteLength"] = len(body)
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    total = 12 + 8 + len(js) + 8 + len(body)
    glb_path.write_bytes(struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<I4s", len(js), b"JSON") + js
                         + struct.pack("<I4s", len(body), b"BIN\x00") + bytes(body))


if __name__ == "__main__":
    photo = sys.argv[1] if len(sys.argv) > 1 else str(OUT / "photo.jpg")
    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / "doctor.glb"
    generate(photo, target)
    jpeg_texture(target)
    print(f"Wrote {target} ({target.stat().st_size // 1024} KB). Now re-measure the face points (see the docstring).")
