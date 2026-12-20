"""Sample source footage locally. Cache CLIP features so new tags never require decoding again."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import shutil
import subprocess

import numpy as np
from PIL import Image, ImageOps

if __package__:
    from .settings import CFG, local, device
    from .runtime import suite
else:
    from settings import CFG, local, device
    from runtime import suite

MODEL = local(CFG["clip_weights"])


@lru_cache(maxsize=1)
def encoder():
    if not MODEL.is_file():
        raise FileNotFoundError(f"Missing local OpenAI CLIP ViT-L/14 weights: {MODEL}")
    import clip
    import torch
    torch.set_num_threads(2)
    target = device()
    model, preprocess = clip.load(str(MODEL), device=target)
    return model, preprocess, target


def encode(items, text=False):
    import clip
    import torch
    model, preprocess, device = encoder()
    vectors = []
    with torch.inference_mode():
        batch_size = 8 if device == "cpu" else 16
        for i in range(0, len(items), batch_size):
            batch = items[i:i + batch_size]
            if text:
                output = model.encode_text(clip.tokenize(batch).to(device))
            else:
                batch = torch.stack([preprocess(ImageOps.pad(frame, (224, 224), color=(122, 116, 104)))
                                     for frame in batch])
                output = model.encode_image(batch.to(device))
            vectors.extend(torch.nn.functional.normalize(output.float()).cpu().numpy())
    return np.asarray(vectors, dtype=np.float16)


def still(path):
    if path.suffix.lower() in (".heic", ".heif") and shutil.which("heif-convert"):
        with TemporaryDirectory() as folder:
            output = Path(folder) / "photo.jpg"
            subprocess.run(["heif-convert", str(path), str(output)], capture_output=True,
                           check=True, timeout=60)
            return still(next(Path(folder).glob("photo*.jpg")))
    with Image.open(path) as image:
        image = ImageOps.exif_transpose(image)
        size = image.size
        image.thumbnail((512, 512))
        return (*size, 0), [(0, "full", image.convert("RGB"))]


def rotation(path):
    # PyAV 12 doesn't expose iPhone display matrices via frame.rotation.
    if path.suffix.lower() not in (".mov", ".mp4", ".m4v"):
        return 0
    result = subprocess.run([suite()[1], "-v", "error", "-select_streams", "v:0",
                             "-show_entries", "stream_side_data=rotation", "-of", "json", str(path)],
                            capture_output=True, timeout=30)
    streams = json.loads(result.stdout or "{}").get("streams") or [{}]
    return next((s["rotation"] for s in streams[0].get("side_data_list", []) if "rotation" in s), 0)


def video(path):
    import av
    angle = rotation(path)
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        stream.thread_count = 2
        duration = (float(stream.duration * stream.time_base) if stream.duration
                    else (container.duration or 0) / av.time_base)
        w, h = stream.width, stream.height
        stacked = CFG["stacked_obs"] and w * 9 == h * 8 and angle == 0
        width = 448 if w >= h or stacked else max(2, round(448 * w / h))
        height = round(width * h / w)
        if angle % 180:
            w, h = h, w
        frames = []

        def collect(frame, t):
            image = frame.to_image(width=width, height=height)
            if angle:
                image = image.rotate(angle, expand=True)
            if stacked:
                for i, view in enumerate(("screen", "cam")):
                    half = image.crop((0, i * height // 2, width, (i + 1) * height // 2))
                    if np.std(np.asarray(half.convert("L"))) > 4:
                        frames.append((t, view, half))
            else:
                frames.append((t, "full", image))

        # Seek to nearby keyframes. Keep the actual presentation time, never the seek target.
        origin = stream.start_time or 0
        step = max(1.0, min(5.0, duration / 10), duration / 180)
        if path.suffix.lower() == ".gif" or not duration:
            last = -step
            for frame in container.decode(stream):
                t = float((frame.pts - origin) * stream.time_base)
                if t - last >= step:
                    collect(frame, t)
                    last = t
                duration = max(duration, t)
        else:
            last = -1
            for target in [*np.arange(0, duration, step), duration * 0.995]:
                if target:
                    container.seek(origin + int(target / stream.time_base), stream=stream)
                frame = next(container.decode(stream), None)
                if frame is None:
                    continue
                t = max(0.0, float((frame.pts - origin) * stream.time_base))
                if t > last and t < duration:
                    collect(frame, t)
                    last = t
            # Short phone clips can have only one keyframe.
            if duration > 0.5 and last < duration * 0.4:
                target = duration * 0.75
                container.seek(origin + int(target / stream.time_base), stream=stream)
                for frame in container.decode(stream):
                    t = float((frame.pts - origin) * stream.time_base)
                    if t >= target:
                        collect(frame, t)
                        break
        if not frames:
            raise ValueError("no readable frames")
        return (w, h, duration), frames


def decode(job):
    path, kind, _ = job
    try:
        return still(path) if kind == "image" else video(path)
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"


def extract(jobs):
    """Decode a bounded number of files concurrently. One encoder owns the GPU."""
    if not jobs:
        return
    encoder()
    window = CFG["workers"] + 1
    with ThreadPoolExecutor(max_workers=CFG["workers"]) as pool:
        pending = {j: pool.submit(decode, job) for j, job in enumerate(jobs[:window])}
        for i, job in enumerate(jobs):
            data = pending.pop(i).result()
            if i + window < len(jobs):
                pending[i + window] = pool.submit(decode, jobs[i + window])
            path, _, dest = job
            if isinstance(data, str):
                print(f"WARNING {path}: {data}", flush=True)
                continue
            info, frames = data
            times, views, images = zip(*frames)
            vectors = encode(images)
            with dest.with_suffix(".tmp").open("wb") as f:
                np.savez(f, info=info, times=times, views=views, vectors=vectors)
            dest.with_suffix(".tmp").replace(dest)
            if (i + 1) % 25 == 0 or i == len(jobs) - 1:
                print(f"Visual indexing {i + 1}/{len(jobs)}  {path.name}", flush=True)


# Search vocabulary and English CLIP prompts. These are visual suggestions, never
# evidence of the outcome of a test or what the person in the shot said.
LABELS = [
    ("product,产品,实物", "产品特写", "a close up product photograph of a single object"),
    ("food,菜品,美食", "食物", "a cooked meal on a plate"),
    ("nature,water,水面", "水面", "a lake or ocean"),
    ("animals,宠物,动物", "动物", "a photo of a pet animal"),
    ("computer,desktop,主机,机箱", "电脑主机", "a desktop PC case with visible fans and components"),
    ("keyboard,typing,键盘", "键盘", "a close up of a computer keyboard"),
    ("desk,monitor,显示器,工位", "电脑工位", "a computer desk with monitors in an office"),
    ("code,terminal,代码,终端", "代码或终端界面", "a screenshot of programming code or a terminal console"),
    ("graph,chart,曲线,图表", "数据图表", "a screenshot of graphs charts and plotted lines"),
    ("chat,ai,对话,聊天", "对话界面", "a screenshot of a chatbot conversation"),
    ("screen,web,网页,界面", "网页或软件界面", "a screenshot of a website or software application"),
    ("phone,手机", "手机屏幕", "a phone screen held in a person's hand"),
    ("logo,brand,标志", "品牌标志", "a simple brand logo on a plain background"),
    ("illustration,anime,漫画,插画", "卡通插画", "a cartoon anime illustration"),
    ("text,slide,文字,字幕", "文字画面", "a title slide with large Chinese text"),
    ("talking head,presenter,口播,出镜", "人物面向镜头", "a person talking to the camera in a vlog"),
    ("person,workshop,人物,室内", "室内人物", "a person standing in a room"),
    ("hand,closeup,手部,特写", "手部特写", "a closeup of a person's hands holding an object"),
    ("group,crowd,人群", "多人场景", "a group of people at an event indoors"),
    ("soccer,football,足球", "足球场", "a soccer game on a green field"),
    ("street,outdoor,街道,户外", "户外街景", "an outdoor city street with buildings"),
    ("landscape,outdoor,风景,户外", "户外风景", "an outdoor landscape with trees and sky"),
    ("indoor,room,室内", "室内场景", "a room with furniture indoors"),
    ("floor,ground,地面", "地面", "the floor of a room seen from above"),
    ("dark,black,黑屏", "暗场", "an almost entirely black picture"),
]


def vocabulary(cache):
    import hashlib
    prompts = [item[2] for item in LABELS]
    key = hashlib.sha256("\n".join(prompts).encode()).hexdigest()
    path = cache / f"labels-{key}.npy"
    if not path.is_file():
        matrix = encode(prompts, text=True)
        with path.with_suffix(".tmp").open("wb") as f:
            np.save(f, matrix)
        path.with_suffix(".tmp").replace(path)
    return np.load(path, allow_pickle=False).astype(np.float32)


def classify(features, vocab):
    scores = features.astype(np.float32) @ vocab.T
    for row in scores:
        best = int(row.argmax())
        similarity = float(row[best])
        tags, zh, en = LABELS[best]
        if similarity < 0.18:
            tags, zh, en = "unclassified,待确认", "画面待确认", "low visual similarity"
        yield tags, f"{zh} / {en}", round(similarity, 5)
