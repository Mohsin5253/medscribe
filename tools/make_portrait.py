"""Turn a doctor photo into the interview's living 3D portrait (static/portrait/).

    python -m venv /tmp/portrait-venv && /tmp/portrait-venv/bin/pip install -r tools/requirements-portrait.txt
    /tmp/portrait-venv/bin/python tools/make_portrait.py doctor-stethoscope.png

Steps: 4x AI upscale (Swin2SR, real-world photos) -> depth map (Depth Anything V2) -> face landmarks
(MediaPipe Face Landmarker: eyes, lips, chin). The app only needs the three small files this writes;
none of these ML libraries are needed to run MedScribe. Use a front-facing photo with a closed, relaxed
mouth, eyes open and looking at the camera, and only one face in the picture.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

OUT = Path(__file__).resolve().parent.parent / "static" / "portrait"
LANDMARKER = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/latest/face_landmarker.task"


def upscale(img: Image.Image) -> Image.Image:
    import torch
    from transformers import AutoImageProcessor, Swin2SRForImageSuperResolution

    if max(img.size) >= 800:
        return img
    name = "caidas/swin2SR-realworld-sr-x4-64-bsrgan-psnr"
    proc, model = AutoImageProcessor.from_pretrained(name), Swin2SRForImageSuperResolution.from_pretrained(name).eval()
    with torch.no_grad():
        out = model(**proc(img, return_tensors="pt")).reconstruction
    arr = (out.squeeze().clamp(0, 1).permute(1, 2, 0).numpy() * 255).round().astype(np.uint8)
    return Image.fromarray(arr).crop((0, 0, img.width * 4, img.height * 4))


def depth_map(img: Image.Image) -> Image.Image:
    from transformers import pipeline

    pipe = pipeline("depth-estimation", model="depth-anything/Depth-Anything-V2-Base-hf")
    d = np.array(pipe(img)["predicted_depth"].squeeze(), dtype=np.float32)
    d = (d - d.min()) / (d.max() - d.min())  # relative: 1 = nearest
    dm = Image.fromarray((d * 255).astype(np.uint8)).resize(img.size, Image.BICUBIC)
    return dm.resize((400, 400), Image.LANCZOS).filter(ImageFilter.GaussianBlur(1.5))


def landmarks(img: Image.Image, cache: Path) -> dict:
    import mediapipe as mp
    from mediapipe.tasks import python as mpt
    from mediapipe.tasks.python import vision

    cache.mkdir(parents=True, exist_ok=True)
    model = cache / "face_landmarker.task"
    if not model.exists():
        urllib.request.urlretrieve(LANDMARKER, model)
    det = vision.FaceLandmarker.create_from_options(
        vision.FaceLandmarkerOptions(base_options=mpt.BaseOptions(model_asset_path=str(model)), num_faces=1))
    faces = det.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.array(img))).face_landmarks
    if not faces:
        sys.exit("No face found in the photo. Use a clear, front-facing photo.")
    lm = faces[0]

    def box(ids):
        xs, ys = [lm[i].x for i in ids], [lm[i].y for i in ids]
        return {"cx": (min(xs) + max(xs)) / 2, "cy": (min(ys) + max(ys)) / 2,
                "w": max(xs) - min(xs), "h": max(ys) - min(ys)}

    fx, fy = [p.x for p in lm[:468]], [p.y for p in lm[:468]]
    return {
        "left_eye": box([33, 160, 158, 133, 153, 144]), "right_eye": box([362, 385, 387, 263, 373, 380]),
        "mouth": box([61, 185, 40, 39, 37, 0, 267, 269, 270, 409, 291, 375, 321, 405, 314, 17, 84, 181, 91, 146]),
        "upper_lip": (lm[13].x, lm[13].y), "lower_lip": (lm[14].x, lm[14].y), "chin": (lm[152].x, lm[152].y),
        "nose_tip": (lm[1].x, lm[1].y), "face": {"x0": min(fx), "x1": max(fx), "y0": min(fy), "y1": max(fy)},
    }


def main(path: str) -> None:
    src = Image.open(path).convert("RGB")
    side = min(src.size)  # square crop around the centre
    left, top = (src.width - side) // 2, (src.height - side) // 2
    src = src.crop((left, top, left + side, top + side))
    OUT.mkdir(parents=True, exist_ok=True)
    photo = upscale(src)
    photo.save(OUT / "photo.jpg", quality=90, optimize=True, progressive=True)
    depth_map(photo).save(OUT / "depth.png", optimize=True)
    meta = landmarks(photo, Path(__file__).resolve().parent / ".cache")
    meta.update({"source": Path(path).name, "image": "photo.jpg", "depth": "depth.png",
                 "note": "Coordinates are fractions of the image (x right, y down), from MediaPipe Face Landmarker."})
    (OUT / "portrait.json").write_text(json.dumps(meta, indent=1))
    print(f"Portrait written to {OUT}: {photo.size[0]}x{photo.size[1]} photo, depth map, landmarks")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "doctor-stethoscope.png")
